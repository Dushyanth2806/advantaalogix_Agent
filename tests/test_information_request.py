"""A question asking us for information ("required documents") is a customer service request and gets a specific
answer, without a menu and without links (links only when the sender asks for the sources)."""
import email
import email.policy

import pytest
from sqlalchemy.orm import sessionmaker

from advantaalogix_agent.gmail.mock_gateway import MockGateway
from advantaalogix_agent.schemas.classification import EmailClassification, Intent, IntentScore
from advantaalogix_agent.schemas.info_answer import ChecklistItem, InfoAnswer, Section
from advantaalogix_agent.schemas.service import ServiceExtraction
from advantaalogix_agent.services.workflow import run_cycle

from .eml_factory import AGENT, OWNER, make_eml
from .fake_llm import ScriptedLLM, classification

QUESTION = "Pls check and update required documents for import clearance of LED light strips"
BODY = QUESTION + ". We also need the CCR."


def service(**kw):
    base = dict(category="Documentation", summary="The sender asks which documents are required for import clearance.",
                customer_name="", customer_email="", references=[], asks=[], deadlines=[], suggested_reply="",
                information_request=QUESTION, needs_person_reason="")
    base.update(kw)
    return ServiceExtraction(**base)


def answer(**kw):
    base = dict(topic="import clearance of LED light strips",
                checklist=[ChecklistItem(name="Commercial invoice", status="Mandatory"),
                           ChecklistItem(name="BIS registration", status="Depends on the product")],
                sections=[Section(heading="BIS certification", points=["Verify before shipment whether it applies."])],
                details_needed=["Exact model and electrical configuration"],
                from_supplier=["Technical datasheet", "Packing list"],
                recommendation="Do not ship before the customs broker confirms the classification.",
                unclear_terms=["CCR"])
    base.update(kw)
    return InfoAnswer(**base)


@pytest.fixture
def settings(make_settings, tmp_path):
    return make_settings(allowed_senders=OWNER, agent_mailbox=AGENT, data_dir=tmp_path / "data")


def run(session, settings, tmp_path, llm, body=BODY, mid="<a@x>", name="a", gw=None):
    box = tmp_path / "mail"
    box.mkdir(exist_ok=True)
    (box / f"{name}.eml").write_bytes(make_eml(message_id=mid, subject="Required documents", body=body))
    gw = gw or MockGateway(box)
    run_cycle(sessionmaker(bind=session.get_bind(), expire_on_commit=False), gw, settings, llm)
    msg = email.message_from_bytes(gw.sent[-1][0], policy=email.policy.default)
    return msg.get_body(preferencelist=("plain",)).get_content()


def test_low_confidence_required_documents_question_is_answered_not_a_menu(session, settings, tmp_path):
    llm = ScriptedLLM(classify=classification(Intent.SERVICE, conf=0.4), service=service(), info=answer())
    text = run(session, settings, tmp_path, llm)
    assert "I could not tell what you need" not in text and "Please reply to this email and tell me which one" not in text
    assert text.startswith("ANSWER TO YOUR QUESTION")
    for heading in ("DOCUMENT CHECKLIST", "IMPORTANT REGULATORY REQUIREMENTS", "BIS certification:",
                    "PRODUCT DETAILS NEEDED TO CONFIRM THE EXACT REQUIREMENTS", "DOCUMENTS TO OBTAIN FROM THE SUPPLIER", "RECOMMENDATION"):
        assert heading in text
    assert "1. Commercial invoice: Mandatory" in text and "2. BIS registration: Depends on the product" in text
    assert "I did not understand these words in your question" in text and "CCR" in text
    assert "Regards,\nAdvantaaLogix" in text and "I have noted this customer request" not in text


def test_numbers_and_links_not_in_the_extracts_are_dropped_and_said(session, settings, tmp_path):
    bad = answer(sections=[Section(heading="Duty", points=["Basic duty is 20 percent.", "See https://example.com now."]),
                           Section(heading="BIS certification", points=["Verify before shipment."])])
    llm = ScriptedLLM(classify=classification(Intent.SERVICE, conf=0.9), service=service(), info=bad)
    text = run(session, settings, tmp_path, llm)
    assert "20 percent" not in text and "example.com" not in text and "BIS certification:" in text
    assert "point(s) were left out because they contained numbers I cannot verify" in text


