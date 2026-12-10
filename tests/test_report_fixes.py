"""Fixes found by running the real documents (2026-12-07). All values below are invented."""
from advantaalogix_agent.models.enums import Rating
from advantaalogix_agent.core.settings import Settings
from advantaalogix_agent.services import checks_arith as ar
from advantaalogix_agent.services import checks_other as co
from advantaalogix_agent.services.hsn_check import collect_lines
from advantaalogix_agent.services.report import build_report, render_text
from advantaalogix_agent.services.rules import load_rules
from advantaalogix_agent.services.tracking import collect_refs
from advantaalogix_agent.services.verification import run_checks

from .verify_factory import ctx, item, make_doc


# ---- a policy that gives its details under other field names is not "missing" them ----
def test_flight_and_air_waybill_number_count_as_vessel_or_flight_and_transport_document():
    pol = make_doc("INSURANCE_POLICY", [("POLICY_NO", "P-1"), ("INSURED", "ACME"), ("SUM_INSURED", "INR 100.00"),
                                         ("INVOICE_NO", "I-1"), ("FLIGHT_NO", "XX123"), ("HAWB_NO", "ABC12345")])
    titles = {f.title for f in co.check_missing(ctx(pol))}
    assert "The insurance policy has no vessel or flight details" not in titles
    assert "The insurance policy has no bill of lading or air waybill number" not in titles


def test_a_policy_with_neither_is_still_reported_missing():
    pol = make_doc("INSURANCE_POLICY", [("POLICY_NO", "P-1"), ("INSURED", "ACME"), ("SUM_INSURED", "INR 100.00"),
                                         ("INVOICE_NO", "I-1")])
    titles = {f.title for f in co.check_missing(ctx(pol))}
    assert "The insurance policy has no vessel or flight details" in titles
    assert "The insurance policy has no bill of lading or air waybill number" in titles


# ---- a bare sum insured must not be assumed to be in the invoice currency ----
def _pair(policy_fields):
    inv = make_doc("COMMERCIAL_INVOICE", [("INVOICE_TOTAL", "9181.33"), ("CURRENCY", "USD")], key="INV1")
    pol = make_doc("INSURANCE_POLICY", [("INVOICE_NO", "INV1"), *policy_fields])
    return inv, pol


def test_bare_sum_insured_with_two_currencies_is_unable_to_determine_not_an_error():
    inv, pol = _pair([("SUM_INSURED", "1,248,656.12"), ("CURRENCY", "INR"), ("CURRENCY", "USD")])
    (f,) = ar.check_insurance(ctx(inv, pol))
    assert f.rating is Rating.UNABLE_TO_DETERMINE and "not clear" in f.title


def test_bare_sum_insured_with_one_different_currency_is_not_compared_as_dollars():
    inv, pol = _pair([("SUM_INSURED", "1,248,656.12"), ("CURRENCY", "INR")])
    (f,) = ar.check_insurance(ctx(inv, pol))
    assert f.rating is Rating.UNABLE_TO_DETERMINE and "different currencies" in f.title


def test_bare_sum_insured_in_the_invoice_currency_is_checked_exactly():
    inv, pol = _pair([("SUM_INSURED", "10,099.463"), ("CURRENCY", "USD")])
    assert ar.check_insurance(ctx(inv, pol)) == []


# ---- rate quotations belong to the cost use case: set aside, not compared ----
def test_rate_quotation_is_set_aside_and_named_in_the_report():
    inv = make_doc("COMMERCIAL_INVOICE", [("INVOICE_NO", "I-1"), ("CURRENCY", "USD")], key="I1")
    quote = make_doc("RATE_QUOTATION", [("PORT_OF_DISCHARGE", "Faraway Port")], filename="rates.xlsx")
    hawb = make_doc("HAWB", [("HAWB_NO", "H-1"), ("AIRPORT_DESTINATION", "Home City")], key="H-1")
    result = run_checks([inv, quote, hawb], Settings(_env_file=None))
    assert [d.filename for d in result.set_aside] == ["rates.xlsx"] and quote not in result.docs
    assert not any("rate quotation" in f.title.lower() for f in result.findings)
    text = render_text(build_report(result, load_rules(), "SC-1", 1))
    assert "Not compared: Rate quotation (file rates.xlsx)" in text and "belongs to a different request" in text


