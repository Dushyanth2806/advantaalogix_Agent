from advantaalogix_agent.models.enums import Rating, Severity
from advantaalogix_agent.services import checks_other as co
from advantaalogix_agent.services.verification import run_checks
from advantaalogix_agent.core.settings import Settings

from .golden_sets import GSTIN, PAN, container
from .verify_factory import ctx, item, make_doc


# ---------------- identifiers ----------------
def test_invalid_identifiers_are_reported_with_the_reason_and_never_repaired():
    bad_gstin = GSTIN + "X"                                                     # 16 characters
    hawb = make_doc("HAWB", [("GSTIN", bad_gstin), ("IEC", "12345"), ("PAN", "ABCZE1234F"), ("MAWB_NO", "123-45678906")])
    inv = make_doc("COMMERCIAL_INVOICE", items=[item(hsn="8536 4900 10", quantity="1", amount="1")],
                   containers=[dict(number="TSTU1234567")])
    found = {f.differences[0] for f in co.check_identifiers(ctx(hawb, inv))}
    assert f"{bad_gstin}: a GSTIN has exactly 15 characters; this one has 16" in found
    assert "12345: an Importer Exporter Code has exactly 10 characters; this one has 5" in found
    assert any("holder type" in d for d in found)
    assert any("should be 5" in d for d in found)                                  # air waybill check digit
    assert "8536 4900 10: this code has 10 digits; Indian tariff codes have at most 8" in found
    assert any(d.startswith("TSTU1234567: the check digit is") for d in found)
    assert all(f.severity is Severity.IMPORTANT and f.rating is Rating.MISMATCH for f in co.check_identifiers(ctx(hawb, inv)))


def test_valid_identifiers_report_nothing_and_a_pan_that_disagrees_with_the_gstin_is_caught():
    ok = make_doc("HAWB", [("GSTIN", GSTIN), ("PAN", PAN), ("IEC", PAN), ("MAWB_NO", "123-45678905"), ("HSN_CODE", "85389000")],
                  containers=[dict(number=container())])
    assert co.check_identifiers(ctx(ok)) == []
    other_pan = make_doc("HAWB", [("GSTIN", GSTIN), ("PAN", "BBBPB5678B")])
    (f,) = co.check_identifiers(ctx(other_pan))
    assert "does not match the PAN inside its GSTIN" in f.title and "contains AAAPA1234A" in f.differences[0]


# ---------------- missing and unreadable ----------------
def test_missing_expected_fields_per_document_type():
    f = {x.title for x in co.check_missing(ctx(make_doc("PURCHASE_ORDER", [("PO_NO", "PO-1")])))}
    assert f == {"The purchase order has no purchase order date", "The purchase order has no purchase order total"}


def test_an_unreadable_document_is_not_reported_as_missing_everything():
    d = make_doc("COMMERCIAL_INVOICE", [], unreadable=["page 1: too unclear"])
    assert co.check_missing(ctx(d)) == []


def test_a_partly_unreadable_document_says_unable_to_determine_not_missing():
    d = make_doc("PURCHASE_ORDER", [("PO_NO", "PO-1")], unreadable=["page 2: too unclear"])
    assert {f.rating for f in co.check_missing(ctx(d))} == {Rating.UNABLE_TO_DETERMINE}


def test_a_value_read_only_from_a_scan_with_doubt_is_unable_to_determine():
    d = make_doc("PURCHASE_ORDER", [("PO_NO", "PO-1"), ("PO_DATE", "23.04.2026"), ("PO_TOTAL", "769,637")],
                 uncertain=("PO_TOTAL",))
    (f,) = co.check_missing(ctx(d))
    assert f.rating is Rating.UNABLE_TO_DETERMINE and "could not be confirmed" in f.title


# ---------------- sequence ----------------
def test_purchase_order_dated_after_the_invoice_and_ambiguous_dates():
    po = make_doc("PURCHASE_ORDER", [("PO_DATE", "20-Jul-2026")])
    inv = make_doc("COMMERCIAL_INVOICE", [("INVOICE_DATE", "14/7/2026")])
    (f,) = co.check_sequence(ctx(po, inv))
    assert "dated after the invoice" in f.title and f.severity is Severity.MINOR
    assert f.working == ["purchase order date 20-Jul-2026 (on the purchase order) is 6 day(s) after invoice date 14-Jul-2026 (on the commercial invoice)"]
    assert co.check_sequence(ctx(make_doc("PURCHASE_ORDER", [("PO_DATE", "01-Jul-2026")]), inv)) == []


def test_unparseable_dates_are_skipped_not_flagged():
    assert co.check_sequence(ctx(make_doc("PURCHASE_ORDER", [("PO_DATE", "soon")]),
                                 make_doc("COMMERCIAL_INVOICE", [("INVOICE_DATE", "14/7/2026")]))) == []


# ---------------- payment ----------------
def invoice(total="EUR 20,154.40"):
    return make_doc("COMMERCIAL_INVOICE", [("INVOICE_TOTAL", total)], key="INV1")


