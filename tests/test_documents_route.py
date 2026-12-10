"""End to end: emails with documents in, verification report and re-check report out (scripted Claude)."""
from email import message_from_bytes, policy

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from advantaalogix_agent.gmail.mock_gateway import MockGateway
from advantaalogix_agent.models.enums import CaseStatus, EmailStatus, UseCase
from advantaalogix_agent.models.tables import (ComparisonResult, Document, EmailRecord, ExtractedField,
                                               ExtractionCache, ShipmentCase)
from advantaalogix_agent.schemas.classification import DocType
from advantaalogix_agent.services.workflow import run_cycle

from .doc_factory import text_pdf
from .eml_factory import AGENT, FAKE_PDF, OWNER, make_eml
from .fake_llm import ScriptedLLM, classification, extraction

INVOICE_LINES = ["COMMERCIAL INVOICE", "Invoice No: INV-500   Date: 04-Nov-2026", "Seller: ACME LTD",
                 "Buyer: DEMO IMPORTERS PVT LTD", "Gross weight 137.0 kg", "Total USD 660.00"]
HAWB_LINES = ["HOUSE AIR WAYBILL", "HAWB No: H-9001", "Shipper: ACME LTD", "Consignee: DEMO IMPORTERS PRIVATE LIMITED",
              "Gross weight 150.0 kg", "Reference invoice INV-500"]


@pytest.fixture
def settings(make_settings, tmp_path):
    return make_settings(allowed_senders=OWNER, agent_mailbox=AGENT, data_dir=tmp_path / "data", checkpoints_enabled=False)


@pytest.fixture
def factory(session):
    return sessionmaker(bind=session.get_bind(), expire_on_commit=False)


@pytest.fixture
def box(tmp_path):
    d = tmp_path / "mail"
    d.mkdir()
    return d


def pdf(tmp_path, name, lines):
    return text_pdf(tmp_path / name, [lines + ["Further readable text so this page is not treated as a scan."]]).read_bytes()


def put(box, name, raw):
    (box / f"{name}.eml").write_bytes(raw)


def body_of(sent):
    msg = message_from_bytes(sent[0], policy=policy.default)
    html = msg.get_body(("html",))
    return msg, msg.get_body(("plain",)).get_content(), (html.get_content() if html is not None else "")


def invoice_extraction(weight="137.0 kg", extra=()):
    return extraction(DocType.COMMERCIAL_INVOICE, "INV-500", [
        ("INVOICE_NO", "INV-500"), ("INVOICE_DATE", "04-Nov-2026"), ("SELLER", "ACME LTD"),
        ("BUYER", "DEMO IMPORTERS PVT LTD"), ("GROSS_WEIGHT", weight), ("INVOICE_TOTAL", "USD 660.00"), *extra])


def hawb_extraction():
    return extraction(DocType.HAWB, "H-9001", [
        ("HAWB_NO", "H-9001"), ("SHIPPER", "ACME LTD"), ("CONSIGNEE", "DEMO IMPORTERS PRIVATE LIMITED"),
        ("GROSS_WEIGHT", "150.0 kg"), ("INVOICE_NO", "INV-500")])


def first_round(box, tmp_path):
    put(box, "a1", make_eml(message_id="<e1@x>", subject="Documents for shipment ABC", body="Please verify the attached.",
                            attachments=[("invoice.pdf", pdf(tmp_path, "i.pdf", INVOICE_LINES)),
                                         ("hawb.pdf", pdf(tmp_path, "h.pdf", HAWB_LINES))]))


