import pytest
from sqlalchemy import select

from advantaalogix_agent.core.exceptions import DirectStatusWriteError, IllegalTransition
from advantaalogix_agent.models.enums import (ApprovalStatus, CaseStatus, CorrectionStatus, EmailStatus,
                                              OpportunityStatus, QuotationStatus, ServiceRequestStatus)
from advantaalogix_agent.models.status import INITIAL, TRANSITIONS, allowed_next, transition
from advantaalogix_agent.models.tables import (Approval, EmailRecord, Opportunity, ProcessingLog,
                                               Quotation, ServiceRequest, ShipmentCase)


def _email(session, **kw):
    e = EmailRecord(gmail_id=kw.pop("gmail_id", "g1"), message_id=kw.pop("message_id", "<m1@x>"), **kw)
    session.add(e)
    session.flush()
    return e


def test_every_enum_member_has_a_transition_row_and_known_targets():
    for enum_cls, table in TRANSITIONS.items():
        assert set(table) == set(enum_cls), f"{enum_cls.__name__} rows incomplete"
        for src, targets in table.items():
            assert targets <= set(enum_cls)
            assert src not in targets, "a status may not transition to itself"
        assert INITIAL[enum_cls] in enum_cls


def test_new_objects_start_in_initial_status(session):
    assert _email(session).status is EmailStatus.RECEIVED
    q = Quotation(reference_code="Q1")
    assert q.status is QuotationStatus.DRAFT
    assert Opportunity().status is OpportunityStatus.NEW
    assert ShipmentCase(reference_code="C1").status is CaseStatus.OPEN


def test_email_happy_path_writes_audit_rows(session):
    e = _email(session)
    transition(session, e, EmailStatus.PARSED, actor="agent", reason="parsed")
    transition(session, e, "CLASSIFIED", actor="agent")
    transition(session, e, EmailStatus.PROCESSED, actor="agent")
    session.commit()
    assert e.status is EmailStatus.PROCESSED
    rows = session.scalars(select(ProcessingLog).order_by(ProcessingLog.id)).all()
    assert [(r.from_status, r.to_status) for r in rows] == [
        ("RECEIVED", "PARSED"), ("PARSED", "CLASSIFIED"), ("CLASSIFIED", "PROCESSED")]
    assert all(r.actor == "agent" and r.object_type == "EmailRecord" and r.object_id == e.id for r in rows)
    assert rows[0].detail == "parsed"


def test_illegal_jump_raises_and_changes_nothing(session):
    e = _email(session)
    with pytest.raises(IllegalTransition):
        transition(session, e, EmailStatus.PROCESSED, actor="agent")
    assert e.status is EmailStatus.RECEIVED
    assert session.scalars(select(ProcessingLog)).all() == []


def test_terminal_states_cannot_move(session):
    e = _email(session)
    transition(session, e, EmailStatus.IGNORED, actor="agent", reason="sender not allowed")
    for target in EmailStatus:
        with pytest.raises(IllegalTransition):
            transition(session, e, target, actor="agent")


def test_direct_status_assignment_is_refused(session):
    e = _email(session)
    with pytest.raises(DirectStatusWriteError):
        e.status = EmailStatus.PROCESSED
    assert e.status is EmailStatus.RECEIVED


def test_wrong_initial_status_in_constructor_refused():
    with pytest.raises(DirectStatusWriteError):
        Quotation(reference_code="Q2", status=QuotationStatus.APPROVED)


def test_quotation_cannot_reach_customer_without_approval(session):
    q = Quotation(reference_code="Q3")
    session.add(q)
    session.flush()
    with pytest.raises(IllegalTransition):
        transition(session, q, QuotationStatus.SENT_TO_CUSTOMER, actor="agent")
    transition(session, q, QuotationStatus.AWAITING_INTERNAL_APPROVAL, actor="agent")
    with pytest.raises(IllegalTransition):
        transition(session, q, QuotationStatus.SENT_TO_CUSTOMER, actor="agent")
    transition(session, q, QuotationStatus.APPROVED, actor="approver@x.com")
    transition(session, q, QuotationStatus.SENT_TO_CUSTOMER, actor="agent")


def test_quotation_missing_info_loop(session):
    q = Quotation(reference_code="Q4")
    session.add(q)
    session.flush()
    transition(session, q, QuotationStatus.AWAITING_MISSING_INFO, actor="agent")
    transition(session, q, QuotationStatus.DRAFT, actor="agent")
    assert allowed_next(q) == {QuotationStatus.AWAITING_INTERNAL_APPROVAL,
                               QuotationStatus.AWAITING_MISSING_INFO,
                               QuotationStatus.AWAITING_UPDATED_RATES,
                               QuotationStatus.CALCULATED, QuotationStatus.SUPERSEDED}


def test_case_cannot_be_cleared_without_verification(session):
    c = ShipmentCase(reference_code="C2")
    session.add(c)
    session.flush()
    for path in (CaseStatus.VERIFICATION_RUNNING, CaseStatus.DISCREPANCIES_FOUND):
        transition(session, c, path, actor="agent")
    with pytest.raises(IllegalTransition):
        transition(session, c, CaseStatus.CLEARED, actor="madhu")
    transition(session, c, CaseStatus.CORRECTION_REQUESTED, actor="agent")
    transition(session, c, CaseStatus.RESUBMITTED, actor="agent")
    transition(session, c, CaseStatus.VERIFICATION_RUNNING, actor="agent")
    transition(session, c, CaseStatus.VERIFIED, actor="agent")
    transition(session, c, CaseStatus.CLEARED, actor="madhu")


def test_opportunity_and_service_request_paths(session):
    o = Opportunity()
    s = ServiceRequest()
    session.add_all([o, s])
    session.flush()
    with pytest.raises(IllegalTransition):
        transition(session, o, OpportunityStatus.CONVERTED_TO_BOOKING, actor="x")
    transition(session, o, OpportunityStatus.FOLLOW_UP, actor="x")
    transition(session, o, OpportunityStatus.WON, actor="x")
    transition(session, o, OpportunityStatus.CONVERTED_TO_BOOKING, actor="booking")
    transition(session, s, ServiceRequestStatus.IN_PROGRESS, actor="x")
    transition(session, s, ServiceRequestStatus.WAITING_FOR_CUSTOMER, actor="x")
    transition(session, s, ServiceRequestStatus.RESOLVED, actor="x")


def test_approval_decision_is_final(session):
    a = Approval(code="AL-APR-000001", kind="QUOTATION", ref_type="Quotation", ref_id=1)
    session.add(a)
    session.flush()
    transition(session, a, ApprovalStatus.APPROVED, actor="sunitha")
    for target in (ApprovalStatus.REJECTED, ApprovalStatus.EXPIRED, ApprovalStatus.APPROVED):
        with pytest.raises(IllegalTransition):
            transition(session, a, target, actor="x")


def test_status_survives_reload_as_enum(session):
    e = _email(session)
    transition(session, e, EmailStatus.PARSED, actor="agent")
    session.commit()
    session.expire_all()
    loaded = session.scalars(select(EmailRecord)).one()
    assert loaded.status is EmailStatus.PARSED


def test_audit_detail_is_redacted_and_truncated(session):
    e = _email(session)
    transition(session, e, EmailStatus.FAILED, actor="agent",
               reason="failed with api_key=sk-ant-live-ZZZZZZZZZZ " + "x" * 800)
    row = session.scalars(select(ProcessingLog)).one()
    assert "ZZZZZZZZZZ" not in row.detail
    assert len(row.detail) <= 500
