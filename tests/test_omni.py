"""Run-all mode (owner decision 2026-12-08): every check runs on every email, no menu, no guessing, one reply."""
import email
import email.policy

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from advantaalogix_agent.gmail.mock_gateway import MockGateway
from advantaalogix_agent.models.tables import AskedQuestion, ServiceRequest, ShipmentMemory
from advantaalogix_agent.schemas.classification import DocType, DocumentGuess, EmailClassification, Intent, IntentScore
from advantaalogix_agent.schemas.cost import CostDimension, CostExtraction
from advantaalogix_agent.services.memory import recall, remember
from advantaalogix_agent.services.workflow import run_cycle

from .eml_factory import AGENT, OWNER, make_eml
from .fake_llm import ScriptedLLM, classification, empty_cost
from .test_cost_flow import BODY, body_extraction, fact, rate
from .test_documents_route import HAWB_LINES, INVOICE_LINES, hawb_extraction, invoice_extraction, pdf, put

MENU = "Please reply to this email and tell me which one"


@pytest.fixture
def settings(make_settings, tmp_path):
    return make_settings(allowed_senders=OWNER, agent_mailbox=AGENT, data_dir=tmp_path / "data", run_all_modules=True)


@pytest.fixture
def factory(session):
    return sessionmaker(bind=session.get_bind(), expire_on_commit=False)


@pytest.fixture
def box(tmp_path):
    d = tmp_path / "mail"
    d.mkdir()
    return d


def text_of(gw, index=-1):
    msg = email.message_from_bytes(gw.sent[index][0], policy=email.policy.default)
    return msg.get_body(preferencelist=("plain",)).get_content()


def unclear(docs=()):
    return EmailClassification(intents=[IntentScore(intent=Intent.UNCLEAR, confidence=0.9)], shipment_references=[],
                               customer_name=None, documents=list(docs), summary="s", needs_human=True, human_reason="x")


def guess(i, kind):
    return DocumentGuess(attachment_index=i, doc_type=kind, confidence=0.95, references=[])


def test_documents_are_checked_without_any_menu_or_assumption(factory, settings, box, tmp_path):
    put(box, "a", make_eml(message_id="<o1@x>", subject="docs", body="see attached", attachments=[
        ("invoice.pdf", pdf(tmp_path, "i.pdf", INVOICE_LINES)), ("hawb.pdf", pdf(tmp_path, "h.pdf", HAWB_LINES))]))
    llm = ScriptedLLM(classify=unclear([guess(1, DocType.COMMERCIAL_INVOICE), guess(2, DocType.HAWB)]),
                      extractions={"invoice.pdf": invoice_extraction(), "hawb.pdf": hawb_extraction()})
    gw = MockGateway(box)
    out = run_cycle(factory, gw, settings, llm)
    body = text_of(gw)
    assert out[0].reply == "SENT" and len(gw.sent) == 1 and "DOCUMENT CHECK" in body
    assert MENU not in body and "assumed" not in body.lower() and "You did not say" not in body
    assert llm.extract_calls == ["invoice.pdf", "hawb.pdf"] and body.rstrip().endswith("Regards,\nAdvantaaLogix")


def test_cost_with_rates_is_calculated_in_the_same_run_and_comes_first_when_it_is_the_main_ask(factory, settings, box, tmp_path):
    put(box, "a", make_eml(message_id="<o2@x>", subject="Cost please", body=BODY, attachments=[
        ("invoice.pdf", pdf(tmp_path, "i.pdf", INVOICE_LINES))]))
    both = EmailClassification(intents=[IntentScore(intent=Intent.COST, confidence=0.95),
                                        IntentScore(intent=Intent.DOCUMENTS, confidence=0.5)], shipment_references=[],
                               customer_name=None, documents=[guess(1, DocType.COMMERCIAL_INVOICE)], summary="s",
                               needs_human=False, human_reason="")
    llm = ScriptedLLM(classify=both, cost=body_extraction(), extractions={"invoice.pdf": invoice_extraction()})
    gw = MockGateway(box)
    run_cycle(factory, gw, settings, llm)
    body = text_of(gw)
    assert len(gw.sent) == 1 and MENU not in body
    assert body.index("COST CALCULATION") < body.index("DOCUMENT CHECK")          # the main ask is first
    assert "Total USD: USD 525" in body


def test_a_module_with_nothing_to_work_on_is_left_out_and_next_steps_are_suggested(factory, settings, box):
    put(box, "a", make_eml(message_id="<o3@x>", subject="hi", body="hello"))
    gw = MockGateway(box)
    run_cycle(factory, gw, settings, ScriptedLLM(classify=unclear()))
    body = text_of(gw)
    assert MENU not in body and "COST CALCULATION" not in body and "SHIPMENT TRACKING" not in body
    assert "WHAT TO WRITE NEXT TIME" in body and "Missing: documents" in body and "Missing: rates" in body
    assert "Missing: tracking number" in body
    with factory() as s:                                    # and the missing information is a customer service request
        sr = s.scalars(select(ServiceRequest).where(ServiceRequest.category == "Missing information")).all()
    assert len(sr) == 1 and "Missing information the sender can supply" in sr[0].summary


