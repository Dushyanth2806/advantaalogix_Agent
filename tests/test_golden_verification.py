"""Golden tests: the full verification on three synthetic sets built like the owner's reference sets."""
import pytest

from advantaalogix_agent.core.settings import Settings
from advantaalogix_agent.models.enums import Rating, Severity
from advantaalogix_agent.services.verification import run_checks

from .golden_sets import set_a, set_b, set_c

S = Settings(_env_file=None)


def find(result, text, rating=None):
    hits = [f for f in result.findings if text in f.title and (rating is None or f.rating is rating)]
    assert hits, f"no finding with {text!r}; titles: {[f.title for f in result.findings]}"
    return hits[0]


def none_like(result, text):
    return not [f for f in result.findings if text in f.title]


# ======================= Set A =======================
@pytest.fixture(scope="module")
def a():
    return run_checks(set_a(), S)


def test_a_waybill_date_in_the_write_up_differs(a):
    f = find(a, "Air waybill date")
    assert f.rating is Rating.MISMATCH and {o.doc_type for o in f.observations} == {"TECHNICAL_WRITEUP", "MAWB", "HAWB"}
    assert {o.value for o in f.observations} == {"15-11-2026", "19.NOV.2026", "19,Nov 2026"}


def test_a_master_versus_house_differences_are_usually_normal(a):
    for text in ("importer or customer name on the master air waybill differs from the commercial invoice and the house air waybill",
                 "supplier or shipper name on the master air waybill differs from the commercial invoice and the house air waybill",
                 "freight terms (prepaid or collect) differs", "freight currency differs"):
        f = find(a, text)
        assert f.rating is Rating.USUALLY_NORMAL_PLEASE_CONFIRM and f.normal_reason and f.severity is Severity.MINOR


def test_a_chargeable_weight_is_exact_and_the_airline_rule_is_not_guessed(a):
    f = find(a, "chargeable weight cannot be reproduced")
    assert f.rating is Rating.UNABLE_TO_DETERMINE
    assert any("200.586666... (exactly 15,044/75) kg" in w for w in f.working)
    assert "airline's rounding rule is not known" in f.action


def test_a_the_waybill_volume_is_the_exact_dimensions_shown_with_fewer_decimals(a):
    f = find(a, "volume on the master air waybill is our exact volume")
    assert f.is_normal and any("1.20352 m3" in w for w in f.working) and f.working[-1].endswith("shows 1.20CBM")


def test_a_packing_list_disagrees_on_weight_volume_and_address(a):
    assert find(a, "Gross weight is not the same", Rating.MISMATCH)
    assert find(a, "Volume is not the same", Rating.MISMATCH)
    f = find(a, "Importer or customer address")
    assert f.severity is Severity.IMPORTANT and f.rating is Rating.MISMATCH


def test_a_packing_list_row_weights_cannot_be_reconciled(a):
    assert not [f for f in a.findings if "weight per carton times cartons" in f.title]          # no row-wise weight check (owner 2026-12-09)
    assert find(a, "The total weight on the packing list is not the sum of its lines")          # the column-wise sum is still checked


def test_a_spelling_is_minor(a):
    f = find(a, "misspelt")
    assert f.severity is Severity.MINOR and f.differences == ["'Lightning' should read 'Lighting'"]


def test_a_nothing_wrong_is_invented(a):
    assert none_like(a, "not valid") and none_like(a, "no ")
    assert not [f for f in a.findings if f.check in ("PAYMENT", "SEQUENCE", "DUPLICATE")]
    assert a.needed == [] and a.mode == "AIR"                    # invoice and packing list were supplied


# ======================= Set B =======================
@pytest.fixture(scope="module")
def b():
    return run_checks(set_b(), S)


def test_b_payment_is_the_whole_order_not_the_invoice_and_blocks(b):
    f = find(b, "payment does not match the invoice")
    assert f.severity is Severity.BLOCKING and f.rating is Rating.MISMATCH
    assert any("equals the whole purchase order PO77001 (769,637)" in w and "EUR 20,154.40" in w for w in f.working)
    assert any("does not name an invoice: 'ADVANCE PAYMENT AGAINST IMPORTS'" in w for w in f.working)
    assert "advance payment statement" in f.action.replace("-", " ")


def test_b_customer_name_varies_with_exact_characters(b):
    f = find(b, "written differently")
    assert {o.doc_type for o in f.observations} >= {"COMMERCIAL_INVOICE", "INSURANCE_POLICY", "PAYMENT_ADVICE"}
    text = " | ".join(f.differences)
    assert "'MICOSYSTEMS' and 'MICROSYSTEMS' (missing 'R')" in text and "spaced differently" in text


def test_b_sum_insured_and_premium_are_exact(b):
    f = find(b, "sum insured")
    assert f.severity is Severity.MINOR and "difference: EUR 1.16" in f.working
    p = find(b, "premium total could not be reproduced")
    assert p.rating is Rating.UNABLE_TO_DETERMINE and "marine 1,178.65 + war 62.03 = INR 1,240.68" in p.working[0]


