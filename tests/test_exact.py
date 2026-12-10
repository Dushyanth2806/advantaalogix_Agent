from fractions import Fraction as F

import pytest

from advantaalogix_agent.services.exact import (compare_printed, cut, decimal_places, format_exact,
                                                is_terminating, parse_number)


@pytest.mark.parametrize("text,value,decimals,ambiguous", [
    ("20,154.40", F("20154.40"), 2, False),
    ("EUR 769,637.00", F(769637), 2, False),
    ("769637,00", F(769637), 2, False),                  # decimal comma (as on a SWIFT message)
    ("2,50,000", F(250000), 0, False),                   # Indian grouping
    ("1,234", F(1234), 0, True),                         # could also be 1.234 : flagged
    ("1.234,56", F("1234.56"), 2, False),
    ("1.234.567", F(1234567), 0, False),
    ("0.465948", F("0.465948"), 6, False),
    ("-36.61", F("-36.61"), 2, False),
    ("36,61", F("36.61"), 2, False),
    ("8.27", F("8.27"), 2, False),
    ("1.0452450000000002", F("1.0452450000000002"), 16, False),
    ("INR 90,000 / PER SHIPMENT", F(90000), 0, False),
    ("108.000KGS", F(108), 3, False),
])
def test_parse_number_is_exact(text, value, decimals, ambiguous):
    p = parse_number(text)
    assert (p.value, p.decimals_shown, p.ambiguous) == (value, decimals, ambiguous)


def test_parse_number_reads_currency_and_returns_none_without_digits():
    assert parse_number("EUR 769,637.00").currency == "EUR"
    assert parse_number("Rs. 2,50,000").currency == "INR"
    assert parse_number("€ 10.00").currency == "EUR" and parse_number("$5").currency == "USD"
    assert parse_number("no numbers here") is None and parse_number("") is None


def test_floats_are_never_involved():
    # 0.1 + 0.2 is not 0.3 in floating point; exact fractions are
    assert parse_number("0.1").value + parse_number("0.2").value == parse_number("0.3").value


def test_terminating_and_places():
    assert is_terminating(F("22169.84")) and not is_terminating(F(15044, 75))
    assert decimal_places(F("223.3224")) == 4 and decimal_places(F(5)) == 0
    with pytest.raises(ValueError):
        decimal_places(F(1, 3))


@pytest.mark.parametrize("value,places,expected", [
    (F(15044, 75), 6, F(200586666, 10 ** 6)),            # 200.586666 : cut, NOT rounded up
    (F(2, 3), 3, F(666, 1000)), (F(-2, 3), 3, F(-666, 1000)), (F(5), 2, F(5)),
])
def test_cut_never_rounds(value, places, expected):
    assert cut(value, places) == expected


def test_results_that_end_are_shown_in_full():
    assert format_exact(F("22169.84"), currency="EUR", min_decimals=2) == "EUR 22,169.84"
    assert format_exact(F("223.3224")) == "223.3224"                          # not 223.32
    assert format_exact(F("20154.4"), currency="EUR", min_decimals=2) == "EUR 20,154.40"   # padding only
    assert format_exact(F("0.465948"), unit="m3") == "0.465948 m3"
    assert format_exact(F("1465.0024"), min_decimals=2) == "1,465.0024"


def test_results_that_do_not_end_show_the_exact_fraction_and_cut_digits():
    text = format_exact(F(1203520, 6000), unit="kg")
    assert text == "200.586666... (exactly 15,044/75) kg"
    assert "200.59" not in text and "200.587" not in text                     # never rounded up
    assert format_exact(F(2, 3)) == "0.666666... (exactly 2/3)"
    assert format_exact(F(-2, 3)) == "-0.666666... (exactly 2/3)"


def test_grouping_indian_for_rupees_western_otherwise():
    assert format_exact(F(250000), currency="INR", min_decimals=2) == "INR 2,50,000.00"
    assert format_exact(F(12345678), currency="INR") == "INR 1,23,45,678"
    assert format_exact(F(769637), currency="EUR", min_decimals=2) == "EUR 769,637.00"
    assert format_exact(F(1234567)) == "1,234,567"
    assert format_exact(F(-1500), currency="USD") == "USD -1,500"
    assert format_exact(F(999)) == "999"


def test_compare_printed_exact_rounded_different():
    exact = F(465948, 10 ** 6)                                                # 0.465948 m3 from the dimensions
    assert compare_printed("0.465948", exact) == "EXACT"
    assert compare_printed("0.47", exact) == "ROUNDED"                        # the document shows fewer decimals
    assert compare_printed("0.466", exact) == "ROUNDED"
    assert compare_printed("0.5", exact) == "ROUNDED"                         # 0.465948 shown to one decimal
    assert compare_printed("0.6", exact) == "DIFFERENT" and compare_printed("0.40", exact) == "DIFFERENT"
    assert compare_printed("200.0", F(15044, 75)) == "DIFFERENT"              # chargeable weight vs volumetric
    assert compare_printed("22,171.00", F("22169.84")) == "DIFFERENT"
    assert compare_printed("nothing", exact) == "DIFFERENT"
