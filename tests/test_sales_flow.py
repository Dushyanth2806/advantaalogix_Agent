"""Phase 8: forwarded sales enquiries. Handover summary to the employee only; nothing goes to the prospect."""
import email
import email.policy

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from advantaalogix_agent.core.exceptions import ClaudeRefused
from advantaalogix_agent.gmail.mock_gateway import MockGateway
from advantaalogix_agent.models.enums import EmailStatus, OpportunityStatus
from advantaalogix_agent.models.tables import Contact, Customer, EmailRecord, Opportunity, ReminderJob
from advantaalogix_agent.schemas.classification import Intent
from advantaalogix_agent.schemas.sales import SalesExtraction
from advantaalogix_agent.services.workflow import run_cycle

from .eml_factory import AGENT, OWNER, make_eml
from .fake_llm import ScriptedLLM, classification

BODY = ("Please follow up this lead.\n\n---------- Forwarded message ----------\nFrom: Ravi <ravi@gadgetsco.example>\n\n"
        "Hi, Gadgetsco Pvt Ltd here. We want to ship 12 pallets of electronic goods from Shenzhen to Chennai by sea freight, "
        "FOB terms. Cargo will be ready by 10-Jan-2027. Please also arrange customs clearance. Regards, Ravi")


def ex(**kw):
    base = dict(customer_name="Gadgetsco Pvt Ltd", contact_name="Ravi", contact_email="ravi@gadgetsco.example",
                origin="Shenzhen", destination="Chennai", goods="electronic goods", transport_mode="sea freight",
                quantity="12 pallets", ready_date="10-Jan-2027", incoterm="FOB", needs=["customs clearance"],
                source_snippet="We want to ship 12 pallets of electronic goods from Shenzhen to Chennai by sea freight",
                is_enquiry=True)
    base.update(kw)
    return SalesExtraction(**base)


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


def run(factory, settings, box, sales, name="a", mid="<a@x>", body=BODY, **eml):
    (box / f"{name}.eml").write_bytes(make_eml(message_id=mid, subject=eml.pop("subject", "Fwd: enquiry"), body=body, **eml))
    gw = MockGateway(box)
    run_cycle(factory, gw, settings, ScriptedLLM(classify=classification(Intent.SALES), sales=sales))
    return gw


def text_of(gw):
    msg = email.message_from_bytes(gw.sent[-1][0], policy=email.policy.default)
    return msg, msg.get_body(preferencelist=("plain",)).get_content()


def test_complete_enquiry_is_recorded_and_handover_goes_to_the_sender_only(factory, settings, box):
    gw = run(factory, settings, box, ex(transport_mode="sea freight"))
    msg, text = text_of(gw)
    assert len(gw.sent) == 1 and msg["To"] == OWNER and msg["Cc"] is None
    assert text.startswith("I have noted this sales enquiry (OP-000001).")
    assert "Nothing was sent to the customer, the booking team or anyone else" in text
    assert "Goods (what is being shipped): electronic goods" in text and "Terms (for example EXW or FOB): FOB" in text
    assert "In the customer's words: \"We want to ship 12 pallets" in text
    assert "Other requests: customs clearance" in text
    assert "Nothing is missing" in text and "I have not quoted any price" in text
    assert text.rstrip().endswith("Regards,\nAdvantaaLogix")
    with factory() as s:
        opp = s.scalars(select(Opportunity)).one()
        assert opp.status is OpportunityStatus.NEW and opp.code == "OP-000001" and opp.owner_user == OWNER
        assert opp.origin == "Shenzhen" and opp.destination == "Chennai"
        assert s.scalars(select(Customer)).one().name == "Gadgetsco Pvt Ltd"
        assert s.scalars(select(Contact)).one().email == "ravi@gadgetsco.example"
        assert s.scalars(select(EmailRecord)).one().status is EmailStatus.PROCESSED


def test_follow_up_reminders_are_scheduled_to_the_sender_at_the_configured_days(factory, settings, box):
    run(factory, settings, box, ex())
    with factory() as s:
        jobs = s.scalars(select(ReminderJob).order_by(ReminderJob.due_at)).all()
        assert [j.kind for j in jobs] == ["FOLLOW_UP"] * 3 and {j.to_address for j in jobs} == {OWNER}
        assert (jobs[2].due_at - jobs[0].due_at).days == 11


def test_missing_details_are_listed_and_questions_are_written_in_fixed_words(factory, settings, box):
    gw = run(factory, settings, box, ex(quantity="", ready_date="", incoterm="", transport_mode=""))
    _, text = text_of(gw)
    assert "Still missing before this can be handed over:" in text
    for label in ("Mode (air or sea)", "Quantity (weight, volume, packages or containers)", "Cargo ready date or timeline",
                  "Terms (for example EXW or FOB)"):
        assert f"- {label}" in text
    assert "Quantity (weight, volume, packages or containers): Not found" in text
    assert "Please could you tell us whether it is by air or by sea;" in text


def test_a_value_claude_invents_is_dropped_and_shown_as_missing(factory, settings, box):
    gw = run(factory, settings, box, ex(destination="Mumbai", needs=["door delivery"]))
    _, text = text_of(gw)
    assert "Destination: Not found" in text and "'Mumbai' (destination) is not clearly written" in text
    assert "door delivery" not in text.split("Please note:")[0]


def test_existing_customer_is_matched_and_not_duplicated(factory, settings, box):
    with factory() as s:
        s.add(Customer(name="Gadgetsco Pvt Ltd"))
        s.commit()
    gw = run(factory, settings, box, ex())
    _, text = text_of(gw)
    assert "existing customer Gadgetsco Pvt Ltd" in text
    with factory() as s:
        assert len(s.scalars(select(Customer)).all()) == 1


def test_a_follow_up_in_the_thread_updates_the_same_enquiry_and_never_replaces_recorded_values(factory, settings, box):
    run(factory, settings, box, ex(quantity=""))
    gw = run(factory, settings, box, ex(origin="", destination="Chennai", quantity="12 pallets"), name="b", mid="<b@x>",
             subject="Re: Fwd: enquiry", in_reply_to="<a@x>", references=["<a@x>"],
             body="More from the customer: 12 pallets, to Chennai. Gadgetsco Pvt Ltd")
    _, text = text_of(gw)
    assert "continues an open enquiry" in text and "Origin (where the cargo is picked up or loaded): Shenzhen" in text
    with factory() as s:
        assert len(s.scalars(select(Opportunity)).all()) == 1
        assert len(s.scalars(select(ReminderJob)).all()) == 3          # reminders are not scheduled twice


def test_an_email_that_is_not_an_enquiry_records_nothing(factory, settings, box):
    gw = run(factory, settings, box, ex(is_enquiry=False))
    assert "I did not record a sales enquiry" in text_of(gw)[1]
    with factory() as s:
        assert s.scalars(select(Opportunity)).all() == [] and s.scalars(select(Customer)).all() == []


def test_claude_refusing_tells_the_sender_and_records_nothing(factory, settings, box):
    def refuse(user):
        raise ClaudeRefused("no")
    gw = run(factory, settings, box, refuse)
    assert "could not read this enquiry reliably" in text_of(gw)[1]
    with factory() as s:
        assert s.scalars(select(Opportunity)).all() == []
