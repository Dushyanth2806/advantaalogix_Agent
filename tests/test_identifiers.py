import random
import string

import pytest

from advantaalogix_agent.core import identifiers as ids

B36 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def reference_gstin_check(first14: str) -> str:
    """A second, differently written implementation of the documented method (right to left, factor 2 first)."""
    factor, total = 2, 0
    for char in reversed(first14):
        digit = factor * B36.index(char)
        factor = 1 if factor == 2 else 2
        total += digit // 36 + digit % 36
    return B36[(36 - total % 36) % 36]


def make_gstin(state="27", pan="AAAPA1234A", entity="1") -> str:
    body = f"{state}{pan}{entity}Z"
    return body + reference_gstin_check(body)


def test_gstin_algorithm_agrees_with_an_independent_implementation():
    rng = random.Random(7)
    for _ in range(300):
        pan = "".join(rng.choices(string.ascii_uppercase, k=3)) + rng.choice("PCHFATBLJG") \
              + rng.choice(string.ascii_uppercase) + "".join(rng.choices(string.digits, k=4)) + rng.choice(string.ascii_uppercase)
        state = f"{rng.randint(1, 38):02d}"
        gstin = make_gstin(state, pan, rng.choice("123456789ABCDEF"))
        assert ids.check_gstin(gstin).valid, gstin


def test_valid_gstin_reports_state_and_pan():
    gstin = make_gstin()
    result = ids.check_gstin(gstin)
    assert result.valid and "state code 27" in result.notes and "PAN AAAPA1234A" in result.notes
    assert ids.gstin_embedded_pan(gstin) == "AAAPA1234A"


@pytest.mark.parametrize("value,part", [
    ("27AAAPA1234A1Z5X", "exactly 15 characters; this one has 16"),
    ("27AAAPA1234A1Z", "exactly 15 characters; this one has 14"),
    ("27aaapa1234a1zc", "capital letters and digits"),
    ("00AAAPA1234A1Z5", "not a valid state code"),
    ("27AAAZA1234A1Z5", "not a valid PAN"),
    ("27AAAPA1234A1X5", "must be Z"),
    ("", "exactly 15 characters; this one has 0"),
])
def test_invalid_gstin_is_reported_with_a_reason_and_never_repaired(value, part):
    r = ids.check_gstin(value)
    assert not r.valid and part in r.reason and r.value == value.strip()


def test_gstin_wrong_check_character_names_the_right_one():
    good = make_gstin()
    bad = good[:-1] + ("A" if good[-1] != "A" else "B")
    r = ids.check_gstin(bad)
    assert not r.valid and f"should be {good[-1]}" in r.reason


def test_pan_and_iec():
    assert ids.check_pan("ABCPE1234F").valid and ids.check_iec("0305000123").valid
    assert "10 characters" in ids.check_pan("ABCPE1234").reason
    assert "holder type" in ids.check_pan("ABCZE1234F").reason
    assert "exactly 10" in ids.check_iec("03050001234").reason
    assert not ids.check_iec("03050001!4").valid


@pytest.mark.parametrize("value,valid,part", [
    ("85389000", True, ""), ("8536 49 00", True, ""), ("8536.49.00", True, ""),
    ("8536", True, ""), ("85", False, "at least 4"),
    ("8536 4900 10", False, "10 digits"), ("85A89000", False, "digits only"), ("", False, "no HSN"),
])
def test_hsn(value, valid, part):
    r = ids.check_hsn(value)
    assert r.valid is valid and part in r.reason


def test_hsn_layout_spaces_are_removed_but_digits_are_never_changed():
    assert ids.check_hsn("8536 49 00").value == "85364900"
    assert any("fewer than 8" in n for n in ids.check_hsn("8536").notes)
    assert ids.check_hsn("85364900").notes == ()


def test_container_numbers_iso_6346():
    assert ids.check_container("CSQU3054383").valid                 # the example in the ISO 6346 standard
    assert ids.check_container("CSQU 305438 3").valid               # printed layout
    r = ids.check_container("CSQU3054384")
    assert not r.valid and "should be 3" in r.reason
    assert "11 characters" in ids.check_container("CSQU305438").reason
    assert "U, J or Z" in ids.check_container("CSQX3054383").reason


def test_air_waybill_numbers():
    r = ids.check_awb("123-45678905")
    assert r.valid and r.value == "12345678905" and "airline prefix 123" in r.notes
    assert ids.check_awb("123 4567 8905").valid
    bad = ids.check_awb("123-45678906")
    assert not bad.valid and "should be 5" in bad.reason and "4567890" in bad.reason
    assert "exactly 11 digits" in ids.check_awb("123-4567890").reason
    assert not ids.check_awb("12A-45678905").valid
