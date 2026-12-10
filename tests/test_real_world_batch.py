"""Fixes found by running the pipeline on the owner's real reference documents (extraction mocked, checks real)."""
from advantaalogix_agent.core import identifiers as ids
from advantaalogix_agent.core.settings import Settings
from advantaalogix_agent.models.enums import Rating, Severity
from advantaalogix_agent.services import checks_other as co
from advantaalogix_agent.services.checks_pairs import compare_concepts, relation
from advantaalogix_agent.services.docdata import DocField
from advantaalogix_agent.services.exact import currency_code, parse_number
from advantaalogix_agent.services.normalize import address_relation, name_relation
from advantaalogix_agent.services.report import build_report, render_text
from advantaalogix_agent.services.rules import load_rules
from advantaalogix_agent.services.verification import run_checks

from .verify_factory import ctx, make_doc


def run(*docs):
    return compare_concepts(ctx(*docs))


def rel(kind, a, b):
    return relation(kind, DocField("X", a, 1, ""), DocField("X", b, 1, ""))


# ---------------- air waybill formats ----------------
def test_house_waybill_master_reference_with_the_origin_airport_between_is_valid():
    r = ids.check_awb("312 KMG 93428661")
    assert r.valid and r.value == "31293428661" and "origin airport code KMG" in r.notes
    assert rel("ID", "312 KMG 93428661", "312-93428661").kind == "EQUAL"


def test_a_house_style_number_in_a_master_field_is_explained_not_miscounted():
    r = ids.check_awb("ISCMH459062")
    assert not r.valid and r.reason == "an air waybill number is made of digits only; this one contains letters"
    assert ids.check_awb("123-4567890").reason == "an air waybill number has exactly 11 digits; this has 10"


# ---------------- currencies ----------------
def test_currency_written_as_code_symbol_or_word_is_the_same_currency():
    assert {currency_code(t) for t in ("EUR", "Euros", "EURO 22,171.00", "\u20ac 10", "euro")} == {"EUR"}
    assert currency_code("Rs. 2,50,000") == "INR" and currency_code("USD 5") == "USD" and currency_code("nothing") is None
    p = parse_number("EURO 22,171.00 (INR 2,481,378.00)")
    assert p.currency == "EUR" and p.value == 22171


def test_currency_concept_uses_codes_and_never_compares_freight_documents():
    po = make_doc("PURCHASE_ORDER", [("CURRENCY", "Euros")])
    inv = make_doc("COMMERCIAL_INVOICE", [("CURRENCY", "EUR")])
    assert run(po, inv) == []
    usd = make_doc("INSURANCE_POLICY", [("CURRENCY", "USD")])
    (f,) = run(inv, usd)
    assert f.severity is Severity.IMPORTANT and "Currency is not the same" in f.title
    mawb = make_doc("MAWB", [("CURRENCY", "CNY")])
    hawb = make_doc("HAWB", [("CURRENCY", "USD")])
    assert run(inv, mawb, hawb) == []                                         # freight currency is a different thing


def test_the_hsn_on_an_insurance_policy_is_never_compared_with_the_goods_hsn():
    inv = make_doc("COMMERCIAL_INVOICE", [("HSN_CODE", "8536 49 00")])
    policy = make_doc("INSURANCE_POLICY", [("HSN_CODE", "997139")])           # an insurer's service code
    assert run(inv, policy) == []


# ---------------- ids ----------------
def test_numbers_written_with_letters_in_front_or_behind_are_minor_variants():
    assert rel("ID", "KMIL: PUR: MS: 25279", "25279").kind == "SHORTENED"
    assert rel("ID", "LTD20261101V106&8-air", "LTD20261101V106&8").kind == "SHORTENED"
    assert rel("ID", "V.W076", "W076").kind == "SHORTENED"
    assert rel("ID", "5001", "15001").kind == "DIFFERENT"                    # a missing digit is a real difference
    assert rel("ID", "INV-500", "INV-501").kind == "DIFFERENT"


# ---------------- names and addresses ----------------
def test_a_leading_m_s_is_not_part_of_the_name():
    assert name_relation("M/s. Mors Smitt asia Ltd", "Mors Smitt Asia Ltd.").kind == "FORMAT_ONLY"
    assert name_relation("Messrs. Acme Trading Ltd", "ACME TRADING LTD").kind == "FORMAT_ONLY"


def test_an_address_label_or_punctuation_never_makes_two_addresses_differ():
    a = "2601 Unit1 Bld 10,Hongfa Wanyue Shan Jingting,Guangming Street, Shenzhen, China"
    b = "ADD:2601 UNIT1 BLD 10,HONGFA WANYUE SHAN JINGTING,GUANGMING STREET, SHENZHEN\uff0c CHINA"
    assert address_relation(a, b).kind == "IDENTICAL"