def test_documents_email_gets_a_verification_report_in_the_same_thread(factory, settings, box, tmp_path):
    first_round(box, tmp_path)
    llm = ScriptedLLM(classification(refs=["INV-500"]), {
        "invoice.pdf": invoice_extraction(extra=[("CONSIGNEE_ADDRESS", "NOWHERE ROAD")]),      # invented: must be dropped
        "hawb.pdf": hawb_extraction()})
    gw = MockGateway(box)
    out = run_cycle(factory, gw, settings, llm)
    assert out[0].reply == "SENT" and "round 1" in out[0].reason and len(gw.sent) == 1
    msg, text, html = body_of(gw.sent[0])
    assert msg["To"] == OWNER and msg["Subject"] == "Re: Documents for shipment ABC" and msg["Cc"] is None
    assert text.startswith("VERDICT: Needs correction: ")
    assert "Gross weight is not the same on all documents" in text and '"137.0 kg"' in text and '"150.0 kg"' in text
    assert "it says 'DEMO IMPORTERS PVT LTD', but the house air waybill says 'DEMO IMPORTERS PRIVATE LIMITED'" in text
    assert "the consignee address 'NOWHERE ROAD' was not found in the document" in text   # the invented value is reported
    assert "so it was not used (unable to verify)" in text
    assert "Case reference: SC-000001. Version 1." in text and text.rstrip().endswith("AdvantaaLogix")
    assert "<table" in html and "Gross weight is not the same" in html

    with factory() as s:
        rec = s.scalars(select(EmailRecord)).one()
        case = s.scalars(select(ShipmentCase)).one()
        assert rec.status is EmailStatus.PROCESSED and rec.use_case is UseCase.DOCUMENTS and rec.case_id == case.id
        assert case.status is CaseStatus.CORRECTION_REQUESTED and case.version_no == 1
        docs = {d.doc_type: d for d in s.scalars(select(Document))}
        assert set(docs) == {"COMMERCIAL_INVOICE", "HAWB"} and docs["HAWB"].doc_key == "H9001"
        assert s.scalars(select(ComparisonResult)).first().payload and len(s.scalars(select(ExtractionCache)).all()) == 2
        fields = s.scalars(select(ExtractedField).where(ExtractedField.field_name == "GROSS_WEIGHT")).all()
        assert sorted(f.value for f in fields) == ["137.0 kg", "150.0 kg"] and all(f.snippet and f.page == 1 for f in fields)
        assert not any(f.value == "NOWHERE ROAD" for f in s.scalars(select(ExtractedField)))
    assert llm.classify_calls == 1 and sorted(llm.extract_calls) == ["hawb.pdf", "invoice.pdf"]


def test_corrected_documents_in_the_same_thread_get_a_recheck_report_and_version_2(factory, settings, box, tmp_path):
    first_round(box, tmp_path)
    llm = ScriptedLLM(classification(refs=["INV-500"]), {
        "invoice.pdf": invoice_extraction(), "hawb.pdf": hawb_extraction(),
        "invoice_v2.pdf": invoice_extraction(weight="150.0 kg")})
    gw = MockGateway(box)
    run_cycle(factory, gw, settings, llm)
    corrected = [l.replace("137.0", "150.0") for l in INVOICE_LINES]
    put(box, "a2", make_eml(message_id="<e2@x>", subject="Re: Documents for shipment ABC", body="Corrected invoice attached.",
                            in_reply_to="<e1@x>", references=["<e1@x>"],
                            attachments=[("invoice_v2.pdf", pdf(tmp_path, "i2.pdf", corrected))]))
    out = run_cycle(factory, gw, settings, llm)
    assert out[0].reply == "SENT" and "round 2" in out[0].reason and len(gw.sent) == 2
    msg, text, html = body_of(gw.sent[1])
    assert msg["Subject"] == "Re: Documents for shipment ABC" and msg["To"] == OWNER
    assert "earlier errors fixed" in text.splitlines()[0] and "still open" in text.splitlines()[0]
    fixed = text[text.index("FIXED SINCE THE LAST CHECK"): text.index("STILL OPEN")]
    assert "Gross weight is not the same on all documents" in fixed
    assert "Case reference: SC-000001. Version 2." in text
    assert "version 2 (file invoice_v2.pdf)" in text and "version 1 (file invoice.pdf), replaced by a newer version" in text
    # only the new file was read by Claude; the other documents came from the saved extractions
    assert llm.extract_calls == ["invoice.pdf", "hawb.pdf", "invoice_v2.pdf"] or sorted(llm.extract_calls) == sorted(
        ["invoice.pdf", "hawb.pdf", "invoice_v2.pdf"])
    with factory() as s:
        assert len(s.scalars(select(ShipmentCase)).all()) == 1
        versions = sorted((d.doc_type, d.version_no) for d in s.scalars(select(Document)))
        assert versions == [("COMMERCIAL_INVOICE", 1), ("COMMERCIAL_INVOICE", 2), ("HAWB", 1)]
        v2 = next(d for d in s.scalars(select(Document)) if d.version_no == 2)
        assert v2.supersedes_id is not None
        assert s.scalars(select(ShipmentCase)).one().version_no == 2
        assert {r.version_no for r in s.scalars(select(ComparisonResult))} == {1, 2}


