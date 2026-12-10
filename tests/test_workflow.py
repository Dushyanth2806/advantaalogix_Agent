import shutil
from email import message_from_bytes, policy
from pathlib import Path

import pytest
from sqlalchemy import select

from advantaalogix_agent.gmail import gateway as labels
from advantaalogix_agent.gmail.mock_gateway import DryRunGateway, MockGateway
from advantaalogix_agent.gmail.monitor import load_state
from advantaalogix_agent.models.enums import EmailStatus
from advantaalogix_agent.models.tables import EmailRecord, OutgoingMessage
from advantaalogix_agent.services import workflow
from advantaalogix_agent.services.workflow import run_cycle

from .eml_factory import AGENT, FAKE_PDF, OWNER, make_eml

SAMPLES = Path(__file__).parent / "emls"


@pytest.fixture
def settings(make_settings, tmp_path):
    return make_settings(allowed_senders=OWNER, agent_mailbox=AGENT, data_dir=tmp_path / "data")


@pytest.fixture
def factory(session):
    from sqlalchemy.orm import sessionmaker
    return sessionmaker(bind=session.get_bind(), expire_on_commit=False)


@pytest.fixture
def mailbox(tmp_path):
    d = tmp_path / "mail"
    d.mkdir()
    return d


def put(mailbox, name, raw):
    (mailbox / f"{name}.eml").write_bytes(raw)


def test_sample_emls_end_to_end(factory, settings, tmp_path):
    box = tmp_path / "samples"
    shutil.copytree(SAMPLES, box)
    gw = MockGateway(box)
    outcomes = {o.gmail_id: o for o in run_cycle(factory, gw, settings)}
    assert {k: v.outcome for k, v in outcomes.items()} == {
        "01_allowed_with_pdf": "new", "02_not_allowed_sender": "ignored", "03_dmarc_fail": "ignored",
        "04_exact_duplicate_of_01": "duplicate", "05_injection_text": "new", "06_unsupported_attachment": "new"}
    # exactly one mail went out: the duplicate notice, to the sender, in the same thread, text per spec
    assert len(gw.sent) == 1
    mime, thread_id, _ = gw.sent[0]
    msg = message_from_bytes(mime, policy=policy.default)
    body = msg.get_body(("plain",)).get_content()
    assert msg["To"] == OWNER and msg["Subject"] == "Re: Documents for shipment ABC-1"
    assert msg["Cc"] is None and msg["Bcc"] is None
    assert body.startswith("This email was skipped as a duplicate.")
    assert "I already processed this email on 04-Dec-2026 (reference EM-" in body
    assert "Nothing new was done." in body and body.rstrip().endswith("Regards,\nAdvantaaLogix")
    assert outcomes["04_exact_duplicate_of_01"].reply == "SENT"
    # ignored mail: no reply, labelled
    assert outcomes["02_not_allowed_sender"].reply is None and outcomes["03_dmarc_fail"].reply is None
    assert labels.LABEL_IGNORED in gw.labels["02_not_allowed_sender"]
    assert labels.LABEL_DUPLICATE in gw.labels["04_exact_duplicate_of_01"]
    with factory() as s:
        statuses = {r.gmail_id: r.status for r in s.scalars(select(EmailRecord))}
        assert statuses["01_allowed_with_pdf"] is EmailStatus.PARSED
        assert statuses["04_exact_duplicate_of_01"] is EmailStatus.DUPLICATE
        assert statuses["02_not_allowed_sender"] is EmailStatus.IGNORED


def test_second_cycle_does_not_reprocess_or_resend(factory, settings, mailbox):
    put(mailbox, "a", make_eml(message_id="<a@x>"))
    put(mailbox, "b", make_eml(message_id="<b@x>"))      # same content, other Message-ID -> duplicate
    gw = MockGateway(mailbox)
    first = run_cycle(factory, gw, settings)
    assert sorted(o.outcome for o in first) == ["duplicate", "new"] and len(gw.sent) == 1
    assert run_cycle(factory, gw, settings) == [] and len(gw.sent) == 1


