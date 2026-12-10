"""A report covers this email's documents only; an email that asks for two things gets both in one reply."""
from email import message_from_bytes, policy

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from advantaalogix_agent.gmail.mock_gateway import MockGateway
from advantaalogix_agent.models.enums import EmailStatus
from advantaalogix_agent.models.tables import EmailRecord, OutgoingMessage
from advantaalogix_agent.schemas.classification import DocType, DocumentGuess, EmailClassification, Intent, IntentScore
from advantaalogix_agent.services.workflow import run_cycle

from .eml_factory import AGENT, OWNER, make_eml
from .fake_llm import ScriptedLLM, classification
from .test_documents_route import HAWB_LINES, INVOICE_LINES, hawb_extraction, invoice_extraction, pdf, put


@pytest.fixture
def box(tmp_path):
    d = tmp_path / "mail"
    d.mkdir()
    return d


@pytest.fixture
def factory(session):
    return sessionmaker(bind=session.get_bind(), expire_on_commit=False)


def settings_for(make_settings, tmp_path, **kw):
    kw.setdefault("checkpoints_enabled", False)             # these tests are about the general report
    return make_settings(allowed_senders=OWNER, agent_mailbox=AGENT, data_dir=tmp_path / "data", **kw)


def body(gw, n=0):
    return message_from_bytes(gw.sent[n][0], policy=policy.default).get_body(("plain",)).get_content()


def both(guesses=()):
    return EmailClassification(
        intents=[IntentScore(intent=Intent.DOCUMENTS, confidence=0.9), IntentScore(intent=Intent.COST, confidence=0.8)],
        shipment_references=[], customer_name=None, documents=list(guesses), summary="check the data and the cost calculation",
        needs_human=False, human_reason="")


# ---------------- scope: this email's documents only ----------------
def _two_emails(box, tmp_path):
    put(box, "a1", make_eml(message_id="<c1@x>", subject="first", body="Please verify the attached.", attachments=[
        ("invoice.pdf", pdf(tmp_path, "i.pdf", INVOICE_LINES)), ("hawb.pdf", pdf(tmp_path, "h.pdf", HAWB_LINES))]))
    put(box, "a2", make_eml(message_id="<c2@x>", subject="second", body="Please verify the attached.", attachments=[
        ("hawb2.pdf", pdf(tmp_path, "h2.pdf", HAWB_LINES + ["Remarks: second copy"]))]))


def _llm():
    return ScriptedLLM(classify=classification(),
                       extractions={"invoice.pdf": invoice_extraction(), "hawb.pdf": hawb_extraction(), "hawb2.pdf": hawb_extraction()})


def test_earlier_documents_of_the_shipment_are_not_shown_when_only_one_new_file_arrives(factory, make_settings, box, tmp_path):
    settings = settings_for(make_settings, tmp_path, verification_scope="email")
    _two_emails(box, tmp_path)
    gw = MockGateway(box)
    run_cycle(factory, gw, settings, _llm())
    assert len(gw.sent) == 2
    second = body(gw, 1)
    assert "hawb2.pdf" in second and "invoice.pdf" not in second
    checked = second.split("WHAT I CHECKED")[1].split("ERRORS THAT MUST BE FIXED")[0]
    assert "invoice" not in checked.lower() and "INV-500" not in checked                    # no earlier document is listed
    assert "commercial invoice: it is needed" not in second.lower()                          # and it is not asked for again
    assert "earlier errors fixed" not in second and "still open" not in second


def test_the_same_scenario_in_case_scope_still_shows_the_whole_shipment(factory, make_settings, box, tmp_path):
    settings = settings_for(make_settings, tmp_path, verification_scope="case")
    _two_emails(box, tmp_path)
    gw = MockGateway(box)
    run_cycle(factory, gw, settings, _llm())
    assert "invoice.pdf" in body(gw, 1)


