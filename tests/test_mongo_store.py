"""MongoDB as the system of record: write-through before commit, rebuild of the local working copy, exact values."""
import datetime as dt
from decimal import Decimal

import mongomock
import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from advantaalogix_agent.models.base import create_all, make_engine, make_session_factory, utc_now
from advantaalogix_agent.models.enums import EmailStatus
from advantaalogix_agent.models.mongo_store import MongoStore
from advantaalogix_agent.models.status import transition
from advantaalogix_agent.models.tables import AppState, EmailRecord, OutgoingMessage, Quotation, QuotationLine
from advantaalogix_agent.services.audit import write_audit


@pytest.fixture
def mongo():
    return MongoStore(mongomock.MongoClient(tz_aware=True)["agent_test"])


def local(tmp_path, name="a.db"):
    engine = make_engine(f"sqlite:///{(tmp_path / name).as_posix()}")
    create_all(engine)
    return engine, make_session_factory(engine)


def test_every_commit_is_written_to_mongodb_and_a_fresh_start_rebuilds_the_same_data(mongo, tmp_path):
    engine, factory = local(tmp_path)
    mongo.attach(factory)
    with factory() as s:
        rec = EmailRecord(gmail_id="g1", sender="a@x.com", subject="hello", received_at=utc_now())
        s.add(rec)
        s.flush()
        transition(s, rec, EmailStatus.PARSED, actor="agent", reason="test")          # the status machine and its audit row go too
        s.add(OutgoingMessage(to_address="a@x.com", kind="verification_report", outcome="SENT"))
        s.add(AppState(key="gmail_history", value="123"))
        s.commit()
    assert mongo.db["email_record"].count_documents({}) == 1 and mongo.db["outgoing_message"].count_documents({}) == 1
    doc = mongo.db["email_record"].find_one({})
    assert doc["_id"] == 1 and doc["gmail_id"] == "g1" and doc["status"] == "PARSED"                  # enum stored as its text value
    assert mongo.db["processing_log"].count_documents({}) >= 1 and mongo.db["app_state"].find_one({"_id": "gmail_history"})["value"] == "123"
    engine2, factory2 = local(tmp_path, "b.db")                                                      # a brand-new empty local copy
    counts = mongo.rebuild(engine2)
    assert counts["email_record"] == 1 and counts["outgoing_message"] == 1
    with factory2() as s:
        rec = s.scalars(select(EmailRecord)).one()
        assert rec.gmail_id == "g1" and rec.status is EmailStatus.PARSED and rec.received_at.tzinfo is not None
        assert s.get(AppState, "gmail_history").value == "123"
        s.add(OutgoingMessage(to_address="b@x.com", kind="k", outcome="SENT"))                       # ids keep counting after the loaded rows
        s.flush()
        assert s.scalars(select(OutgoingMessage).order_by(OutgoingMessage.id.desc())).first().id == 2


def test_updates_deletes_and_exact_decimals_are_kept(mongo, tmp_path):
    from advantaalogix_agent.models.enums import QuotationStatus
    engine, factory = local(tmp_path)
    mongo.attach(factory)
    with factory() as s:
        q = Quotation(reference_code="Q-1", status=QuotationStatus.DRAFT, currency_totals={"USD": "1234.5678901234567890"})
        s.add(q)
        s.flush()
        s.add(QuotationLine(quotation_id=q.id, description="Freight", qty=Decimal("3"), unit_rate=Decimal("411.5226300411522630"),
                            minimum=Decimal("0"), line_total=Decimal("1234.5678901234567890"), currency="USD"))
        s.commit()
    doc = mongo.db["quotation_line"].find_one({})
    assert doc["line_total"] == "1234.5678901234567890" and doc["unit_rate"] == "411.5226300411522630"      # text, never a float
    assert mongo.db["quotation"].find_one({})["currency_totals"] == {"USD": "1234.5678901234567890"} and doc["quotation_id"] == 1
    with factory() as s:
        s.scalars(select(Quotation)).one().mode = "AIR"
        s.commit()
    assert mongo.db["quotation"].find_one({})["mode"] == "AIR"
    with factory() as s:
        s.delete(s.scalars(select(QuotationLine)).one())
        s.commit()
    assert mongo.db["quotation_line"].count_documents({}) == 0
    engine2, factory2 = local(tmp_path, "c.db")
    mongo.rebuild(engine2)
    with factory2() as s:
        q = s.scalars(select(Quotation)).one()
        assert q.mode == "AIR" and q.status is QuotationStatus.DRAFT and q.currency_totals == {"USD": "1234.5678901234567890"}


