"""An unclear email with shipping documents attached: the documents are verified anyway and the report says so."""
from email import message_from_bytes, policy

import pytest
from sqlalchemy.orm import sessionmaker

from advantaalogix_agent.gmail.mock_gateway import MockGateway
from advantaalogix_agent.schemas.classification import (DocType, DocumentGuess, EmailClassification, Intent,
                                                        IntentScore)
from advantaalogix_agent.services.workflow import run_cycle

from .eml_factory import AGENT, OWNER, make_eml
from .fake_llm import ScriptedLLM
from .test_documents_route import INVOICE_LINES, HAWB_LINES, hawb_extraction, invoice_extraction, pdf, put


def unclear(docs):
    return EmailClassification(
        intents=[IntentScore(intent=Intent.UNCLEAR, confidence=0.9)], shipment_references=[], customer_name=None,
        documents=docs, summary="Documents sent without a request", needs_human=True, human_reason="no instruction")


def guess(index, kind, conf=0.95):
    return DocumentGuess(attachment_index=index, doc_type=kind, confidence=conf, references=[])


@pytest.fixture
def box(tmp_path):
    d = tmp_path / "mail"
    d.mkdir()
    return d


@pytest.fixture
def factory(session):
    return sessionmaker(bind=session.get_bind(), expire_on_commit=False)


def settings_with(make_settings, tmp_path, **kw):
    return make_settings(allowed_senders=OWNER, agent_mailbox=AGENT, data_dir=tmp_path / "data", **kw)


def two_documents(box, tmp_path):
    put(box, "a", make_eml(message_id="<u1@x>", subject="docs", body="see attached",
                           attachments=[("invoice.pdf", pdf(tmp_path, "i.pdf", INVOICE_LINES)),
                                        ("hawb.pdf", pdf(tmp_path, "h.pdf", HAWB_LINES))]))


def reply_text(gw):
    return message_from_bytes(gw.sent[0][0], policy=policy.default).get_body(("plain",)).get_content()


def test_unclear_email_with_shipping_documents_is_simply_verified_without_an_assumed_line(factory, make_settings, box, tmp_path):
    settings = settings_with(make_settings, tmp_path)
    two_documents(box, tmp_path)
    llm = ScriptedLLM(classify=unclear([guess(1, DocType.COMMERCIAL_INVOICE), guess(2, DocType.HAWB)]),
                      extractions={"invoice.pdf": invoice_extraction(), "hawb.pdf": hawb_extraction()})
    gw = MockGateway(box)
    out = run_cycle(factory, gw, settings, llm)
    assert out[0].reply == "SENT" and len(gw.sent) == 1                       # one reply only
    body = reply_text(gw)
    assert "You did not say what you needed" not in body and "I assumed" not in body
    assert body.rstrip().endswith("Regards,\nAdvantaaLogix")
    assert llm.extract_calls == ["invoice.pdf", "hawb.pdf"]                   # the verification really ran


def test_the_flag_turns_it_off_and_the_sender_is_asked_instead(factory, make_settings, box, tmp_path):
    settings = settings_with(make_settings, tmp_path, assume_document_verification=False)
    two_documents(box, tmp_path)
    llm = ScriptedLLM(classify=unclear([guess(1, DocType.COMMERCIAL_INVOICE), guess(2, DocType.HAWB)]))
    gw = MockGateway(box)
    run_cycle(factory, gw, settings, llm)
    body = reply_text(gw)
    assert body.startswith("I could not tell what you need, so I have not started any work.")
    assert "What I could see in your email:" in body and "invoice.pdf: commercial invoice" in body
    assert "1. Shipment cost calculation" in body
    assert llm.extract_calls == []                                            # nothing was read or checked


def test_never_a_menu_documents_that_are_not_shipping_documents_are_still_checked(factory, make_settings, box, tmp_path):
    settings = settings_with(make_settings, tmp_path)
    put(box, "a", make_eml(message_id="<u2@x>", subject="x", body="see attached",
                           attachments=[("a.pdf", pdf(tmp_path, "a.pdf", ["Some readable page of text"]))]))
    llm = ScriptedLLM(classify=unclear([guess(1, DocType.BANK_STATEMENT)]))
    gw = MockGateway(box)
    run_cycle(factory, gw, settings, llm)
    body = reply_text(gw)
    assert "1. Shipment cost calculation" not in body and "I could not tell what you need" not in body


def test_unclear_email_without_attachments_is_told_no_document_was_attached_not_a_menu(factory, make_settings, box, tmp_path):
    settings = settings_with(make_settings, tmp_path)
    put(box, "a", make_eml(message_id="<u3@x>", subject="hi", body="hello"))
    gw = MockGateway(box)
    run_cycle(factory, gw, settings, ScriptedLLM(classify=unclear([])))
    body = reply_text(gw)
    assert body.startswith("I could not check anything because no document was attached")
    assert "1. Shipment cost calculation" not in body


def test_a_file_that_cannot_be_read_is_named_and_there_is_no_menu(factory, make_settings, box, tmp_path):
    settings = settings_with(make_settings, tmp_path)
    put(box, "a", make_eml(message_id="<u4@x>", subject="x", body="verify",
                           attachments=[("tool.exe", b"MZ")]))
    gw = MockGateway(box)
    run_cycle(factory, gw, settings, ScriptedLLM(classify=unclear([])))
    body = reply_text(gw)
    assert "tool.exe" in body and "1. Shipment cost calculation" not in body