def test_a_file_sent_again_with_the_same_content_is_shown(factory, make_settings, box, tmp_path):
    settings = settings_for(make_settings, tmp_path, verification_scope="email")
    put(box, "a1", make_eml(message_id="<c1@x>", subject="first", body="Please verify.", attachments=[
        ("invoice.pdf", pdf(tmp_path, "i.pdf", INVOICE_LINES)), ("hawb.pdf", pdf(tmp_path, "h.pdf", HAWB_LINES))]))
    put(box, "a2", make_eml(message_id="<c2@x>", subject="second", body="Please verify again.", attachments=[
        ("invoice.pdf", pdf(tmp_path, "i.pdf", INVOICE_LINES)),                      # the same file, the same content
        ("hawb2.pdf", pdf(tmp_path, "h2.pdf", HAWB_LINES + ["Remarks: second copy"]))]))
    gw = MockGateway(box)
    run_cycle(factory, gw, settings, _llm())
    second = body(gw, 1)
    assert "invoice.pdf" in second or "commercial invoice" in second.lower()


# ---------------- an email that asks for two things ----------------
def test_a_request_for_documents_and_cost_gets_one_reply_with_both(factory, make_settings, box, tmp_path):
    settings = settings_for(make_settings, tmp_path, verification_scope="email", verification_reply_style="short")
    put(box, "a", make_eml(message_id="<d1@x>", subject="check", body="check the data and cost calculation", attachments=[
        ("invoice.pdf", pdf(tmp_path, "i.pdf", INVOICE_LINES)), ("hawb.pdf", pdf(tmp_path, "h.pdf", HAWB_LINES))]))
    guesses = [DocumentGuess(attachment_index=1, doc_type=DocType.COMMERCIAL_INVOICE, confidence=0.95, references=[]),
               DocumentGuess(attachment_index=2, doc_type=DocType.HAWB, confidence=0.95, references=[])]
    llm = ScriptedLLM(classify=both(guesses), extractions={"invoice.pdf": invoice_extraction(), "hawb.pdf": hawb_extraction()})
    gw = MockGateway(box)
    out = run_cycle(factory, gw, settings, llm)
    assert out[0].reply == "SENT" and len(gw.sent) == 1                        # ONE reply
    text = body(gw)
    assert "You did not say what you needed" not in text
    assert ("Your email seems to ask for more than one thing (document verification and a cost calculation). "
            "I have done the document check, and the cost calculation at the end in this one reply.") in text
    assert "COST CALCULATION" in text and text.index("COST CALCULATION") < text.index("Regards,")
    assert text.rstrip().endswith("Regards,\nAdvantaaLogix") and text.count("Regards,") == 1
    with factory() as s:
        assert s.scalars(select(EmailRecord)).one().status is EmailStatus.PROCESSED
        assert len(s.scalars(select(OutgoingMessage)).all()) == 1


def test_a_cost_failure_does_not_stop_the_document_report(factory, make_settings, box, tmp_path, monkeypatch):
    from advantaalogix_agent.services import workflow
    monkeypatch.setattr(workflow, "run_cost", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    settings = settings_for(make_settings, tmp_path, verification_scope="email", verification_reply_style="short")
    put(box, "a", make_eml(message_id="<d2@x>", subject="check", body="check the data and cost calculation", attachments=[
        ("invoice.pdf", pdf(tmp_path, "i.pdf", INVOICE_LINES)), ("hawb.pdf", pdf(tmp_path, "h.pdf", HAWB_LINES))]))
    guesses = [DocumentGuess(attachment_index=1, doc_type=DocType.COMMERCIAL_INVOICE, confidence=0.95, references=[])]
    llm = ScriptedLLM(classify=both(guesses), extractions={"invoice.pdf": invoice_extraction(), "hawb.pdf": hawb_extraction()})
    gw = MockGateway(box)
    run_cycle(factory, gw, settings, llm)
    text = body(gw)
    assert "I could not complete the cost calculation" in text and "Documents checked:" in text and len(gw.sent) == 1