def test_unreadable_and_unsupported_attachments_are_asked_for_again(factory, settings, box, tmp_path):
    put(box, "a1", make_eml(message_id="<e1@x>", subject="Docs", body="Please verify.",
                            attachments=[("broken.pdf", FAKE_PDF), ("tool.exe", b"MZ"),
                                         ("invoice.pdf", pdf(tmp_path, "i.pdf", INVOICE_LINES))]))
    llm = ScriptedLLM(classification(refs=["INV-500"]), {"invoice.pdf": invoice_extraction()})
    gw = MockGateway(box)
    run_cycle(factory, gw, settings, llm)
    _, text, _ = body_of(gw.sent[0])
    needed = text[text.index("DOCUMENTS STILL NEEDED"): text.index("TICK-OFF") if "TICK-OFF" in text else text.index("WHAT HAPPENS")]
    assert "A clearer copy of broken.pdf" in needed and "tool.exe: file type '.exe' is not supported" in needed


def test_no_attachment_gets_a_plain_request_for_the_documents(factory, settings, box):
    put(box, "a1", make_eml(message_id="<e1@x>", subject="Verify", body="Please verify the documents."))
    llm = ScriptedLLM(classification())
    gw = MockGateway(box)
    out = run_cycle(factory, gw, settings, llm)
    _, text, _ = body_of(gw.sent[0])
    assert "no document was attached" in text and out[0].outcome == "new" and llm.extract_calls == []


def test_references_that_point_at_two_cases_are_left_for_a_person(factory, settings, box, tmp_path):
    from advantaalogix_agent.services.cases import link_references
    with factory() as s:
        link_references(s, ["INV-500"])
        link_references(s, ["H-9001"])
        s.commit()
    first_round(box, tmp_path)
    llm = ScriptedLLM(classification(refs=["INV-500"]), {"invoice.pdf": invoice_extraction(), "hawb.pdf": hawb_extraction()})
    gw = MockGateway(box)
    run_cycle(factory, gw, settings, llm)
    _, text, _ = body_of(gw.sent[0])
    assert "could not tell which shipment" in text and "SC-000001, SC-000002" in text
    with factory() as s:
        assert s.scalars(select(Document)).all() == []                     # nothing registered, nothing merged


def test_a_case_that_passes_every_check_becomes_verified(factory, settings, box, tmp_path):
    ok = [("INVOICE_NO", "INV-500"), ("INVOICE_DATE", "04-Nov-2026"), ("SELLER", "ACME LTD"), ("BUYER", "DEMO IMPORTERS PVT LTD"),
          ("INVOICE_TOTAL", "USD 660.00"), ("CURRENCY", "USD")]
    put(box, "a1", make_eml(message_id="<e1@x>", subject="Docs", body="Please verify.",
                            attachments=[("invoice.pdf", pdf(tmp_path, "i.pdf", INVOICE_LINES + ["USD"]))]))
    llm = ScriptedLLM(classification(refs=["INV-500"]), {"invoice.pdf": extraction(DocType.COMMERCIAL_INVOICE, "INV-500", ok)})
    run_cycle(factory, MockGateway(box), settings, llm)
    with factory() as s:
        assert s.scalars(select(ShipmentCase)).one().status is CaseStatus.VERIFIED


def test_claude_failure_during_extraction_is_reported_and_nothing_half_done_remains(factory, settings, box, tmp_path):
    from advantaalogix_agent.core.exceptions import TransientError

    class Down(ScriptedLLM):
        def parse(self, **kw):
            if kw["schema"].__name__ == "ExtractedDocument":
                raise TransientError("down")
            return super().parse(**kw)

    first_round(box, tmp_path)
    gw = MockGateway(box)
    out = run_cycle(factory, gw, settings, Down(classification(refs=["INV-500"])))
    assert out[0].outcome == "failed"
    _, text, _ = body_of(gw.sent[0])
    assert "not processed" in text
    with factory() as s:
        assert s.scalars(select(ShipmentCase)).all() == [] and s.scalars(select(ExtractionCache)).all() == []
