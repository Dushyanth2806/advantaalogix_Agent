from advantaalogix_agent.documents.types import DocumentText, Page
from advantaalogix_agent.models.enums import Rating
from advantaalogix_agent.services.checks_other import check_freight_terms, check_missing
from advantaalogix_agent.services.draft_check import draft_documents, draft_section
from advantaalogix_agent.services.rules import load_rules

from .verify_factory import ctx, make_doc


def text_of(name, body="BILL OF LADING"):
    return DocumentText(name, pages=[Page(name, 1, body, "text_layer")])


def bill(extra=None, name="bl.pdf"):
    fields = [("SHIPPER", "ACME EXPORTS LTD"), ("CONSIGNEE", "DEMO IMPORTERS PVT LTD"), ("PACKAGES", "10"),
              ("GROSS_WEIGHT", "150.0 kg"), ("PORT_OF_LOADING", "SHANGHAI"), ("PORT_OF_DISCHARGE", "CHENNAI"),
              ("FREIGHT_TERMS", "FREIGHT COLLECT")] + (extra or [])
    return make_doc("BILL_OF_LADING_HOUSE", fields, key="BL1")


def invoice():
    return make_doc("COMMERCIAL_INVOICE", [("SELLER", "ACME EXPORTS LTD"), ("BUYER", "DEMO IMPORTERS PVT LTD"),
                                          ("INCOTERMS", "FOB SHANGHAI"), ("PORT_OF_LOADING", "SHANGHAI"),
                                          ("PORT_OF_DISCHARGE", "CHENNAI PORT")], key="INV1")


def packing():
    return make_doc("PACKING_LIST", [("PACKAGES", "10"), ("GROSS_WEIGHT", "150.0 kg")], key="PL1")


def test_draft_recognised_from_file_name_document_or_email():
    d = [bill()]
    d[0].filename = "draft_bl.pdf"
    assert "file name" in draft_documents(d, [text_of("draft_bl.pdf")])["draft_bl.pdf"]
    d[0].filename = "bl.pdf"
    assert "document itself" in draft_documents(d, [text_of("bl.pdf", "DRAFT BILL OF LADING")])["bl.pdf"]
    assert "email" in draft_documents(d, [text_of("bl.pdf")], "Please check the draft BL", "")["bl.pdf"]
    assert draft_documents(d, [text_of("bl.pdf")], "Final bill", "") == {}


def test_only_bills_and_waybills_can_be_drafts():
    inv = invoice()
    inv.filename = "draft_invoice.pdf"
    assert draft_documents([inv], [text_of("draft_invoice.pdf")]) == {}


def test_section_shows_values_side_by_side_and_matches():
    b, i, p = bill(), invoice(), packing()
    b.filename = "draft_bl.pdf"
    out = draft_section([b, i, p], [text_of("draft_bl.pdf"), text_of("i.pdf"), text_of("p.pdf")])[0]
    assert "DRAFT BILL OF LADING / AIR WAYBILL CHECKPOINT" in out
    assert "Number of packages: draft says '10'; packing list says '10' (matches)" in out
    assert "Gross weight: draft says '150.0 kg'" in out
    assert "Port or airport of discharge: draft says 'CHENNAI'; commercial invoice says 'CHENNAI PORT' (written differently - please confirm" in out     # CHENNAI vs CHENNAI PORT
    assert "should say freight collect (matches)" in out
    assert "booking" in out                                        # says what it did not check


def test_a_different_weight_is_flagged_as_differs():
    b, i, p = bill(), invoice(), make_doc("PACKING_LIST", [("PACKAGES", "10"), ("GROSS_WEIGHT", "190.0 kg")], key="PL1")
    b.filename = "draft_bl.pdf"
    out = draft_section([b, i, p], [text_of("draft_bl.pdf"), text_of("i.pdf"), text_of("p.pdf")])[0]
    assert "Gross weight: draft says '150.0 kg'; packing list says '190.0 kg' (DIFFERS" in out


def test_missing_on_draft_and_no_invoice_are_said_plainly():
    b = make_doc("BILL_OF_LADING_HOUSE", [("SHIPPER", "ACME EXPORTS LTD")], key="BL1")
    b.filename = "draft_bl.pdf"
    out = draft_section([b], [text_of("draft_bl.pdf")])[0]
    assert "no commercial invoice or packing list came" in out
    out = draft_section([b, invoice()], [text_of("draft_bl.pdf"), text_of("i.pdf")])[0]
    assert "Number of packages: NOT FOUND on the draft" in out


