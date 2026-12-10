"""Phase 12: health, alerts, backups, the instance lock, the loop, and the PostgreSQL option."""
import datetime as dt
import json
import sqlite3

import pytest
from sqlalchemy import select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateTable

from advantaalogix_agent.gmail.mock_gateway import MockGateway
from advantaalogix_agent.models.base import Base, create_all, make_engine, make_session_factory
from advantaalogix_agent.models.tables import OutgoingMessage
from advantaalogix_agent.services import alerts, backup, health
from advantaalogix_agent.services.lock import AlreadyRunning, InstanceLock
from advantaalogix_agent.services.runner import serve

from .eml_factory import AGENT, OWNER


@pytest.fixture
def settings(make_settings, tmp_path):
    return make_settings(allowed_senders=OWNER, agent_mailbox=AGENT, data_dir=tmp_path / "data",
                         database_url=f"sqlite:///{(tmp_path / 'data' / 'agent.db').as_posix()}", alert_address=OWNER)


@pytest.fixture
def factory(settings):
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    engine = make_engine(settings.database_url)
    create_all(engine)
    return make_session_factory(engine)


class Box:                          # a gateway that records what is sent
    is_dry_run = False

    def __init__(self):
        self.sent = []

    def send(self, mime, thread_id):
        self.sent.append(mime)
        return f"id{len(self.sent)}"

    def create_draft(self, mime, thread_id):
        return None


# ---------- health ----------
def test_health_is_not_healthy_before_the_loop_has_run_and_healthy_after_a_heartbeat(settings, factory):
    items = {i.name: i for i in health.check_health(settings, factory)}
    assert not items["loop"].ok and "no heartbeat" in items["loop"].detail
    health.write_heartbeat(settings, ok=True, messages=2, consecutive_failures=0)
    items = {i.name: i for i in health.check_health(settings, factory)}
    assert items["loop"].ok and items["recent cycles"].ok and items["database"].ok and items["data folder"].ok
    assert health.is_alive(settings)


def test_a_stale_heartbeat_is_not_alive(settings, factory):
    health.write_heartbeat(settings, ok=True, messages=0, consecutive_failures=0)
    later = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=settings.health_max_age_seconds + 5)
    assert not health.is_alive(settings, later)


def test_repeated_failures_make_the_health_report_unhealthy(settings, factory):
    health.write_heartbeat(settings, ok=False, messages=1, consecutive_failures=settings.alert_after_failures)
    text = health.render(health.check_health(settings, factory))
    assert "FAIL recent cycles" in text and text.rstrip().endswith("NOT HEALTHY")


def test_health_never_prints_secrets(make_settings, tmp_path):
    s = make_settings(data_dir=tmp_path, anthropic_api_key="sk-secret-value", gmail_token_json='{"token":"zzz"}')
    text = health.render(health.check_health(s))
    assert "sk-secret-value" not in text and "zzz" not in text


# ---------- alerts ----------
def test_no_alert_below_the_failure_threshold_or_without_an_address(settings, factory):
    gw = Box()
    assert alerts.maybe_alert(factory, gw, settings, 2, "X") is None and gw.sent == []
    nobody = settings.model_copy(update={"alert_address": ""})
    assert alerts.maybe_alert(factory, gw, nobody, 9, "X") is None and gw.sent == []


def test_an_alert_is_sent_once_per_cooldown_with_no_content(settings, factory):
    gw = Box()
    assert alerts.maybe_alert(factory, gw, settings, 3, "OperationalError") == "SENT"
    assert alerts.maybe_alert(factory, gw, settings, 4, "OperationalError") is None
    assert len(gw.sent) == 1
    body = gw.sent[0].decode("utf-8", "ignore")
    assert "OperationalError" in body and "failed 3 times" in body and "To: " + OWNER in body


def test_an_alert_to_an_address_that_is_not_allowed_is_blocked_by_the_send_function(settings, factory):
    gw = Box()
    bad = settings.model_copy(update={"alert_address": "stranger@example.net"})
    assert alerts.maybe_alert(factory, gw, bad, 5, "X") == "BLOCKED" and gw.sent == []


# ---------- backups ----------
def test_a_sqlite_backup_is_a_checked_copy_and_old_ones_are_pruned(settings, factory):
    with factory() as s:
        s.add(OutgoingMessage(to_address=OWNER, kind="k", outcome="SENT"))
        s.commit()
    small = settings.model_copy(update={"backup_keep": 2})
    for i in range(4):
        d = backup.backup_dir(small)
        backup.backup_sqlite(backup._sqlite_path(__import__("sqlalchemy").engine.make_url(small.database_url)), d / f"agent-2026010{i}-000000.db")
    backup.prune(small)
    kept = sorted(p.name for p in backup.backup_dir(small).glob("agent-*.db"))
    assert kept == ["agent-20260102-000000.db", "agent-20260103-000000.db"]
    con = sqlite3.connect(str(backup.backup_dir(small) / kept[-1]))
    assert con.execute("select count(*) from outgoing_message").fetchone()[0] == 1
    con.close()


def test_run_backup_with_files_zips_emails_but_not_the_backups_or_database(settings, factory):
    (settings.data_dir / "incoming").mkdir()
    (settings.data_dir / "incoming" / "raw.eml").write_text("x")
    out = backup.run_backup(settings, with_files=True)
    assert out[0].suffix == ".db" and out[1].suffix == ".zip"
    import zipfile
    names = zipfile.ZipFile(out[1]).namelist()
    assert names == ["incoming/raw.eml"]