def test_b_cover_starts_after_the_goods_left(b):
    f = find(b, "insurance cover starts after")
    assert f.severity is Severity.IMPORTANT and any("7 day(s) after" in w for w in f.working)


def test_b_missing_policy_fields(b):
    missing = {f.title for f in b.findings if f.rating is Rating.MISSING}
    assert "The insurance policy has no vessel or flight details" in missing
    assert "The insurance policy has no bill of lading or air waybill number" in missing


def test_b_shipper_versus_seller_is_usually_normal(b):
    f = find(b, "supplier or shipper name on the house air waybill differs from the purchase order, the commercial invoice and the payment advice")
    assert f.is_normal and "group company" in f.normal_reason
    assert {o.doc_type for o in f.observations} == {"PURCHASE_ORDER", "COMMERCIAL_INVOICE", "HAWB", "PAYMENT_ADVICE"}


def test_b_identical_invoice_lines_are_a_suspected_duplicate(b):
    f = find(b, "identical")
    assert f.rating is Rating.DUPLICATE_SUSPECTED and len(f.observations) == 2


def test_b_street_number_differs_by_two(b):
    f = find(b, "Supplier address")
    assert f.severity is Severity.MINOR and any("'36' and '38'" in d for d in f.differences)


def test_b_master_number_labelled_as_a_house_number(b):
    f = find(b, "labelled as the house bill of lading number")
    assert f.rating is Rating.MISMATCH and {o.doc_type for o in f.observations} == {"FREIGHT_CERTIFICATE", "HAWB"}


def test_b_quotation_date_is_more_than_a_year_before_the_order(b):
    f = find(b, "quotation quoted on the purchase order")
    assert f.severity is Severity.MINOR and "378 days" in f.working[0]


def test_b_invoice_hsn_with_ten_digits_is_reported_not_repaired(b):
    assert none_like(b, "HSN code that is not valid")           # "8536 49 00" is valid (8 digits)


def test_b_stamp_duty_stated_two_ways_and_the_amount_in_words_misspelt(b):
    assert find(b, "stamp duty in two different ways").severity is Severity.MINOR
    assert none_like(b, "amount in words on the purchase order does not equal")      # the words DO equal 769,637
    assert none_like(b, "total is not the sum of its lines") and none_like(b, "line amount is not quantity")


def test_b_pallet_volume_is_the_exact_dimensions_shown_with_fewer_decimals(b):
    f = find(b, "volume on the house air waybill is our exact volume")
    assert f.is_normal and any("0.465948 m3" in w for w in f.working) and f.working[-1].endswith("shows 0.47 m3")


def test_b_every_finding_names_a_document_a_reason_and_an_action(b):
    for f in b.findings:
        assert f.title and f.why and (f.action or f.is_normal or f.rating is Rating.MISSING)


# ======================= Set C =======================
@pytest.fixture(scope="module")
def c():
    return run_checks(set_c(), S)


def test_c_carrier_named_differently_is_unable_to_determine(c):
    f = find(c, "carrier differs")
    assert f.rating is Rating.UNABLE_TO_DETERMINE and "must be confirmed" in f.normal_reason


def test_c_usually_normal_items(c):
    for text in ("supplier or shipper name differs", "container type differs", "number of original bills differs",
                 "importer or customer name differs"):
        assert find(c, text).is_normal


def test_c_partial_shipment_wording_only_on_the_house_bill(c):
    f = find(c, "partial shipment")
    assert f.rating is Rating.MISMATCH and f.severity is Severity.MINOR


def test_c_consignee_tax_numbers_are_missing_on_the_house_bill(c):
    missing = {f.title for f in c.findings if f.rating is Rating.MISSING}
    assert missing == {"The house bill of lading has no GSTIN", "The house bill of lading has no Importer Exporter Code"}
    assert all(f.severity is Severity.IMPORTANT for f in c.findings if f.rating is Rating.MISSING)


def test_c_totals_containers_and_identifiers_all_check_out(c):
    assert none_like(c, "sum of the containers") and none_like(c, "not valid")
    assert find(c, "misspelt").differences == ["'TELENGANA' should read 'TELANGANA'"]


def test_c_documents_still_needed_for_a_sea_import(c):
    assert c.mode == "SEA"
    assert [n.label for n in c.needed] == ["commercial invoice", "packing list"]


def test_c_errors_are_only_what_was_planted(c):
    assert sorted(f.title for f in c.errors if f.rating is not Rating.MISSING) == sorted(
        [f.title for f in c.findings if f.check == "SPELLING"] + [f.title for f in c.findings if "partial shipment" in f.title]
        + [f.title for f in c.findings if f.check == "FREIGHTTERMS"])   # the sample house bill says prepaid; owner rule: collect
