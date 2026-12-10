"""Phase 7: forwarded customer emails. The agent summarises for the employee and never mails the customer."""
import email
import email.policy

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from advantaalogix_agent.core.exceptions import ClaudeRefused
from advantaalogix_agent.gmail.mock_gateway import MockGateway
from advantaalogix_agent.models.enums import EmailStatus, ServiceRequestStatus
from advantaalogix_agent.models.tables import Booking, Customer, EmailRecord, ServiceRequest
from advantaalogix_agent.schemas.classification import Intent
from advantaalogix_agent.schemas.service import CustomerAsk, ServiceExtraction
from advantaalogix_agent.services.workflow import run_cycle

from .eml_factory import AGENT, OWNER, make_eml
from .fake_llm import ScriptedLLM, classification

BODY = ("Forwarding this from the customer.\n\n---------- Forwarded message ----------\n"
        "From: Priya <priya@sampletraders.example>\nSubject: Booking BK-4471 change\n\n"
        "Hello, we are Sample Traders Pvt Ltd. Please move booking BK-4471 to the next sailing. "
        "We need confirmation by 20-Dec-2026. Thanks, Priya")


def ex(**kw):
    base = dict(category="Booking", summary="The customer wants booking BK-4471 moved to the next sailing.",
                customer_name="Sample Traders Pvt Ltd", customer_email="priya@sampletraders.example",
                references=["BK-4471"],
                asks=[CustomerAsk(text="Move the booking to the next sailing", quote="Please move booking BK-4471 to the next sailing")],
                deadlines=["20-Dec-2026"],
                suggested_reply="Dear Priya, thank you for your email. We will check the next sailing for booking BK-4471 and revert.",
                needs_person_reason="")
    base.update(kw)
    return ServiceExtraction(**base)


@pytest.fixture
def settings(make_settings, tmp_path):
    return make_settings(allowed_senders=OWNER, agent_mailbox=AGENT, data_dir=tmp_path / "data")


@pytest.fixture
def factory(session):
    return sessionmaker(bind=session.get_bind(), expire_on_commit=False)


@pytest.fixture
def box(tmp_path):
    d = tmp_path / "mail"
    d.mkdir()
    return d


def run(factory, settings, box, service, name="a", mid="<a@x>", **eml):
    (box / f"{name}.eml").write_bytes(make_eml(message_id=mid, subject=eml.pop("subject", "Fwd: change"),
                                                body=eml.pop("body", BODY), **eml))
    gw = MockGateway(box)
    out = run_cycle(factory, gw, settings, ScriptedLLM(classify=classification(Intent.SERVICE), service=service))
    return gw, out


def text_of(gw):
    msg = email.message_from_bytes(gw.sent[-1][0], policy=email.policy.default)
    return msg, msg.get_body(preferencelist=("plain",)).get_content()


def test_summary_goes_to_the_employee_only_with_a_suggested_reply_not_sent_to_the_customer(factory, settings, box):
    gw, out = run(factory, settings, box, ex())
    assert len(gw.sent) == 1 and out[0].reply == "SENT" and "SR-" in out[0].reason
    msg, text = text_of(gw)
    assert msg["To"] == OWNER and msg["Cc"] is None and "sampletraders" not in (msg["To"] or "")
    assert text.startswith("I have noted this customer request (SR-000001). Category: Booking.")
    assert "Nothing was sent to the customer" in text
    assert "Suggested reply (please check it and send it yourself; I have not sent it)" in text
    assert "\"Please move booking BK-4471 to the next sailing\"" in text and "20-Dec-2026" in text
    assert text.rstrip().endswith("Regards,\nAdvantaaLogix")
    with factory() as s:
        sr = s.scalars(select(ServiceRequest)).one()
        assert sr.status is ServiceRequestStatus.OPEN and sr.assigned_to == OWNER and sr.category == "Booking"
        assert s.scalars(select(EmailRecord)).one().status is EmailStatus.PROCESSED


def test_customer_and_booking_are_matched_only_from_records_and_unknowns_are_said(factory, settings, box):
    with factory() as s:
        c = Customer(name="Sample Traders Pvt Ltd")
        s.add(c)
        s.flush()
        s.add(Booking(reference="BK-4471", customer_id=c.id, state="CONFIRMED"))
        s.commit()
    gw, _ = run(factory, settings, box, ex())
    _, text = text_of(gw)
    assert "matched to Sample Traders Pvt Ltd in my records" in text
    assert "BK-4471: booking found, state CONFIRMED" in text
    with factory() as s:
        assert s.scalars(select(ServiceRequest)).one().booking_id is not None


