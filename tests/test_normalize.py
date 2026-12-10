import datetime as dt
from fractions import Fraction as F

import pytest

from advantaalogix_agent.services.normalize import (address_relation, canonical_name, dates_equal, describe_chars,
                                                    describe_difference, name_relation, parse_date,
                                                    parse_volume_m3, parse_weight_kg, words_to_number)


# ---------------- names ----------------
def test_identical_apart_from_case_and_spaces():
    assert name_relation("Kernex  Microsystems (India) Ltd.", "KERNEX MICROSYSTEMS (INDIA) LTD.").kind == "IDENTICAL"


@pytest.mark.parametrize("a,b", [
    ("KERNEX MICROSYSTEMS (INDIA) LTD.", "KERNEX MICROSYSTEMS INDIA LTD"),           # brackets and full stop
    ("KERNEX MICROSYSTEMS INDIA LTD", "KERNEX MICROSYSTEMS INDIA LIMITED"),          # LTD / LIMITED
    ("KERNEX MICROSYSTEMS INDIA LTD", "KERNEX MICRO SYSTEMS INDIA LTD"),             # spacing
    ("Keus Automation Pvt. Ltd.", "KEUS AUTOMATION PRIVATE LIMITED"),
])
def test_format_only_differences(a, b):
    r = name_relation(a, b)
    assert r.kind == "FORMAT_ONLY" and r.differences


def test_typo_reports_the_exact_missing_letter():
    r = name_relation("KERNEX MICOSYSTEMS (INDIA) LTD.", "KERNEX MICROSYSTEMS (INDIA) LTD.")
    assert r.kind == "TYPO"
    assert r.differences == ("'MICOSYSTEMS' and 'MICROSYSTEMS' (missing 'R')",)


def test_spacing_and_punctuation_are_described():
    assert describe_difference("KERNEX MICRO SYSTEMS INDIA", "KERNEX MICROSYSTEMS INDIA") == \
        ("spaced differently: 'MICRO SYSTEMS' and 'MICROSYSTEMS'",)
    assert describe_difference("KERNEX (INDIA) LTD.", "KERNEX INDIA LTD") == \
        ("punctuation differs: '(INDIA)' and 'INDIA'", "punctuation differs: 'LTD.' and 'LTD'")


def test_different_companies_are_different():
    assert name_relation("MAYURI ASSOCIATES", "KEUS AUTOMATION PVT LTD").kind == "DIFFERENT"
    assert name_relation("Wabtec Netherlands B.V.", "Mors Smitt Asia Ltd").kind == "DIFFERENT"


def test_describe_chars_uses_exact_characters():
    assert describe_chars("TECHOLOGY", "TECHNOLOGY") == "missing 'N'"
    assert describe_chars("HYERABAD", "HYDERABAD") == "missing 'D'"
    assert describe_chars("TELENGANA", "TELANGANA") == "'E' where the other has 'A'"
    assert describe_chars("TELANGANAA", "TELANGANA") == "extra 'A'"
    assert describe_chars("CAT", "CUT") == "'A' where the other has 'U'"


def test_canonical_name_maps_legal_suffixes():
    assert canonical_name("Demo Private Limited") == canonical_name("DEMO PVT. LTD.") == "DEMO PVT LTD"


# ---------------- addresses ----------------
def test_street_number_only_difference():
    r = address_relation("26/F Casey Aberdeen House 36 Heung Yip Road", "26/F Casey Aberdeen House 38 Heung Yip Road")
    assert r.kind == "DIGITS_ONLY" and len(r.differences) == 1
    assert "'36' and '38'" in r.differences[0]


def test_address_spelling_difference_and_different_places():
    assert address_relation("HARDWARE TECHNOLOGY PARK", "HARDWARE TECHOLOGY PARK").kind == "TYPO"
    assert address_relation("Banjara Hills Hyderabad 500034", "Tolichowki Hyderabad 500008").kind == "DIFFERENT"
    assert address_relation("Plot 38, Hyderabad", "PLOT 38 HYDERABAD").kind in ("IDENTICAL", "FORMAT_ONLY")


# ---------------- dates ----------------
@pytest.mark.parametrize("text,expected,ambiguous", [
    ("20-Jul-2026", dt.date(2026, 7, 20), False),
    ("19.NOV.2026", dt.date(2026, 11, 19), False),
    ("19,Nov 2026", dt.date(2026, 11, 19), False),
    ("4th., Nov, 2026", dt.date(2026, 11, 4), False),
    ("Nov 19, 2026", dt.date(2026, 11, 19), False),
    ("2026-07-02", dt.date(2026, 7, 2), False),
    ("23.04.2026", dt.date(2026, 4, 23), False),
    ("14/7/2026", dt.date(2026, 7, 14), False),            # 14 cannot be a month
    ("07/14/2026", dt.date(2026, 7, 14), False),           # 14 cannot be a month: read month-first
    ("15-11-2026", dt.date(2026, 11, 15), False),
    ("02/03/2026", dt.date(2026, 3, 2), True),             # day-first, but flagged
])
def test_parse_date(text, expected, ambiguous):
    p = parse_date(text)
    assert p.value == expected and p.ambiguous is ambiguous


def test_ambiguous_date_keeps_the_other_reading_and_swiss_dates_fail_cleanly():
    p = parse_date("02/03/2026")
    assert p.alternative == dt.date(2026, 2, 3)
    assert parse_date("not a date") is None and parse_date("31/02/2026") is None and parse_date("") is None