def test_backup_of_a_missing_database_fails_plainly(make_settings, tmp_path):
    s = make_settings(data_dir=tmp_path, database_url=f"sqlite:///{(tmp_path / 'none.db').as_posix()}")
    with pytest.raises(backup.BackupError):
        backup.run_backup(s)


# ---------- lock ----------
def test_a_second_agent_cannot_start_in_the_same_data_folder(tmp_path):
    with InstanceLock(tmp_path):
        with pytest.raises(AlreadyRunning):
            InstanceLock(tmp_path).acquire()
    InstanceLock(tmp_path).acquire()                       # released: can start again


def test_a_stale_lock_is_taken_over(tmp_path):
    (tmp_path / "agent.lock").write_text(json.dumps({"pid": 1, "time": 0}))
    lock = InstanceLock(tmp_path)
    lock.acquire()
    assert lock.held


# ---------- loop ----------
def test_the_loop_survives_a_failing_cycle_counts_failures_and_alerts(settings, factory, monkeypatch):
    from advantaalogix_agent.services import runner
    calls = []

    def boom(*a, **k):
        calls.append(1)
        raise RuntimeError("down")
    monkeypatch.setattr(runner, "run_cycle", boom)
    gw, slept = Box(), []
    serve(factory, gw, settings, None, interval=5, sleep=slept.append, max_cycles=3, show=lambda s: None)
    assert len(calls) == 3 and slept == [1] * 10
    beat = health.read_heartbeat(settings)
    assert beat["consecutive_failures"] == 3 and beat["ok"] is False
    assert len(gw.sent) == 1                                 # one alert, on the third failure


def test_a_good_cycle_resets_the_failure_count(settings, factory, monkeypatch):
    from advantaalogix_agent.services import runner
    results = iter([RuntimeError("x"), RuntimeError("x"), []])

    def cycle(*a, **k):
        r = next(results)
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(runner, "run_cycle", cycle)
    serve(factory, Box(), settings, None, interval=1, sleep=lambda s: None, max_cycles=3, show=lambda s: None)
    assert health.read_heartbeat(settings)["consecutive_failures"] == 0


def test_a_stop_request_ends_the_loop_after_the_current_cycle(settings, factory, monkeypatch):
    from advantaalogix_agent.services import runner
    n = []
    monkeypatch.setattr(runner, "run_cycle", lambda *a, **k: n.append(1) or [])
    serve(factory, Box(), settings, None, interval=60, sleep=lambda s: None, should_stop=lambda: True, show=lambda s: None)
    assert n == [1]


def test_a_single_run_still_raises_so_the_command_line_shows_the_error(settings, factory, monkeypatch):
    from advantaalogix_agent.services import runner
    monkeypatch.setattr(runner, "run_cycle", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    with pytest.raises(RuntimeError):
        serve(factory, Box(), settings, None, interval=None, show=lambda s: None)


# ---------- PostgreSQL option ----------
def test_every_table_can_be_created_on_postgresql():
    from advantaalogix_agent.models import tables  # noqa: F401
    dialect = postgresql.dialect()
    ddl = [str(CreateTable(t).compile(dialect=dialect)) for t in Base.metadata.sorted_tables]
    assert len(ddl) == len(Base.metadata.sorted_tables) > 20 and all("CREATE TABLE" in d for d in ddl)


def test_sqlite_files_get_wal_and_other_databases_get_connection_checks(tmp_path):
    engine = make_engine(f"sqlite:///{(tmp_path / 'x.db').as_posix()}")
    with engine.connect() as c:
        assert c.exec_driver_sql("PRAGMA journal_mode").scalar() == "wal"
        assert c.exec_driver_sql("PRAGMA busy_timeout").scalar() == 10000
    pg = make_engine("postgresql+psycopg://u:p@localhost/db")
    assert pg.pool._pre_ping is True


# ---------- token budget alert ----------
def _use_tokens(factory, n):
    from advantaalogix_agent.models.tables import AgentExecution
    with factory() as s:
        s.add(AgentExecution(purpose="extract_document", model="m", input_tokens=n, output_tokens=0, status="ok"))
        s.add(AgentExecution(purpose="classify_email", model="m", input_tokens=n // 10, output_tokens=0, status="ok"))
        s.commit()


def test_a_token_budget_alert_is_sent_once_a_day_with_numbers_only(settings, factory):
    gw = Box()
    on = settings.model_copy(update={"daily_token_budget": 1000})
    _use_tokens(factory, 500)
    assert alerts.maybe_token_alert(factory, gw, on) is None and gw.sent == []                    # under the budget
    _use_tokens(factory, 5000)
    assert alerts.maybe_token_alert(factory, gw, on) == "SENT" and len(gw.sent) == 1
    assert alerts.maybe_token_alert(factory, gw, on) is None and len(gw.sent) == 1                # not twice in a day
    import email
    from email import policy
    msg = email.message_from_bytes(gw.sent[0], policy=policy.default)
    body = msg.get_body(("plain",)).get_content()
    assert msg["To"] == OWNER and "extract_document" in body and "daily budget of 1,000" in body and "5,500" in body
    off = settings.model_copy(update={"daily_token_budget": 0})
    assert alerts.maybe_token_alert(factory, Box(), off) is None                                  # no budget set: never
    nobody = settings.model_copy(update={"daily_token_budget": 1000, "alert_address": ""})
    assert alerts.maybe_token_alert(factory, Box(), nobody) is None                               # nobody to tell
