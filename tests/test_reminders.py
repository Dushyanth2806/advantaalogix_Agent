import datetime as dt
from email import message_from_bytes, policy

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from advantaalogix_agent.gmail.mock_gateway import MockGateway
from advantaalogix_agent.models.base import utc_now
from advantaalogix_agent.models.enums import CaseStatus
from advantaalogix_agent.models.status import transition
from advantaalogix_agent.models.tables import OutgoingMessage, ReminderJob
from advantaalogix_agent.services import reminders as rem
from advantaalogix_agent.services.cases import new_case
from advantaalogix_agent.services.reminders import (cancel_reminders, is_pending, run_due_reminders,
                                                    run_scheduler, schedule_reminders)
from advantaalogix_agent.services.workflow import run_cycle

from .eml_factory import AGENT, OWNER

T0 = dt.datetime(2026, 12, 5, 9, 0, tzinfo=dt.timezone.utc)


@pytest.fixture
def settings(make_settings, tmp_path):
    return make_settings(allowed_senders=OWNER, agent_mailbox=AGENT, data_dir=tmp_path, reminder_days="1,3")


@pytest.fixture
def gw(tmp_path):
    return MockGateway(tmp_path)


def waiting_case(session):
    case = new_case(session, responsible_user="Mahender Sir")
    for status in (CaseStatus.VERIFICATION_RUNNING, CaseStatus.DISCREPANCIES_FOUND, CaseStatus.CORRECTION_REQUESTED):
        transition(session, case, status, actor="agent")
    return case


def test_one_reminder_per_configured_day(session, settings):
    case = waiting_case(session)
    jobs = schedule_reminders(session, settings, kind="CASE_CORRECTION", ref_type="ShipmentCase", ref_id=case.id,
                              to_address=" Owner@Example.com ", start=T0)
    assert [j.due_at for j in jobs] == [T0 + dt.timedelta(days=1), T0 + dt.timedelta(days=3)]
    assert all(j.to_address == OWNER and j.outcome is None and j.attempts == 0 for j in jobs)
    own = schedule_reminders(session, settings, kind="CASE_CORRECTION", ref_type="ShipmentCase", ref_id=case.id,
                             to_address=OWNER, start=T0, days=[10])
    assert len(own) == 1 and own[0].due_at == T0 + dt.timedelta(days=10)


def test_only_due_reminders_are_sent_as_new_plain_messages(session, settings, gw):
    case = waiting_case(session)
    schedule_reminders(session, settings, kind="CASE_CORRECTION", ref_type="ShipmentCase", ref_id=case.id,
                       to_address=OWNER, start=T0)
    assert run_due_reminders(session, gw, settings, T0 + dt.timedelta(hours=5)).sent == 0      # nothing due yet
    run = run_due_reminders(session, gw, settings, T0 + dt.timedelta(days=2))
    assert (run.sent, run.failed) == (1, 0) and len(gw.sent) == 1
    msg = message_from_bytes(gw.sent[0][0], policy=policy.default)
    body = msg.get_body(("plain",)).get_content()
    assert msg["To"] == OWNER and msg["Cc"] is None and msg["In-Reply-To"] is None
    assert msg["Subject"] == f"Reminder: Shipment case {case.reference_code} is waiting for corrected documents"
    assert not msg["Subject"].startswith("Re:")
    assert f"(since {T0.strftime('%d-%b-%Y')})" in body and "Waiting for: Mahender Sir." in body
    assert "What to do: Send the corrected files as a reply to the verification report email." in body
    assert f"Reference: {case.reference_code}" in body and body.rstrip().endswith("Regards,\nAdvantaaLogix")
    sent_job, later_job = session.scalars(select(ReminderJob).order_by(ReminderJob.due_at)).all()
    assert sent_job.outcome == "SENT" and sent_job.sent_at is not None and later_job.outcome is None
    # running again does not send the same reminder twice
    assert run_due_reminders(session, gw, settings, T0 + dt.timedelta(days=2)).sent == 0 and len(gw.sent) == 1


