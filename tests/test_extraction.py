import pytest
from sqlalchemy import select

from advantaalogix_agent.agents.extractor import EXTRACT_PROMPT_VERSION, EXTRACT_SYSTEM, extract_document
from advantaalogix_agent.core.exceptions import ClaudeRefused
from advantaalogix_agent.documents.types import DocumentText, Page
from advantaalogix_agent.models.tables import ExtractionCache
from advantaalogix_agent.schemas.classification import DocType
from advantaalogix_agent.schemas.extraction import (ContainerLine, DimensionGroup, ExtractedDocument, FieldName,
                                                    FieldValue, LineItem)
from advantaalogix_agent.services.docdata import DocData
from advantaalogix_agent.services.extraction_guard import guard_extraction
from advantaalogix_agent.services.guard import find_snippet

INVOICE_TEXT = """COMMERCIAL INVOICE
Invoice No: DEMO-2026-77   Date: 04-Nov-2026
Seller: ACME COMPONENTS LTD, Shenzhen
Buyer: DEMO IMPORTERS PVT LTD, Hyderabad
1  Part A  Widget panel  qty 100  USD 8.27  USD 827.00
2  Part A  Widget panel  qty 100  USD 8.27  USD 827.00
Dimensions 64*38*32*13 cm
Total USD 1,654.00"""


def doc(text=INVOICE_TEXT, page2=None, source="text_layer", **page_kw):
    pages = [Page("inv.pdf", 1, text, source, **page_kw)]
    if page2 is not None:
        pages.append(Page("inv.pdf", 2, page2, "text_layer"))
    return DocumentText("inv.pdf", "a" * 64, pages)


def fv(name, value, page=1, conf=0.9):
    return FieldValue(name=name, value=value, page=page, confidence=conf)


def item(**kw):
    base = dict(line_no="", part_number="", description="", hsn="", quantity="", unit="",
                unit_price="", amount="", count="", unit_weight="", line_weight="", page=1)
    return LineItem(**{**base, **kw})


def extracted(fields=(), items=(), dims=(), containers=(), number="DEMO-2026-77", notes=(), spelling=(), includes=()):
    return ExtractedDocument(doc_type=DocType.COMMERCIAL_INVOICE, document_number=number, fields=list(fields),
                             line_items=list(items), dimensions=list(dims), containers=list(containers),
                             spelling=list(spelling), includes=list(includes), notes=list(notes))


def test_values_in_the_document_are_kept_with_a_snippet_copied_from_the_source():
    d = guard_extraction(extracted([fv(FieldName.INVOICE_NO, "DEMO-2026-77"), fv(FieldName.INVOICE_TOTAL, "USD 1,654.00")]), doc())
    assert [(f.name, f.value, f.page) for f in d.fields] == [("INVOICE_NO", "DEMO-2026-77", 1),
                                                             ("INVOICE_TOTAL", "USD 1,654.00", 1)]
    assert d.fields[0].snippet == "Invoice No: DEMO-2026-77 Date: 04-Nov-2026"        # a real line of the document
    assert d.doc_type == "COMMERCIAL_INVOICE" and d.doc_key == "DEMO202677" and d.page_count == 1


def test_a_value_that_is_not_in_the_document_is_dropped_and_reported():
    d = guard_extraction(extracted([fv(FieldName.INVOICE_TOTAL, "USD 9,999.00"), fv(FieldName.SELLER, "ACME COMPONENTS LTD")]), doc())
    assert [f.name for f in d.fields] == ["SELLER"]
    assert d.dropped == ["the invoice total 'USD 9,999.00' was not found in the document, so it was not used (unable to verify)"]


def test_a_value_that_is_a_fragment_of_a_longer_number_is_dropped():
    d = guard_extraction(extracted([fv(FieldName.INVOICE_TOTAL, "654.00")]), doc())      # inside 1,654.00 but not a whole number
    assert d.fields == []


def test_wrong_page_is_corrected_and_duplicates_collapse():
    d = guard_extraction(extracted([fv(FieldName.SELLER, "ACME COMPONENTS LTD", page=2),
                                    fv(FieldName.SELLER, "acme components ltd", page=1)]), doc(page2="other text"))
    assert len(d.fields) == 1 and d.fields[0].page == 1