def test_the_same_address_with_more_or_less_detail_is_a_minor_variant():
    full = "Technopolis plot no:38-41, Hardware technology park, TSIIC layout, Survey no: 1/1, Raviryal, Hyderabad -501510."
    short = "TECHNOPOLIS, PLOT NO:38-41, HARDWARE TECHNOLOGY PARK, TSIIC 501510 HYDERABAD India"
    r = address_relation(full, short)
    assert r.kind == "SHORTENED"
    assert address_relation("Banjara Hills Hyderabad 500034", "Tolichowki Hyderabad 500008").kind == "DIFFERENT"


# ---------------- ports and descriptions ----------------
def test_airport_code_versus_city_is_a_question_while_a_country_added_is_a_formatting_minor():
    hawb = make_doc("HAWB", [("AIRPORT_DESTINATION", "HYD - Rajiv Gandhi")])
    policy = make_doc("INSURANCE_POLICY", [("PORT_OF_DISCHARGE", "INDIA,TELANGANA,HYDERABAD")])
    (f,) = run(hawb, policy)
    assert f.rating is Rating.UNABLE_TO_DETERMINE and "mean the same place" in f.normal_reason
    house = make_doc("BILL_OF_LADING_HOUSE", [("PORT_OF_DISCHARGE", "CHENNAI")])
    master = make_doc("BILL_OF_LADING_MASTER", [("PORT_OF_DISCHARGE", "CHENNAI, INDIA")])
    (g,) = run(house, master)
    assert g.rating is Rating.MISMATCH and g.severity is Severity.MINOR


def test_one_goods_description_written_four_ways_is_one_question_not_six():
    docs = [make_doc("COMMERCIAL_INVOICE", [("GOODS_DESCRIPTION", "Socket")]),
            make_doc("HAWB", [("GOODS_DESCRIPTION", "V32 SOCKET - PCB MOUNT")]),
            make_doc("FREIGHT_CERTIFICATE", [("GOODS_DESCRIPTION", "V32 SOCKET")]),
            make_doc("INSURANCE_POLICY", [("GOODS_DESCRIPTION", "Electronic parts")])]
    findings = run(*docs)
    assert len(findings) == 1 and findings[0].rating is Rating.UNABLE_TO_DETERMINE
    assert {o.value for o in findings[0].observations} == {"Socket", "V32 SOCKET - PCB MOUNT", "V32 SOCKET", "Electronic parts"}


# ---------------- the same mistake reported once ----------------
def test_a_master_number_filed_as_a_house_number_is_reported_once():
    hawb = make_doc("HAWB", [("HAWB_NO", "2607202621"), ("MAWB_NO", "074-05720783")], key="2607202621")
    cert = make_doc("FREIGHT_CERTIFICATE", [("HAWB_NO", "074 0572 0783")])
    result = run_checks([hawb, cert], Settings(_env_file=None))
    titles = [f.title for f in result.findings]
    assert any("is the master air waybill number" in t for t in titles)
    assert not any("House air waybill number is not the same" in t for t in titles)


# ---------------- expected fields ----------------
def test_a_house_waybill_is_not_required_to_show_the_importer_tax_numbers_but_a_house_bill_is():
    assert co.check_missing(ctx(make_doc("HAWB", [("SHIPPER", "A"), ("CONSIGNEE", "B"), ("GROSS_WEIGHT", "1 kg"),
                                                  ("PACKAGES", "1"), ("FREIGHT_TERMS", "COLLECT")]))) == []
    missing = {f.title for f in co.check_missing(ctx(make_doc("BILL_OF_LADING_HOUSE", [("SHIPPER", "A"), ("CONSIGNEE", "B")])))}
    assert missing == {"The house bill of lading has no GSTIN", "The house bill of lading has no Importer Exporter Code"}


# ---------------- one file with two documents ----------------
def test_an_invoice_workbook_with_a_packing_list_sheet_does_not_ask_for_the_packing_list():
    workbook = make_doc("COMMERCIAL_INVOICE", [("INVOICE_NO", "I1")], key="I1")
    workbook.includes = ["PACKING_LIST"]
    needed, mode = co.needed_documents(ctx(make_doc("HAWB", []), workbook))
    assert mode == "AIR" and needed == []
    text = render_text(build_report(run_checks([workbook], Settings(_env_file=None)), load_rules(), "SC-1", 1))
    assert "(file commercial_invoice.pdf), also contains: packing list" in text
