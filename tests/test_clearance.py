"""Import clearance: invoice + technical write-up / catalogue are gathered, what is missing is asked for, and the
documents normally required for the goods are given. Reply to the sender only."""
from email import message_from_bytes, policy

import pytest
from sqlalchemy.orm import sessionmaker

from advantaalogix_agent.gmail.mock_gateway import MockGateway
from advantaalogix_agent.schemas.classification import (DocType, DocumentGuess, EmailClassification, Intent, IntentScore)
from advantaalogix_agent.schemas.extraction import LineItem
from advantaalogix_agent.schemas.info_answer import ChecklistItem, InfoAnswer, Section
from advantaalogix_agent.services.clearance_flow import missing_documents
from advantaalogix_agent.services.workflow import run_cycle

from .eml_factory import AGENT, OWNER, make_eml
from .fake_llm import ScriptedLLM, extraction
from .test_documents_route import pdf, put

INV = ["COMMERCIAL INVOICE", "Invoice No: INV-500", "LED strip light 5m", "Total USD 660.00"]
TECH = ["TECHNICAL WRITE-UP", "LED strip light 5m, 12V, IP65"]


def cls(intent, docs, conf=0.9):
    return EmailClassification(intents=[IntentScore(intent=intent, confidence=conf)], shipment_references=[],
                               customer_name=None, summary="s", needs_human=False, human_reason="",
                               documents=[DocumentGuess(attachment_index=i, doc_type=t, confidence=0.95, references=[])
                                          for i, t in enumerate(docs, start=1)])


def invoice_ex():
    row = LineItem(line_no="1", part_number="", description="LED strip light 5m", hsn="", quantity="10", unit="PCS",
                   unit_price="66.00", amount="660.00", count="", unit_weight="", line_weight="", page=1)
    return extraction(DocType.COMMERCIAL_INVOICE, "INV-500", [("INVOICE_NO", "INV-500")], line_items=[row])


ANSWER = InfoAnswer(topic="LED strip lights", checklist=[ChecklistItem(name="BIS CRS registration", status="Depends on the product"),
                                                       ChecklistItem(name="Commercial invoice", status="Mandatory")],
                    sections=[Section(heading="BIS certification", points=["Verify before shipment."])],
                    details_needed=["Exact model"], from_supplier=["Technical datasheet"],
                    recommendation="Confirm with the customs broker.", unclear_terms=[])


@pytest.fixture
def factory(session):
    return sessionmaker(bind=session.get_bind(), expire_on_commit=False)


def run(factory, make_settings, tmp_path, classify, files, body="Please advise the CCR for import clearance"):
    box = tmp_path / "mail"
    box.mkdir()
    put(box, "a", make_eml(message_id="<c1@x>", subject="CCR", body=body,
                           attachments=[(n, pdf(tmp_path, n, lines)) for n, lines in files]))
    settings = make_settings(allowed_senders=OWNER, agent_mailbox=AGENT, data_dir=tmp_path / "data")
    gw = MockGateway(box)
    llm = ScriptedLLM(classify=classify, extractions={"invoice.pdf": invoice_ex()}, info=ANSWER)
    out = run_cycle(factory, gw, settings, llm)
    text = message_from_bytes(gw.sent[0][0], policy=policy.default).get_body(("plain",)).get_content()
    return out, gw, text


def test_invoice_only_asks_for_catalogue_or_writeup_and_still_gives_the_documents(factory, make_settings, tmp_path):
    out, gw, text = run(factory, make_settings, tmp_path, cls(Intent.CLEARANCE, [DocType.COMMERCIAL_INVOICE]),
                        [("invoice.pdf", INV)])
    assert len(gw.sent) == 1 and text.startswith("NOT READY YET: I still need product catalogue or detailed technical write-up.")
    assert "- Commercial invoice: invoice.pdf" in text and "- Product catalogue: not received" in text
    assert "If there is no catalogue, please send detailed technical write-ups" in text
    assert "- LED strip light 5m" in text and "1. BIS CRS registration: Depends on the product" in text
    assert "Please reply to this email and tell me which one" not in text and "Regards,\nAdvantaaLogix" in text


def test_invoice_and_writeup_together_are_ready(factory, make_settings, tmp_path):
    out, gw, text = run(factory, make_settings, tmp_path, cls(Intent.CLEARANCE, [DocType.COMMERCIAL_INVOICE, DocType.TECHNICAL_WRITEUP]),
                        [("invoice.pdf", INV), ("writeup.pdf", TECH)])
    assert text.startswith("READY:") and "WHAT TO SEND" not in text


def test_ccr_wording_with_an_invoice_beats_an_unclear_classification(factory, make_settings, tmp_path):
    out, gw, text = run(factory, make_settings, tmp_path, cls(Intent.UNCLEAR, [DocType.COMMERCIAL_INVOICE]),
                        [("invoice.pdf", INV)])
    assert text.startswith("NOT READY YET")


def test_missing_list_rules():
    assert missing_documents({}) == [("commercial invoice", "Please send the commercial invoice."),
                                     ("product catalogue or detailed technical write-up", missing_documents({})[1][1])]
    assert missing_documents({"COMMERCIAL_INVOICE": ["a"], "CATALOGUE": ["b"]}) == []