def test_unreadable_ocr_numbers_are_flagged_uncertain_not_trusted():
    d = guard_extraction(extracted([fv(FieldName.INVOICE_TOTAL, "1,654.00")]),
                         doc(source="ocr", uncertain_numbers=("1654.00",)))
    assert d.fields[0].uncertain and any("could not be confirmed (unable to verify)" in n for n in d.dropped)


def test_line_items_keep_identical_rows_and_unverified_cells_are_blanked():
    rows = [item(line_no="1", part_number="Part A", quantity="100", unit_price="USD 8.27", amount="USD 827.00"),
            item(line_no="2", part_number="Part A", quantity="100", unit_price="USD 8.27", amount="USD 827.00"),
            item(line_no="3", part_number="Part B", quantity="5", amount="USD 1.00")]          # row 3 is invented
    d = guard_extraction(extracted(items=rows), doc())
    assert len(d.line_items) == 2                                                               # the invented row is gone
    assert d.line_items[0]["amount"] == "USD 827.00" and d.line_items[0]["snippet"].startswith("1 Part A")
    assert d.line_items[0] == {**d.line_items[0], **{k: d.line_items[1][k] for k in ("part_number", "quantity", "amount")}}


def test_a_cell_that_is_not_in_the_document_is_dropped_with_a_note():
    d = guard_extraction(extracted(items=[item(part_number="Part A", quantity="100", amount="USD 999.00")]), doc())
    assert d.line_items[0]["amount"] is None and d.line_items[0]["_unverified"] == ["USD 999.00"]
    assert any("Line item on page 1" in n and "USD 999.00" in n for n in d.dropped)


def test_dimensions_and_containers_are_guarded_too():
    dims = [DimensionGroup(length="64", width="38", height="32", unit="cm", pieces="13", page=1),
            DimensionGroup(length="99", width="99", height="99", unit="cm", pieces="1", page=1)]
    d = guard_extraction(extracted(dims=dims), doc())
    kept = [g for g in d.dimensions if g["length"]]
    assert kept[0]["pieces"] == "13" and kept[0]["_unverified"] == []
    assert any(g["_unverified"] for g in d.dimensions) or len(d.dimensions) == 1
    d2 = guard_extraction(extracted(containers=[ContainerLine(number="XXXU1234567", container_type="", seal="",
                                                              packages="", gross_weight="", volume="", page=1)]), doc())
    assert d2.containers == []


def test_unreadable_pages_and_notes_are_carried():
    bad = DocumentText("inv.pdf", "b" * 64, [Page("inv.pdf", 1, INVOICE_TEXT, "text_layer"),
                                              Page("inv.pdf", 2, "", "ocr", readable=False, problem="too unclear to read")])
    d = guard_extraction(extracted(notes=["  stamp is hard to read  "]), bad)
    assert d.unreadable == ["page 2: too unclear to read"] and d.notes == ["stamp is hard to read"]


def test_find_snippet_returns_the_real_line_or_nothing():
    assert find_snippet("USD 8.27", INVOICE_TEXT).startswith("1 Part A")        # spaces collapsed, text unchanged
    assert find_snippet("not present", INVOICE_TEXT) == ""


def test_docdata_round_trips_through_json():
    d = guard_extraction(extracted([fv(FieldName.INVOICE_NO, "DEMO-2026-77")], items=[item(amount="USD 827.00")]), doc())
    back = DocData.from_json(d.to_json())
    assert back == d


# ---------------- the Claude step ----------------
class FakeLLM:
    def __init__(self, result=None, error=None):
        self.result, self.error, self.calls = result, error, []

    def parse(self, **kw):
        self.calls.append(kw)
        if self.error:
            raise self.error
        return self.result