def test_unknown_customer_and_booking_are_reported_not_created(factory, settings, box):
    gw, _ = run(factory, settings, box, ex())
    _, text = text_of(gw)
    assert "not in my records" in text and "no booking with this reference in my records" in text
    with factory() as s:
        assert s.scalars(select(Customer)).all() == [] and s.scalars(select(Booking)).all() == []


def test_a_reference_or_quote_claude_invents_is_dropped(factory, settings, box):
    bad = ex(references=["BK-4471", "BK-9999"], asks=[CustomerAsk(text="Refund the freight", quote="We want a full refund")],
             customer_name="Other Company Ltd")
    gw, _ = run(factory, settings, box, bad)
    _, text = text_of(gw)
    assert "BK-9999: no booking" not in text and "'BK-9999' is not clearly written" in text
    assert "refund" not in text.split("Please note:")[0].lower()
    assert "Customer: Not found in the email" in text


def test_a_draft_or_summary_with_a_figure_not_in_the_email_is_withheld(factory, settings, box):
    bad = ex(suggested_reply="Dear Priya, your booking will sail on 28-Dec-2026 and the cost is USD 450.",
             summary="The customer wants booking BK-4471 moved; the sailing is on 28-Dec-2026.")
    gw, _ = run(factory, settings, box, bad)
    _, text = text_of(gw)
    assert "No suggested reply: the draft contained figures that are not in the email" in text
    assert "28-Dec-2026" in text.split("Please note:")[1] and "USD 450" in text.split("Please note:")[1] or "450" in text
    assert "What the customer wants:" not in text and "summary was dropped" in text


def test_payment_confirmation_or_bank_details_are_never_drafted(factory, settings, box):
    gw, _ = run(factory, settings, box, ex(suggested_reply="Dear Priya, your payment has been received. Thank you."))
    assert "the draft was not safe to show: it confirms a payment" in text_of(gw)[1]


def test_needs_person_reason_withholds_the_draft_and_is_stated(factory, settings, box):
    gw, _ = run(factory, settings, box, ex(category="Billing", needs_person_reason="the customer asks us to change bank details"))
    _, text = text_of(gw)
    assert "A person must handle this one: the customer asks us to change bank details." in text
    assert "No suggested reply: a person must handle this" in text


def test_invalid_category_becomes_general_enquiry_and_is_said(factory, settings, box):
    gw, _ = run(factory, settings, box, ex(category="Complaint"))
    _, text = text_of(gw)
    assert "Category: General Enquiry." in text and "'Complaint' is not one of ours" in text


def test_a_follow_up_in_the_same_thread_updates_the_same_request(factory, settings, box):
    run(factory, settings, box, ex())
    gw, _ = run(factory, settings, box, ex(summary="The customer asks again about booking BK-4471."), name="b", mid="<b@x>",
                subject="Re: Fwd: change", in_reply_to="<a@x>", references=["<a@x>"],
                body="Customer chased. Please move booking BK-4471 to the next sailing. Sample Traders Pvt Ltd")
    _, text = text_of(gw)
    assert "continues an open request in the same thread" in text
    with factory() as s:
        assert len(s.scalars(select(ServiceRequest)).all()) == 1


def test_claude_refusing_tells_the_employee_and_records_nothing(factory, settings, box):
    def refuse(user):
        raise ClaudeRefused("no")
    gw, _ = run(factory, settings, box, refuse)
    assert "could not summarise this customer email reliably" in text_of(gw)[1]
    with factory() as s:
        assert s.scalars(select(ServiceRequest)).all() == []


def test_reminders_are_scheduled_for_an_open_service_request(factory, settings, box):
    from advantaalogix_agent.models.tables import ReminderJob
    run(factory, settings, box, ex())
    with factory() as s:
        jobs = s.scalars(select(ReminderJob)).all()
        assert [j.kind for j in jobs] == ["SERVICE_PENDING"] * 3 and {j.to_address for j in jobs} == {OWNER}