def test_a_failed_mongodb_write_stops_the_commit_so_nothing_is_kept_locally(mongo, tmp_path, monkeypatch):
    engine, factory = local(tmp_path)
    mongo.attach(factory)

    class Down:
        def replace_one(self, *a, **k):
            raise ConnectionError("atlas unreachable")

    real = mongo.db.__getitem__
    monkeypatch.setattr(type(mongo.db), "__getitem__", lambda self, name: Down() if name == "email_record" else real(name))
    with factory() as s:
        s.add(EmailRecord(gmail_id="g9", sender="a@x.com"))
        with pytest.raises(ConnectionError):
            s.commit()
        s.rollback()
    with factory() as s:
        assert s.scalars(select(EmailRecord)).all() == []                                           # not committed locally either


def test_a_rolled_back_session_sends_nothing_and_the_next_commit_sends_only_its_own_changes(mongo, tmp_path):
    engine, factory = local(tmp_path)
    mongo.attach(factory)
    with factory() as s:
        s.add(EmailRecord(gmail_id="gx", sender="a@x.com"))
        s.flush()
        s.rollback()
    assert mongo.db["email_record"].count_documents({}) == 0
    with factory() as s:
        s.add(EmailRecord(gmail_id="gy", sender="b@x.com"))
        s.commit()
    assert [d["gmail_id"] for d in mongo.db["email_record"].find({})] == ["gy"]


def test_the_one_time_copy_moves_an_existing_database_and_refuses_to_overwrite(mongo, tmp_path):
    engine, factory = local(tmp_path, "old.db")                                                      # an existing local database, no MongoDB attached
    with factory() as s:
        s.add(EmailRecord(gmail_id="old1", sender="a@x.com", received_at=utc_now()))
        s.add(AppState(key="k", value="v"))
        s.commit()
        write_audit(s, actor="agent", object_type="EmailRecord", object_id=1, action="x")
        s.commit()
    done = mongo.upload_from(engine)
    assert done["email_record"] == 1 and done["processing_log"] == 1 and mongo.db["email_record"].count_documents({}) == 1
    with pytest.raises(RuntimeError, match="already holds data"):
        mongo.upload_from(engine)
    assert mongo.upload_from(engine, replace=True)["email_record"] == 1                              # explicit replace is allowed
    engine2, factory2 = local(tmp_path, "new.db")
    mongo.rebuild(engine2)
    with factory2() as s:
        assert s.scalars(select(EmailRecord)).one().gmail_id == "old1"


def test_the_signature_changes_when_something_is_written(mongo, tmp_path):
    engine, factory = local(tmp_path)
    mongo.attach(factory)
    first = mongo.signature()
    with factory() as s:
        s.add(OutgoingMessage(to_address="a@x.com", kind="k", outcome="SENT"))
        s.commit()
    assert mongo.signature() != first


def test_the_agent_start_up_loads_from_mongodb_and_every_processed_email_lands_in_it(mongo, tmp_path, monkeypatch, make_settings):
    import argparse
    import importlib.util
    import sys
    from pathlib import Path
    from advantaalogix_agent.services.workflow import run_cycle

    spec = importlib.util.spec_from_file_location("process_mailbox_script", Path(__file__).resolve().parents[1] / "scripts" / "process_mailbox.py")
    script = importlib.util.module_from_spec(spec)
    sys.modules["process_mailbox_script"] = script
    spec.loader.exec_module(script)
    mongo.db["app_state"].insert_one({"_id": "marker", "key": "marker", "value": "from-atlas"})              # something already in Atlas
    settings = make_settings(data_dir=tmp_path / "data", mongodb_uri="mongodb+srv://u:p@example.mongodb.net/", mongodb_database="agent_test",
                             allowed_senders="owner@example.org", agent_mailbox="agent@example.org")
    monkeypatch.setattr(script, "get_settings", lambda: settings)
    monkeypatch.setattr(MongoStore, "connect", classmethod(lambda cls, uri, name: mongo))
    args = argparse.Namespace(dry_run=False, mock_dir=str(Path(__file__).resolve().parents[1] / "tests" / "emls"), outbox_dir=None)
    _, factory, gateway = script.build(args)
    with factory() as s:
        assert s.get(AppState, "marker").value == "from-atlas"                                              # loaded from MongoDB at start-up
    run_cycle(factory, gateway, settings, None)
    assert mongo.db["email_record"].count_documents({}) == 6                                               # six sample emails, all recorded in MongoDB
    assert mongo.db["processing_log"].count_documents({}) >= 6
    assert (tmp_path / "data" / "mongo_cache.db").exists()