def test_no_reminder_when_the_item_is_no_longer_pending(session, settings, gw):
    case = waiting_case(session)
    jobs = schedule_reminders(session, settings, kind="CASE_CORRECTION", ref_type="ShipmentCase", ref_id=case.id,
                              to_address=OWNER, start=T0)
    assert all(is_pending(session, j) for j in jobs)
    transition(session, case, CaseStatus.REJECTED, actor="agent")
    run = run_due_reminders(session, gw, settings, T0 + dt.timedelta(days=10))
    assert run.sent == 0 and run.not_needed == 2 and gw.sent == []
    assert {j.outcome for j in session.scalars(select(ReminderJob))} == {"NOT_NEEDED"}


def test_missing_item_means_no_reminder(session, settings, gw):
    schedule_reminders(session, settings, kind="CASE_CORRECTION", ref_type="ShipmentCase", ref_id=9999,
                       to_address=OWNER, start=T0, days=[1])
    assert run_due_reminders(session, gw, settings, T0 + dt.timedelta(days=2)).not_needed == 1


def test_cancel_reminders(session, settings):
    case = waiting_case(session)
    schedule_reminders(session, settings, kind="CASE_CORRECTION", ref_type="ShipmentCase", ref_id=case.id,
                       to_address=OWNER, start=T0)
    assert cancel_reminders(session, "ShipmentCase", case.id) == 2
    assert cancel_reminders(session, "ShipmentCase", case.id) == 0


def test_unsendable_reminder_is_retried_then_given_up_with_the_reason(session, settings, gw):
    case = waiting_case(session)
    schedule_reminders(session, settings, kind="CASE_CORRECTION", ref_type="ShipmentCase", ref_id=case.id,
                       to_address="stranger@evil.example", start=T0, days=[1])
    job = session.scalars(select(ReminderJob)).one()
    for attempt in (1, 2, 3):
        run = run_due_reminders(session, gw, settings, T0 + dt.timedelta(days=2))
        assert job.attempts == attempt
        assert run.failed == 1 and run.gave_up == (1 if attempt == 3 else 0)
    assert job.outcome == "GAVE_UP" and "not on the allowlist" in job.last_error and gw.sent == []
    assert run_due_reminders(session, gw, settings, T0 + dt.timedelta(days=3)).failed == 0     # finished for good


def test_reminders_can_repeat_to_the_same_person_on_different_days(session, settings, gw):
    case = waiting_case(session)
    schedule_reminders(session, settings, kind="CASE_CORRECTION", ref_type="ShipmentCase", ref_id=case.id,
                       to_address=OWNER, start=T0)
    assert run_due_reminders(session, gw, settings, T0 + dt.timedelta(days=5)).sent == 2     # not blocked by the thread limit


def test_unknown_kind_uses_a_plain_generic_text(session, settings, gw):
    case = waiting_case(session)
    schedule_reminders(session, settings, kind="SOMETHING_NEW", ref_type="ShipmentCase", ref_id=case.id,
                       to_address=OWNER, start=T0, days=[1])
    run_due_reminders(session, gw, settings, T0 + dt.timedelta(days=2))
    body = message_from_bytes(gw.sent[0][0], policy=policy.default).get_body(("plain",)).get_content()
    assert f"{case.reference_code} is still open" in body


def test_scheduler_step_failure_never_raises(session, settings, gw, monkeypatch):
    factory = sessionmaker(bind=session.get_bind(), expire_on_commit=False)
    monkeypatch.setattr(rem, "run_due_reminders", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    assert run_scheduler(factory, gw, settings) == {"reminder_step_failed": 1}


def test_the_main_loop_runs_the_scheduler(session, settings, tmp_path):
    factory = sessionmaker(bind=session.get_bind(), expire_on_commit=False)
    with factory() as s:
        case = waiting_case(s)
        schedule_reminders(s, settings, kind="CASE_CORRECTION", ref_type="ShipmentCase", ref_id=case.id,
                           to_address=OWNER, start=utc_now() - dt.timedelta(days=5), days=[1])
        s.commit()
    empty_mailbox = tmp_path / "empty"
    empty_mailbox.mkdir()
    gw = MockGateway(empty_mailbox)
    assert run_cycle(factory, gw, settings) == []
    assert len(gw.sent) == 1
    assert "Reminder:" in message_from_bytes(gw.sent[0][0], policy=policy.default)["Subject"]