def test_when_the_answer_fails_nothing_is_guessed(session, settings, tmp_path):
    llm = ScriptedLLM(classify=classification(Intent.SERVICE, conf=0.9), service=service(), info=None)
    text = run(session, settings, tmp_path, llm)
    assert "I could not write a reliable answer" in text and "Commercial invoice" not in text


def test_required_documents_wording_beats_an_unclear_classification(session, settings, tmp_path):
    llm = ScriptedLLM(classify=classification(Intent.UNCLEAR, conf=0.9), service=service(), info=answer())
    assert run(session, settings, tmp_path, llm).startswith("ANSWER TO YOUR QUESTION")


def test_service_and_clearance_together_is_one_request_and_is_answered(session, settings, tmp_path):
    both = EmailClassification(intents=[IntentScore(intent=Intent.SERVICE, confidence=0.8),
                                        IntentScore(intent=Intent.CLEARANCE, confidence=0.8)],
                               shipment_references=[], customer_name=None, documents=[], summary="s",
                               needs_human=True, human_reason="two things")
    llm = ScriptedLLM(classify=both, service=service(), info=answer())
    text = run(session, settings, tmp_path, llm)
    assert text.startswith("ANSWER TO YOUR QUESTION") and "I could not tell what you need" not in text


def web(text, cites):
    return (text, cites)


def test_official_findings_shape_the_answer_but_links_are_hidden_until_asked(session, make_settings, tmp_path):
    line = "- IEC is issued by DGFT."
    cites = [(len(line), "https://content.dgft.gov.in/x.pdf", "FTP", "IEC will be issued by DGFT")]
    seen = {}

    def info(user):
        seen["user"] = user
        return answer()

    llm = ScriptedLLM(classify=classification(Intent.SERVICE, conf=0.9), service=service(), info=info)
    llm.web_search = (line + "\n- A blog says more.", cites)
    st = make_settings(allowed_senders=OWNER, agent_mailbox=AGENT, data_dir=tmp_path / "data", web_research_enabled=True)
    box = tmp_path / "mail"
    box.mkdir()
    gw = MockGateway(box)
    out = run(session, st, tmp_path, llm, gw=gw)
    assert "IEC is issued by DGFT" in seen["user"]                                    # the answer writer got the extract
    assert "dgft.gov.in" not in out and "https://" not in out and "Page says" not in out
    assert "Checked against official Indian government websites" in out and "ask me for the sources" in out

    # the sender asks for the sources in a reply in the same thread: now the links are shown
    (box / "b.eml").write_bytes(make_eml(message_id="<b@x>", subject="Re: Required documents", in_reply_to="<a@x>",
                                         references=["<a@x>"], body="Pls send the websites you used"))
    llm2 = ScriptedLLM(classify=classification(Intent.SERVICE, conf=0.9),
                       service=service(information_request="", asks_for_sources=True))
    run_cycle(sessionmaker(bind=session.get_bind(), expire_on_commit=False), gw, st, llm2)
    msg = email.message_from_bytes(gw.sent[-1][0], policy=email.policy.default)
    shown = msg.get_body(preferencelist=("plain",)).get_content()
    assert shown.startswith("SOURCES") and "https://content.dgft.gov.in/x.pdf" in shown and "IEC will be issued by DGFT" in shown


def test_when_the_web_lookup_fails_the_reply_says_so(session, make_settings, tmp_path):
    llm = ScriptedLLM(classify=classification(Intent.SERVICE, conf=0.9), service=service(), info=answer())
    st = make_settings(allowed_senders=OWNER, agent_mailbox=AGENT, data_dir=tmp_path / "data", web_research_enabled=True)
    out = run(session, st, tmp_path, llm)
    assert "I could not reach the official websites this time" in out and "Commercial invoice" in out