def test_no_section_when_nothing_is_a_draft():
    assert draft_section([bill(), invoice()], [text_of("bl.pdf"), text_of("i.pdf")]) == []


def test_master_says_prepaid_and_house_says_collect_for_air_and_sea():
    for master_t, house_t in (("MAWB", "HAWB"), ("BILL_OF_LADING_MASTER", "BILL_OF_LADING_HOUSE")):
        good = [make_doc(master_t, [("FREIGHT_TERMS", "FREIGHT PREPAID")], key="M"), make_doc(house_t, [("FREIGHT_TERMS", "FREIGHT COLLECT")], key="H")]
        assert check_freight_terms(ctx(*good)) == []
        bad = [make_doc(master_t, [("FREIGHT_TERMS", "FREIGHT COLLECT")], key="M"), make_doc(house_t, [("FREIGHT_TERMS", "Freight Pre-paid")], key="H")]
        found = check_freight_terms(ctx(*bad))
        assert len(found) == 2 and all(f.rating is Rating.MISMATCH for f in found)
        assert {f.fix_to for f in found} == {"PREPAID", "COLLECT"}


def test_freight_terms_that_say_neither_or_both_are_not_judged():
    odd = make_doc("BILL_OF_LADING_HOUSE", [("FREIGHT_TERMS", "AS ARRANGED")], key="H")
    both = make_doc("BILL_OF_LADING_MASTER", [("FREIGHT_TERMS", "PREPAID / COLLECT")], key="M")
    assert check_freight_terms(ctx(odd, both)) == []


def test_draft_section_shows_the_freight_rule_for_the_kind_of_document():
    b = bill()                                     # a house bill that says freight collect
    b.filename = "draft_bl.pdf"
    out = draft_section([b, invoice()], [text_of("draft_bl.pdf"), text_of("i.pdf")])[0]
    assert "should say freight collect (matches)" in out
    m = make_doc("BILL_OF_LADING_MASTER", [("FREIGHT_TERMS", "FREIGHT COLLECT")], key="M", filename="draft_mbl.pdf")
    out = draft_section([m, invoice()], [text_of("draft_mbl.pdf"), text_of("i.pdf")])[0]
    assert "DIFFERS - it should say freight prepaid" in out


def test_draft_settings_come_from_config():
    rules = load_rules()
    assert rules.draft_words == ["draft"]
    assert [c["concept"] for c in rules.draft_checkpoint][:2] == ["exporter_name", "importer_name"]
    assert rules.freight_by_document == {"_note": rules.freight_by_document["_note"], "MAWB": "PREPAID",
                                         "BILL_OF_LADING_MASTER": "PREPAID", "HAWB": "COLLECT", "BILL_OF_LADING_HOUSE": "COLLECT"}


def test_a_value_missing_from_a_scan_is_could_not_read_not_missing():
    scan = make_doc("MAWB", [("MAWB_NO", "618-69278996")], key="618-69278996")
    scan.scan_confidence = 68.9
    found = [f for f in check_missing(ctx(scan)) if "shipper" in f.title.lower() or "gross weight" in f.title.lower()]
    assert len(found) == 2
    assert all(f.rating is Rating.UNABLE_TO_DETERMINE and "could not be read from the scan" in f.title for f in found)
    assert "68.9".split(".")[0] in found[0].why or "69%" in found[0].why
    text_copy = make_doc("MAWB", [("MAWB_NO", "618-69278996")], key="618-69278996")
    assert all(f.rating is Rating.MISSING for f in check_missing(ctx(text_copy)) if "shipper" in f.title.lower())


def test_draft_checkpoint_says_could_not_read_for_a_scan():
    scan = make_doc("BILL_OF_LADING_HOUSE", [("SHIPPER", "A LTD")], key="BL1", filename="draft_bl.pdf")
    scan.scan_confidence = 60.0
    out = draft_section([scan, invoice()], [text_of("draft_bl.pdf"), text_of("i.pdf")])[0]
    assert "Number of packages: COULD NOT BE READ from this scan or photo" in out


def test_master_and_house_waybill_carrier_names_differ_normally():
    from advantaalogix_agent.services.checks_pairs import compare_concepts
    m = make_doc("MAWB", [("CARRIER", "SINGAPORE AIRLINES LIMITED")], key="M")
    h = make_doc("HAWB", [("CARRIER", "SHANGHAI HANYANG INTERNATIONAL EXPRESS CO.,LTD")], key="H")
    found = [f for f in compare_concepts(ctx(m, h)) if "arrier" in f.title]
    assert found and all(f.rating is Rating.USUALLY_NORMAL_PLEASE_CONFIRM for f in found)