def test_payment_that_matches_the_invoice_is_fine_including_several_invoices():
    pay = make_doc("PAYMENT_ADVICE", [("PAYMENT_AMOUNT", "EUR 20154,40")])
    assert co.check_payment(ctx(invoice(), pay)) == []
    two = make_doc("PAYMENT_ADVICE", [("PAYMENT_AMOUNT", "EUR 30,000.00")])
    assert co.check_payment(ctx(invoice("EUR 10,000.00"), make_doc("COMMERCIAL_INVOICE", [("INVOICE_TOTAL", "EUR 20,000.00")], key="INV2"), two)) == []


def test_payment_that_differs_without_a_matching_order_blocks_with_a_plain_action():
    pay = make_doc("PAYMENT_ADVICE", [("PAYMENT_AMOUNT", "EUR 25,000.00")])
    (f,) = co.check_payment(ctx(invoice(), pay))
    assert f.severity is Severity.BLOCKING and "check this payment against the invoice" in f.action
    assert not any("purchase order" in w for w in f.working)


def test_payment_in_another_currency_is_unable_to_determine():
    pay = make_doc("PAYMENT_ADVICE", [("PAYMENT_AMOUNT", "USD 20,154.40")])
    (f,) = co.check_payment(ctx(invoice(), pay))
    assert f.rating is Rating.UNABLE_TO_DETERMINE


def test_remittance_that_names_the_invoice_is_not_criticised():
    pay = make_doc("PAYMENT_ADVICE", [("PAYMENT_AMOUNT", "EUR 25,000.00"), ("REMITTANCE_INFO", "PAYMENT FOR INV-1 DATED JULY")])
    (f,) = co.check_payment(ctx(invoice(), pay))
    assert not any("does not name an invoice" in w for w in f.working)


# ---------------- FOB checklist ----------------
def test_fob_air_import_freight_terms_checklist():
    inv = make_doc("COMMERCIAL_INVOICE", [("INCOTERMS", "FOB Shanghai")])
    mawb = make_doc("MAWB", [("FREIGHT_TERMS", "FREIGHT COLLECT")])
    hawb = make_doc("HAWB", [("FREIGHT_TERMS", "FREIGHT COLLECT")])
    (f,) = co.check_fob(ctx(inv, mawb, hawb))
    assert f.title == "For an air import on FOB terms the master air waybill should say freight prepaid"
    assert co.check_fob(ctx(make_doc("COMMERCIAL_INVOICE", [("INCOTERMS", "EXW Shenzhen")]), mawb, hawb)) == []
    assert co.check_fob(ctx(mawb, hawb)) == []                                   # no incoterms stated: nothing assumed


# ---------------- documents still needed ----------------
def test_a_document_quoted_but_not_supplied_is_listed_with_where_it_is_quoted():
    policy = make_doc("INSURANCE_POLICY", [("INVOICE_NO", "INV-2026/9", 3)])
    needed, mode = co.needed_documents(ctx(policy))
    assert [n.label for n in needed] == ["commercial invoice INV-2026/9"]
    assert needed[0].reason == "it is quoted on the insurance policy (page 3) but was not sent"
    invoice_doc = make_doc("COMMERCIAL_INVOICE", [("INVOICE_NO", "INV-2026/9")], key="INV20269")
    assert co.needed_documents(ctx(policy, invoice_doc))[0] == []


def test_an_invoice_number_quoted_in_a_shortened_form_still_matches():
    writeup = make_doc("TECHNICAL_WRITEUP", [("INVOICE_NO", "LTD2026V106")])
    inv = make_doc("COMMERCIAL_INVOICE", [("INVOICE_NO", "LTD2026V106-air")], key="LTD2026V106AIR")
    assert co.needed_documents(ctx(writeup, inv))[0] == []


def test_transport_mode_decides_which_supporting_documents_are_needed():
    needed, mode = co.needed_documents(ctx(make_doc("HAWB", [])))
    assert mode == "AIR" and [n.label for n in needed] == ["commercial invoice", "packing list"]
    needed, mode = co.needed_documents(ctx(make_doc("BILL_OF_LADING_HOUSE", []), make_doc("PACKING_LIST", [])))
    assert mode == "SEA" and [n.label for n in needed] == ["commercial invoice"]
    assert co.needed_documents(ctx(make_doc("INSURANCE_POLICY", [])))[1] is None


# ---------------- end to end on the pure engine ----------------
def test_run_checks_sorts_most_serious_first_and_removes_duplicates():
    pay = make_doc("PAYMENT_ADVICE", [("PAYMENT_AMOUNT", "EUR 25,000.00")])
    policy = make_doc("INSURANCE_POLICY", [("INSURED", "ACME LTD"), ("POLICY_NO", "P1"), ("SUM_INSURED", "EUR 1")])
    result = run_checks([invoice(), pay, policy], Settings(_env_file=None))
    severities = [f.severity.value for f in result.findings]
    assert severities == sorted(severities, key=["BLOCKING", "IMPORTANT", "MINOR"].index)
    assert result.findings[0].severity is Severity.BLOCKING
    assert len({f.key for f in result.findings}) == len(result.findings)