# ---- values read from a scan are not "documents still needed" ----
def test_unverifiable_values_have_their_own_section():
    d = make_doc("INSURANCE_POLICY", [("POLICY_NO", "P-1")], filename="scan.pdf")
    d.dropped.append("the premium 'INR 5,67' on page 1 was read from a scan and could not be confirmed (unable to verify)")
    text = render_text(build_report(run_checks([d], Settings(_env_file=None)), load_rules(), "SC-1", 1))
    needed = text.split("DOCUMENTS STILL NEEDED")[1].split("VALUES I COULD NOT VERIFY")[0]
    assert "premium" not in needed
    assert "VALUES I COULD NOT VERIFY" in text and "scan.pdf: the premium" in text


# ---- HSN section ----
def test_packing_rows_without_a_code_are_not_reported_as_missing_hsn():
    inv = make_doc("COMMERCIAL_INVOICE", filename="ci.xlsx", items=[
        item(line_no="1", description="Widget A", hsn="85389000", unit_price="8.27", amount="100.00"),
        item(line_no="2", description="Widget B", hsn="85389000", unit_price="2.00", amount="50.00"),
        item(line_no="1", description="Widget A", count="1", line_weight="12.9"),       # packing list rows
        item(line_no="6-15", description="Housing", count="10", line_weight="67.2")])
    lines = collect_lines([inv])
    assert [(ln.line_no, ln.hsn) for ln in lines] == [("1", "85389000"), ("2", "85389000")]


def test_an_invoice_line_with_a_price_but_no_code_is_still_reported_missing():
    inv = make_doc("COMMERCIAL_INVOICE", filename="ci.xlsx", items=[
        item(line_no="1", description="Widget A", hsn="85389000", amount="100.00"),
        item(line_no="2", description="Widget B", amount="50.00")])
    assert [(ln.line_no, ln.hsn) for ln in collect_lines([inv])] == [("1", "85389000"), ("2", "")]


def test_the_same_code_and_description_in_two_files_is_one_line():
    a = make_doc("COMMERCIAL_INVOICE", filename="ci.xlsx", items=[item(line_no="1", description="Widget A", hsn="85389000", amount="1")])
    b = make_doc("TECHNICAL_WRITEUP", filename="tech.pdf", items=[item(line_no="1", description="widget  a", hsn="85389000")])
    (ln,) = collect_lines([a, b])
    assert ln.filename == "ci.xlsx" and ln.also_in == ("tech.pdf",)


def test_two_identical_lines_in_the_same_file_are_not_merged():
    a = make_doc("COMMERCIAL_INVOICE", filename="ci.xlsx", items=[
        item(line_no="1", description="Widget A", hsn="85389000", amount="1"),
        item(line_no="2", description="Widget A", hsn="85389000", amount="1")])
    assert len(collect_lines([a])) == 2


# ---- tracking: the waybills' flight number is used before one quoted on an insurance certificate ----
def test_flight_number_from_the_waybill_comes_before_the_policys():
    pol = make_doc("INSURANCE_POLICY", [("FLIGHT_NO", "XX999")], filename="policy.pdf")
    mawb = make_doc("MAWB", [("FLIGHT_NO", "XX123")], filename="mawb.pdf")
    refs = collect_refs([pol, mawb])
    assert [r.source for r in refs.flights] == ["mawb.pdf", "policy.pdf"]


def test_bare_sum_insured_with_no_currency_on_the_policy_is_never_assumed_to_be_the_invoices():
    inv, pol = _pair([("SUM_INSURED", "1,248,656.12")])
    (f,) = ar.check_insurance(ctx(inv, pol))
    assert f.rating is Rating.UNABLE_TO_DETERMINE and "not clear" in f.title