def test_swift_style_date_only_when_asked():
    assert parse_date("260702", yymmdd=True).value == dt.date(2026, 7, 2)
    assert parse_date("260702") is None


def test_dates_equal_and_the_golden_waybill_date_difference():
    assert dates_equal(parse_date("19.NOV.2026"), parse_date("19-11-2026")) == (True, "")
    equal, note = dates_equal(parse_date("15-11-2026"), parse_date("19.NOV.2026"))
    assert not equal
    equal, note = dates_equal(parse_date("02/03/2026"), parse_date("3-Feb-2026"))     # 2 March, or 3 February
    assert equal and "swapped" in note
    assert not dates_equal(parse_date("02/03/2026"), parse_date("2-Feb-2026"))[0]
    equal, note = dates_equal(parse_date("02/03/2026"), parse_date("02-Mar-2026"))
    assert equal and "two ways" in note


# ---------------- weights and volumes ----------------
@pytest.mark.parametrize("text,kg,stated", [
    ("108.000KGS", F(108), True), ("137.0 kg", F("137.0"), True), ("2 tonnes", F(2000), True),
    ("500 g", F(1, 2), True), ("10 lbs", F(453592370, 10 ** 8), True), ("137.0", F("137.0"), False),
    ("12.9", F("12.9"), False),
])
def test_parse_weight_kg_exact_with_unit_flag(text, kg, stated):
    q = parse_weight_kg(text)
    assert q.value == kg and q.unit_stated is stated


@pytest.mark.parametrize("text,m3,stated", [
    ("0.47 m³", F("0.47"), True), ("1.20CBM", F("1.20"), True), ("465948 cm3", F(465948, 10 ** 6), True),
    ("1.2035", F("1.2035"), False),
])
def test_parse_volume_m3(text, m3, stated):
    q = parse_volume_m3(text)
    assert q.value == m3 and q.unit_stated is stated


# ---------------- amount in words ----------------
def test_amount_in_words_indian_and_western():
    r = words_to_number("Euros: Seven lakhs sixty nine thousand six hndred and thirty seven only")
    assert r.value == 769637 and r.typos == (("hndred", "hundred"),)
    assert words_to_number("Two lakh fifty thousand only").value == 250000
    assert words_to_number("Twenty thousand one hundred fifty four").value == 20154
    assert words_to_number("One crore two lakh").value == 10200000
    assert words_to_number("One million two hundred thousand").value == 1200000
    assert words_to_number("USD nine thousand one hundred and eighty one only").value == 9181


def test_amount_in_words_unreadable_returns_none():
    assert words_to_number("banana pudding") is None and words_to_number("") is None and words_to_number("only") is None


def test_a_name_with_words_left_off_is_a_shortened_variant_not_a_different_company():
    r = name_relation("KERNEX MICROSYSTEMS", "KERNEX MICROSYSTEMS (INDIA) LTD.")
    assert r.kind == "SHORTENED" and r.differences == ("'(INDIA) LTD.' appears only in the second",)
    assert name_relation("DEMO MICRO SYSTEMS INDIA LIMITED", "DEMO MICROSYSTEMS").kind == "SHORTENED"
    assert name_relation("DEMO MICOSYSTEMS (INDIA) LTD.", "DEMO MICROSYSTEMS").kind == "SHORTENED"   # shortened and a typo
    assert name_relation("UNITED TRADERS", "UNITED TRADING PVT LTD").kind == "DIFFERENT"
    assert name_relation("ACME", "ACME TRADING PVT LTD").kind == "DIFFERENT"          # one common word is not enough
    assert name_relation("DEMO TRADING", "OTHER TRADING CO").kind == "DIFFERENT"


def test_the_same_address_with_typos_and_less_detail_is_still_the_same_address():
    po = "Technopolis plot no:38-41, Hardware technology park, TSIIC layout, Survey no: 1/1, Raviryal, Hyderabad -501510."
    inv = "TECHOPOLIS, PLOT NO: 38-41, HARDWARE TECHOLOGY PARK, TSIIC LAYOUT, RAVIRYAL(V), HYERABAD TELANGANA 501510 India"
    hawb = "TECHNOPOLIS, PLOT NO:38-41, HARDWARE TECHNOLOGY PARK, TSIIC* 501510 HYDERABAD India"
    assert address_relation(po, inv).kind in ("SHORTENED", "TYPO")
    assert address_relation(po, hawb).kind == "SHORTENED" and address_relation(inv, hawb).kind in ("SHORTENED", "TYPO")
    assert address_relation("Banjara Hills Hyderabad 500034", "Tolichowki Hyderabad 500008").kind == "DIFFERENT"


def test_amount_in_words_with_cents_or_paise_is_read_as_hundredths_not_added_to_the_whole():
    from fractions import Fraction
    from advantaalogix_agent.services.normalize import words_to_number
    r = words_to_number("SAY TOTAL USD THIRTEEN THOUSAND FIVE HUNDRED NINETY NINE AND FIFTY CENTS ONLY")
    assert r.value == Fraction(1359950, 100)                                         # 13,599.50, not 13,649
    assert words_to_number("USD ONE HUNDRED AND TWENTY FIVE ONLY").value == 125       # no minor part: unchanged
    assert words_to_number("Rupees five hundred and twenty five paise only").value == Fraction(50025, 100)
    assert words_to_number("Seven lakhs sixty nine thousand six hndred and thirty seven only").value == 769637
    assert words_to_number("fifty cents").value == Fraction(1, 2) and words_to_number("cents") is None