NO_TERMS = ("Please calculate the cost. Air freight. Gross weight 100 kg, 2 cartons of 50 x 50 x 50 cm. "
            "Air freight USD 5 per kg. AWB 07405720783.")


def no_terms_extraction():
    ex = body_extraction()
    ex.facts = [f for f in ex.facts if f.name != "INCOTERM"]
    return ex


def test_exw_or_fob_is_asked_once_in_a_thread_with_an_example_and_not_in_the_next_reply(factory, settings, box):
    put(box, "a", make_eml(message_id="<q1@x>", subject="Cost", body=NO_TERMS))
    llm = ScriptedLLM(classify=classification(Intent.COST, 0.9, refs=["07405720783"]), cost=no_terms_extraction())
    gw = MockGateway(box)
    run_cycle(factory, gw, settings, llm)
    first = text_of(gw)
    assert "Is the shipment EXW (ex works) or FOB?" in first and "Missing: EXW or FOB" in first and 'Terms: FOB' in first
    # the sender writes again in the same thread without answering: it is not asked a second time
    put(box, "b", make_eml(message_id="<q2@x>", subject="Re: Cost", in_reply_to="<q1@x>", references=["<q1@x>"],
                           body="Any update? AWB 07405720783"))
    run_cycle(factory, gw, settings, llm)
    second = text_of(gw)
    assert "Is the shipment EXW (ex works) or FOB?" not in second and "Missing: EXW or FOB" not in second
    assert "I asked about this earlier in this thread" in second
    with factory() as s:
        assert s.scalars(select(AskedQuestion).where(AskedQuestion.key == "TERMS")).all()


def test_terms_told_earlier_for_the_same_shipment_are_used_in_a_new_thread_and_not_for_another(factory, settings, box, session):
    remember(session, ["07405720783"], "TERMS", "FOB", "your email EM-000001", "t-old")
    session.commit()
    put(box, "a", make_eml(message_id="<n1@x>", subject="New thread", body=NO_TERMS))
    llm = ScriptedLLM(classify=classification(Intent.COST, 0.9, refs=["07405720783"]), cost=no_terms_extraction())
    gw = MockGateway(box)
    run_cycle(factory, gw, settings, llm)
    body = text_of(gw)
    assert "I used what you told me earlier about this shipment: terms FOB" in body
    assert "Is the shipment EXW (ex works) or FOB?" not in body and "Missing: EXW or FOB" not in body

    # another shipment (a different number) does not get it
    put(box, "b", make_eml(message_id="<n2@x>", subject="Other", body=NO_TERMS.replace("07405720783", "99999999999")))
    llm2 = ScriptedLLM(classify=classification(Intent.COST, 0.9, refs=["99999999999"]), cost=no_terms_extraction())
    run_cycle(factory, gw, settings, llm2)
    assert "Is the shipment EXW (ex works) or FOB?" in text_of(gw)


def test_memory_keeps_the_newest_answer_per_shipment(session):
    remember(session, ["AWB 074-0572 0783"], "TERMS", "EXW", "one", "t1")
    remember(session, ["07405720783"], "TERMS", "FOB", "two", "t2")
    assert recall(session, ["07405720783"])["TERMS"][0] == "FOB"
    assert recall(session, ["99999999999"]) == {}


def test_terms_stated_in_an_email_are_remembered_for_that_shipments_numbers(factory, settings, box):
    put(box, "a", make_eml(message_id="<m1@x>", subject="Cost", body=BODY + " AWB 07405720783."))
    llm = ScriptedLLM(classify=classification(Intent.COST, 0.9, refs=["07405720783"]), cost=body_extraction())
    run_cycle(factory, MockGateway(box), settings, llm)
    with factory() as s:
        rows = {(r.name, r.value) for r in s.scalars(select(ShipmentMemory))}
    assert ("TERMS", "FOB") in rows and ("TRANSPORT", "air") in rows


def test_terms_shown_by_the_documents_are_remembered_for_the_shipment(factory, settings, box, tmp_path):
    from .test_documents_route import invoice_extraction
    ex = invoice_extraction()
    ex.fields.append(type(ex.fields[0])(name=ex.fields[0].name.__class__("INCOTERMS"), value="EXW Shenzhen", page=1, confidence=0.9))
    put(box, "a", make_eml(message_id="<d1@x>", subject="docs", body="see attached",
                           attachments=[("invoice.pdf", pdf(tmp_path, "i.pdf", INVOICE_LINES + ["Incoterms: EXW Shenzhen"]))]))
    llm = ScriptedLLM(classify=unclear([guess(1, DocType.COMMERCIAL_INVOICE)]), extractions={"invoice.pdf": ex})
    run_cycle(factory, MockGateway(box), settings, llm)
    with factory() as s:
        assert any(r.name == "TERMS" and r.value == "EXW" for r in s.scalars(select(ShipmentMemory)))


def test_price_list_has_its_own_label_and_summary_fields():
    import json
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "config"
    rules = json.loads((root / "verification_rules.json").read_text(encoding="utf-8"))
    assert rules["doc_labels"]["PRICE_LIST"] == "price list" and rules["issuers"]["PRICE_LIST"] == "the supplier"
    assert "PRICE_LIST" in json.loads((root / "summary_fields.json").read_text(encoding="utf-8"))
    assert DocType.PRICE_LIST.value == "PRICE_LIST"