def test_extractor_sends_untrusted_text_and_guards_the_answer(session, make_settings):
    llm = FakeLLM(extracted([fv(FieldName.INVOICE_NO, "DEMO-2026-77"), fv(FieldName.SELLER, "INVENTED LTD")]))
    d = extract_document(llm, session, make_settings(), doc(), hint_type="COMMERCIAL_INVOICE")
    sent = llm.calls[0]
    assert sent["prompt_version"] == EXTRACT_PROMPT_VERSION and sent["purpose"] == "extract_document"
    assert "<<<UNTRUSTED DOCUMENT DATA" in sent["user"] and "=== PAGE 1 ===" in sent["user"]
    assert "COMMERCIAL_INVOICE" in sent["user"] and "never calculate" not in sent["user"]
    assert "You only COPY" in sent["system"] and "INVOICE_NO" in sent["system"] and "UNTRUSTED DATA" in sent["system"]
    assert [f.name for f in d.fields] == ["INVOICE_NO"] and len(d.dropped) == 1


def test_a_file_is_read_by_claude_only_once(session, make_settings):
    llm = FakeLLM(extracted([fv(FieldName.INVOICE_NO, "DEMO-2026-77")]))
    s = make_settings()
    first = extract_document(llm, session, s, doc())
    again = extract_document(llm, session, s, DocumentText("renamed_copy.pdf", "a" * 64, doc().pages))
    assert len(llm.calls) == 1 and again.filename == "renamed_copy.pdf" and again.fields == first.fields
    assert len(session.scalars(select(ExtractionCache)).all()) == 1


def test_long_documents_are_cut_and_the_cut_is_reported(session, make_settings):
    llm = FakeLLM(extracted())
    d = extract_document(llm, session, make_settings(extraction_max_chars=50), doc())
    assert "only the first 50 characters were read" in d.notes
    assert "Total USD" not in llm.calls[0]["user"]


def test_unreadable_documents_are_not_sent_to_claude(session, make_settings):
    llm = FakeLLM(extracted())
    unreadable = DocumentText("scan.pdf", "c" * 64, [Page("scan.pdf", 1, "", "ocr", readable=False, problem="too unclear")])
    d = extract_document(llm, session, make_settings(), unreadable)
    assert llm.calls == [] and d.unreadable == ["page 1: too unclear"] and d.fields == []


def test_a_refusal_gives_an_unreadable_document_not_a_crash(session, make_settings):
    d = extract_document(FakeLLM(error=ClaudeRefused("no")), session, make_settings(), doc())
    assert d.fields == [] and "could not be read reliably" in d.unreadable[0]
    assert session.scalars(select(ExtractionCache)).all() == []                   # failures are never cached


def test_a_number_and_its_unit_that_sit_apart_on_the_page_are_accepted_but_invented_parts_are_not():
    page = "N/M 3 CTRS SAID TO CONTAIN 36,910.000\n(59 PACKAGE(S)) KGS 165.9800\n- CBM"
    d = guard_extraction(extracted([fv(FieldName.GROSS_WEIGHT, "36,910.000 KGS"), fv(FieldName.PACKAGES, "59 PACKAGE(S)"),
                                    fv(FieldName.VOLUME, "165.9800 CBM"), fv(FieldName.NET_WEIGHT, "36,911.000 KGS"),
                                    fv(FieldName.CHARGEABLE_WEIGHT, "36,910.000 TONNES")]), doc(text=page))
    assert [f.name for f in d.fields] == ["GROSS_WEIGHT", "PACKAGES", "VOLUME"]
    assert len(d.dropped) == 2 and any("net weight '36,911.000 KGS'" in n for n in d.dropped)


def test_unknown_field_names_are_dropped_and_reported():
    from advantaalogix_agent.schemas.extraction import FieldValue as FV
    bad = ExtractedDocument(doc_type=DocType.COMMERCIAL_INVOICE, document_number="", fields=[
        FV(name="FAVOURITE_COLOUR", value="DEMO-2026-77", page=1, confidence=0.9),
        FV(name="INVOICE_NO", value="DEMO-2026-77", page=1, confidence=0.9)],
        line_items=[], dimensions=[], containers=[], spelling=[], includes=[], notes=[])
    d = guard_extraction(bad, doc())
    assert [f.name for f in d.fields] == ["INVOICE_NO"] and "field name I do not use (FAVOURITE_COLOUR)" in d.dropped[0]


