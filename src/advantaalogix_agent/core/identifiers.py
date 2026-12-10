"""Strict identifier checks. An invalid identifier is REPORTED, never repaired.

The only change made to a value is removing spaces, hyphens or dots that documents print for readability
(for example "074 0572 0783"); letters and digits are never altered, added or guessed. A value that fails
gets a plain-English reason that can go straight into a reply.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_BASE36 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_PAN = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")
_PAN_HOLDER_TYPES = "PCHFATBLJG"
_GST_STATE_CODES = {f"{n:02d}" for n in range(1, 39)} | {"97", "99"}
_CONTAINER_LETTERS = {
    "A": 10, "B": 12, "C": 13, "D": 14, "E": 15, "F": 16, "G": 17, "H": 18, "I": 19, "J": 20, "K": 21,
    "L": 23, "M": 24, "N": 25, "O": 26, "P": 27, "Q": 28, "R": 29, "S": 30, "T": 31, "U": 32, "V": 34,
    "W": 35, "X": 36, "Y": 37, "Z": 38,
}


@dataclass(frozen=True)
class Check:
    valid: bool
    value: str                    # the value as given (trimmed), or in canonical form when valid
    reason: str = ""              # plain English, only when invalid
    notes: tuple[str, ...] = ()   # things worth telling the reader even when valid


def _bad(value: str, reason: str) -> Check:
    return Check(False, value, reason)


def _strip_layout(value: str) -> str:
    return re.sub(r"[\s\-.]", "", value or "")


# ---------------- GSTIN / PAN / IEC ----------------
def gstin_check_character(first14: str) -> str:
    total = 0
    for position, char in enumerate(first14):
        product = _BASE36.index(char) * (2 if position % 2 else 1)
        total += product // 36 + product % 36
    return _BASE36[(36 - total % 36) % 36]


def check_gstin(value: str) -> Check:
    gstin = (value or "").strip()
    if len(gstin) != 15:
        return _bad(gstin, f"a GSTIN has exactly 15 characters; this one has {len(gstin)}")
    if not re.fullmatch(r"[0-9A-Z]{15}", gstin):
        return _bad(gstin, "a GSTIN uses only capital letters and digits")
    if gstin[:2] not in _GST_STATE_CODES:
        return _bad(gstin, f"the first two digits ({gstin[:2]}) are not a valid state code")
    pan = gstin[2:12]
    if not _PAN.match(pan) or pan[3] not in _PAN_HOLDER_TYPES:
        return _bad(gstin, f"characters 3 to 12 ({pan}) are not a valid PAN")
    if gstin[12] not in "123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        return _bad(gstin, "the 13th character is not valid")
    if gstin[13] != "Z":
        return _bad(gstin, "the 14th character must be Z")
    expected = gstin_check_character(gstin[:14])
    if gstin[14] != expected:
        return _bad(gstin, f"the last character (check character) is {gstin[14]} but should be {expected}")
    return Check(True, gstin, notes=(f"state code {gstin[:2]}", f"PAN {pan}"))


def gstin_embedded_pan(gstin: str) -> str:
    return gstin[2:12]


def check_pan(value: str) -> Check:
    pan = (value or "").strip()
    if len(pan) != 10:
        return _bad(pan, f"a PAN has exactly 10 characters; this one has {len(pan)}")
    if not _PAN.match(pan):
        return _bad(pan, "a PAN is 5 capital letters, 4 digits, then 1 capital letter")
    if pan[3] not in _PAN_HOLDER_TYPES:
        return _bad(pan, f"the 4th character ({pan[3]}) is not a valid holder type")
    return Check(True, pan)


def check_iec(value: str) -> Check:
    iec = (value or "").strip()
    if len(iec) != 10:
        return _bad(iec, f"an Importer Exporter Code has exactly 10 characters; this one has {len(iec)}")
    if not re.fullmatch(r"[0-9A-Z]{10}", iec):
        return _bad(iec, "an Importer Exporter Code uses only capital letters and digits")
    return Check(True, iec)


# ---------------- HSN ----------------
def check_hsn(value: str) -> Check:
    raw = (value or "").strip()
    digits = _strip_layout(raw)
    if not digits:
        return _bad(raw, "no HSN code was given")
    if not digits.isdigit():
        return _bad(raw, "an HSN code has digits only")
    if len(digits) < 4:
        return _bad(raw, f"an HSN code has at least 4 digits; this one has {len(digits)}")
    if len(digits) > 8:
        return _bad(raw, f"this code has {len(digits)} digits; Indian tariff codes have at most 8")
    notes = ("fewer than 8 digits: the full Indian tariff code has 8",) if len(digits) < 8 else ()
    return Check(True, digits, notes=notes)


# ---------------- container number (ISO 6346) ----------------
def container_check_digit(first10: str) -> int:
    total = 0
    for position, char in enumerate(first10):
        number = int(char) if char.isdigit() else _CONTAINER_LETTERS[char]
        total += number * 2 ** position
    return total % 11 % 10


def check_container(value: str) -> Check:
    raw = (value or "").strip()
    number = _strip_layout(raw)
    if len(number) != 11:
        return _bad(raw, f"a container number has 11 characters (4 letters, 6 digits, 1 check digit); this has {len(number)}")
    if not re.fullmatch(r"[A-Z]{3}[UJZ][0-9]{7}", number):
        return _bad(raw, "a container number is 3 owner letters, U, J or Z, then 7 digits")
    expected = container_check_digit(number[:10])
    if int(number[10]) != expected:
        return _bad(raw, f"the check digit is {number[10]} but should be {expected}")
    return Check(True, number)


# ---------------- air waybill number ----------------
def check_awb(value: str) -> Check:
    raw = (value or "").strip()
    number = _strip_layout(raw)
    origin = re.fullmatch(r"(\d{3})([A-Za-z]{3})(\d{8})", number)
    if origin:                                  # "312 KMG 93428661": airline prefix, origin airport code, serial
        number = origin.group(1) + origin.group(3)
    if not number.isdigit():
        return _bad(raw, "an air waybill number is made of digits only; this one contains letters")
    if len(number) != 11:
        return _bad(raw, f"an air waybill number has exactly 11 digits; this has {len(number)}")
    serial, check = number[3:10], int(number[10])
    expected = int(serial) % 7
    if check != expected:
        return _bad(raw, f"the last digit is {check} but should be {expected} (serial number {serial} divided by 7 leaves {expected})")
    notes = (f"airline prefix {number[:3]}",) + ((f"origin airport code {origin.group(2).upper()}",) if origin else ())
    return Check(True, number, notes=notes)