def test_duplicate_notice_respects_dry_run(factory, settings, mailbox):
    put(mailbox, "a", make_eml(message_id="<a@x>"))
    put(mailbox, "b", make_eml(message_id="<b@x>"))
    printed = []
    inner = MockGateway(mailbox)
    out = run_cycle(factory, DryRunGateway(inner, printed.append), settings)
    assert inner.sent == [] and inner.drafts == [] and inner.labels == {}
    assert any("REPLY NOT SENT" in p and "skipped as a duplicate" in p for p in printed)
    assert [o.reply for o in out if o.outcome == "duplicate"] == ["DRY_RUN"]


def test_no_send_permission_gives_draft_prepared(factory, settings, mailbox):
    put(mailbox, "a", make_eml(message_id="<a@x>"))
    put(mailbox, "b", make_eml(message_id="<b@x>"))
    gw = MockGateway(mailbox)
    gw.allow_send = False
    out = run_cycle(factory, gw, settings)
    assert [o.reply for o in out if o.outcome == "duplicate"] == ["DRAFT_PREPARED"]
    assert gw.sent == [] and len(gw.drafts) == 1


def test_errors_never_crash_the_loop_and_sender_is_told(factory, settings, mailbox, monkeypatch):
    put(mailbox, "a_bad", make_eml(message_id="<bad@x>", subject="Bad one"))
    put(mailbox, "b_good", make_eml(message_id="<good@x>", subject="Good one", body="other"))
    real = workflow.ingest_message

    def flaky(session, settings, raw):
        if raw.gmail_id == "a_bad":
            raise RuntimeError("boom with CONFIDENTIAL text")
        return real(session, settings, raw)

    monkeypatch.setattr(workflow, "ingest_message", flaky)
    gw = MockGateway(mailbox)
    out = {o.gmail_id: o for o in run_cycle(factory, gw, settings)}
    assert out["a_bad"].outcome == "failed" and out["b_good"].outcome == "new"
    assert out["a_bad"].reply == "SENT" and "CONFIDENTIAL" not in out["a_bad"].reason
    body = message_from_bytes(gw.sent[0][0], policy=policy.default).get_body(("plain",)).get_content()
    assert "not processed" in body and "Nothing was sent to anyone else" in body
    assert labels.LABEL_FAILED in gw.labels["a_bad"]
    with factory() as s:
        rec = s.scalars(select(EmailRecord).where(EmailRecord.gmail_id == "a_bad")).one()
        assert rec.status is EmailStatus.FAILED and "RuntimeError" in rec.failure_reason


def test_failure_notice_goes_only_to_allowed_senders(factory, settings, mailbox, monkeypatch):
    put(mailbox, "x", make_eml(sender="stranger@evil.example", message_id="<x@x>"))
    monkeypatch.setattr(workflow, "ingest_message", lambda *a: (_ for _ in ()).throw(RuntimeError("boom")))
    gw = MockGateway(mailbox)
    out = run_cycle(factory, gw, settings)
    assert out[0].outcome == "failed" and out[0].reply is None and gw.sent == []


def test_unparseable_input_is_recorded_as_failed(factory, settings, mailbox, monkeypatch):
    put(mailbox, "z", make_eml())
    monkeypatch.setattr("advantaalogix_agent.services.ingest.parse_email",
                        lambda *a, **k: (_ for _ in ()).throw(ValueError("unreadable")))
    out = run_cycle(factory, MockGateway(mailbox), settings)
    assert out[0].outcome == "failed"


def test_poll_state_is_saved(factory, settings, mailbox):
    class Stateful(MockGateway):
        def list_new_message_ids(self, state):
            return [], {"history_id": "42"}
    run_cycle(factory, Stateful(mailbox), settings)
    with factory() as s:
        assert load_state(s) == {"history_id": "42"}


def test_thread_replies_stay_threaded_to_original_message(factory, settings, mailbox):
    put(mailbox, "a_orig", make_eml(message_id="<root@x>", subject="Costs ABC", body="first"))
    put(mailbox, "b_dup", make_eml(message_id="<dup@x>", subject="Re: Costs ABC", body="first",
                                 in_reply_to="<root@x>", references=["<root@x>"]))
    gw = MockGateway(mailbox)
    run_cycle(factory, gw, settings)
    msg = message_from_bytes(gw.sent[0][0], policy=policy.default)
    assert msg["In-Reply-To"] == "<dup@x>" and "<root@x>" in msg["References"]
    assert msg["Subject"] == "Re: Costs ABC"
    with factory() as s:
        assert s.scalars(select(OutgoingMessage)).one().thread_id == gw.sent[0][1]