def test_container_type_written_only_on_the_container_lines_is_still_compared():
    rows = [ContainerLine(number="TSTU1111111", container_type="40SD96", seal="", packages="", gross_weight="",
                          volume="", page=1)]
    text = "Container TSTU1111111 type 40SD96"
    d = guard_extraction(extracted(containers=rows), doc(text=text))
    assert [(f.name, f.value) for f in d.fields] == [("CONTAINER_TYPE", "40SD96")]


def test_the_extraction_prompt_says_the_place_of_issue_is_not_the_port_of_loading():
    assert "place of issue" in EXTRACT_SYSTEM and "NOT the port of loading" in EXTRACT_SYSTEM and "1X40HC" in EXTRACT_SYSTEM


def test_the_extraction_prompt_asks_for_the_importers_tax_numbers_only():
    assert "only the IMPORTER's own numbers" in EXTRACT_SYSTEM and "agents, forwarders" in EXTRACT_SYSTEM
    assert EXTRACT_PROMPT_VERSION == "extract-v19"
    assert "never PO_DATE" in EXTRACT_SYSTEM
    assert "NOT the number of containers" in EXTRACT_SYSTEM


def test_a_unit_far_from_its_number_in_a_table_is_accepted_only_when_the_number_is_a_real_anchor():
    table = "WHSU5750895 40SD96 WHA4611400 FABRIC MACHINE 165.9800 WHSU7387496 40SD96 WHA4613610 PRODUCT ID FREIGHT CBM"
    ok = guard_extraction(extracted([fv(FieldName.VOLUME, "165.9800 CBM")]), doc(text=table))
    assert [f.value for f in ok.fields] == ["165.9800 CBM"]
    bad = guard_extraction(extracted([fv(FieldName.VOLUME, "1 CBM"), fv(FieldName.PACKAGES, "12 CBM")]), doc(text=table + " 1 12"))
    assert bad.fields == []                                      # a bare small number far from its unit is not enough
    invented = guard_extraction(extracted([fv(FieldName.VOLUME, "999.9999 CBM")]), doc(text=table))
    assert invented.fields == []


def test_a_currency_symbol_alone_is_matched_as_written():
    page = "Price \u20ac 4.13   Amount \u20ac 10,077.20"
    d = guard_extraction(extracted([fv(FieldName.CURRENCY, "\u20ac"), fv(FieldName.INVOICE_TOTAL, "\u20ac 10,077.20"),
                                    fv(FieldName.PAYMENT_TERMS, "$")]), doc(text=page))
    assert [f.name for f in d.fields] == ["CURRENCY", "INVOICE_TOTAL"] and len(d.dropped) == 1


class _CountingLLM:
    def __init__(self):
        self.calls = 0

    def parse(self, **kw):
        self.calls += 1
        raise AssertionError("Claude must not be called for this document")


def _doc(text, name="file.pdf"):
    from advantaalogix_agent.documents.types import DocumentText, Page
    d = DocumentText(name, pages=[Page(name, 1, text, "text_layer")])
    d.sha256 = "a" * 64
    return d


def test_a_technical_write_up_or_catalogue_is_not_sent_to_claude_but_a_shipping_document_always_is(make_settings):
    from advantaalogix_agent.agents.extractor import extract_document, not_worth_reading
    s = make_settings()
    llm = _CountingLLM()
    out = extract_document(llm, None, s, _doc("TECHNICAL WRITE-UP\nThe product is a pump with a 5 kW motor.", "tw.pdf"), "TECHNICAL_WRITEUP")
    assert llm.calls == 0 and out.doc_type == "TECHNICAL_WRITEUP" and out.filename == "tw.pdf" and "no values to verify" in out.notes[0]
    assert not_worth_reading(_doc("Product catalogue\nModel A, Model B"), "CATALOGUE", s)
    # a wrongly guessed invoice (its page starts with a shipping title) is still read; so is any other type, and with the setting empty
    assert not_worth_reading(_doc("C O M M E R C I A L  I N V O I C E\nInvoice no. 5"), "TECHNICAL_WRITEUP", s) == ""
    assert not_worth_reading(_doc("The product is a pump."), "COMMERCIAL_INVOICE", s) == ""
    assert not_worth_reading(_doc("The product is a pump."), None, s) == ""
    assert not_worth_reading(_doc("The product is a pump."), "TECHNICAL_WRITEUP", make_settings(skip_extraction_types="")) == ""
