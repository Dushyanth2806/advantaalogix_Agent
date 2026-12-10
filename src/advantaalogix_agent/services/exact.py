"""Exact numbers. Owner decision 2026-12-05: nothing is ever rounded.

All arithmetic is done with fractions.Fraction built from the text of the documents. A value that ends is
shown in full; a value that does not end (1,203,520 / 6000) is shown as an exact fraction plus digits that are
CUT, never rounded. Grouping: rupee amounts use Indian grouping (2,50,000); everything else uses western
grouping (769,637.00), as in the owner's own example.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction
from typing import Optional

INDIAN_CURRENCIES = {"INR", "RS", "RS.", "RUPEES", "₹"}
_CURRENCY = re.compile(
    r"\b(?:INR|USD|EUR|CNY|GBP|AED|SGD|JPY|HKD|RMB|YUAN|EUROS?|DOLLARS?|RUPEES?|POUNDS?|RS\.?)\b|₹|€|\$", re.IGNORECASE)
_SYMBOLS = {"€": "EUR", "$": "USD", "₹": "INR"}
_WORDS = {"EURO": "EUR", "EUROS": "EUR", "DOLLAR": "USD", "DOLLARS": "USD", "RUPEE": "INR", "RUPEES": "INR",
          "RS": "INR", "POUND": "GBP", "POUNDS": "GBP", "RMB": "CNY", "YUAN": "CNY"}


def currency_code(text: str) -> Optional[str]:
    """The three-letter code for a currency written as a code, a symbol or a word (EUR, €, Euros, EURO)."""
    found = _CURRENCY.search(text or "")
    if not found:
        return None
    raw = found.group(0)
    code = _SYMBOLS.get(raw) or raw.upper().rstrip(".")
    return _WORDS.get(code, code)
_TOKEN = re.compile(r"-?\d[\d,.]*\d|-?\d")


def is_terminating(value: Fraction) -> bool:
    d = value.denominator
    for p in (2, 5):
        while d % p == 0:
            d //= p
    return d == 1


def decimal_places(value: Fraction) -> int:
    """Digits after the point needed to write a terminating fraction exactly."""
    if not is_terminating(value):
        raise ValueError("this number does not end")
    places, scaled = 0, value
    while scaled.denominator != 1:
        scaled *= 10
        places += 1
    return places


def cut(value: Fraction, places: int) -> Fraction:
    """Cut (truncate toward zero) to `places` decimals. Used only to DISPLAY digits of a number that never ends."""
    sign = -1 if value < 0 else 1
    scaled = abs(value) * 10 ** places
    return Fraction(sign * (scaled.numerator // scaled.denominator), 10 ** places)


def _group(digits: str, style: str) -> str:
    if len(digits) <= 3:
        return digits
    head, tail = digits[:-3], digits[-3:]
    if style == "indian":
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        return ",".join(parts + [tail])
    parts = []
    while len(head) > 3:
        parts.insert(0, head[-3:])
        head = head[:-3]
    parts.insert(0, head)
    return ",".join(parts + [tail])


def _fixed(value: Fraction, places: int, style: str) -> str:
    sign = "-" if value < 0 else ""
    scaled = abs(value) * 10 ** places
    whole, fraction = divmod(scaled.numerator // scaled.denominator, 10 ** places) if places else (
        scaled.numerator // scaled.denominator, 0)
    text = _group(str(whole), style)
    return f"{sign}{text}" + (f".{str(fraction).rjust(places, '0')}" if places else "")


def format_exact(value: Fraction, *, currency: Optional[str] = None, unit: Optional[str] = None,
                 min_decimals: int = 0, cut_digits: int = 6) -> str:
    """The exact value as text. Padding zeros are added up to min_decimals (padding is not rounding)."""
    style = "indian" if (currency or "").upper() in INDIAN_CURRENCIES else "western"
    if is_terminating(value):
        text = _fixed(value, max(decimal_places(value), min_decimals), style)
    else:
        shown = cut(value, cut_digits)
        text = _fixed(shown, cut_digits, style) + "..."
        text += f" (exactly {_group(str(abs(value.numerator)), style)}/{_group(str(value.denominator), style)}"
        text += ")" if value > 0 else ")"
        if value < 0:
            text = "-" + text if not text.startswith("-") else text
    if currency:
        text = f"{currency.upper()} {text}"
    if unit:
        text = f"{text} {unit}"
    return text


@dataclass(frozen=True)
class ParsedNumber:
    value: Fraction
    text: str                 # the token as written
    decimals_shown: int       # digits after the decimal point as written
    ambiguous: bool = False   # "1,234" could be 1234 or 1.234
    currency: Optional[str] = None


def parse_number(text: str) -> Optional[ParsedNumber]:
    """Read the first number in `text` exactly. Handles 20,154.40  2,50,000  769637,00  1.234,56."""
    if not text:
        return None
    currency = None
    currency = currency_code(text)
    match = _TOKEN.search(text)
    if not match:
        return None
    token = match.group(0)
    negative = token.startswith("-")
    body = token.lstrip("-").strip(",.")
    ambiguous = False
    if "," in body and "." in body:
        if body.rfind(".") > body.rfind(","):
            clean, decimals = body.replace(",", ""), len(body) - body.rfind(".") - 1
        else:
            clean = body.replace(".", "").replace(",", ".")
            decimals = len(body) - body.rfind(",") - 1
    elif "," in body:
        groups = body.split(",")
        if len(groups) == 2 and 1 <= len(groups[1]) <= 2:
            clean, decimals = f"{groups[0]}.{groups[1]}", len(groups[1])       # decimal comma: 769637,00
        else:
            clean, decimals = "".join(groups), 0                               # thousands: 2,50,000 / 1,234
            # "1,234" could be 1.234 in a European document; "90,000" or "20,154" is read as thousands
            ambiguous = len(groups) == 2 and len(groups[1]) == 3 and len(groups[0]) == 1
    elif body.count(".") > 1:
        clean, decimals = body.replace(".", ""), 0                             # 1.234.567
    elif "." in body:
        clean, decimals = body, len(body) - body.rfind(".") - 1
    else:
        clean, decimals = body, 0
    value = Fraction(clean)
    return ParsedNumber(-value if negative else value, token, decimals, ambiguous, currency)


def compare_printed(printed_text: str, exact: Fraction) -> str:
    """EXACT, ROUNDED or DIFFERENT. ROUNDED means the document's figure is within one unit of its own last
    printed digit of our exact value (the document shows fewer decimals). Nothing is rounded here."""
    parsed = parse_number(printed_text)
    if parsed is None:
        return "DIFFERENT"
    if parsed.value == exact:
        return "EXACT"
    if abs(parsed.value - exact) < Fraction(1, 10 ** parsed.decimals_shown):
        return "ROUNDED"
    return "DIFFERENT"


def round_half_up(value: Fraction, places: int) -> Fraction:
    """Owner rule 2026-12-09 for printed money amounts: .5 and above goes to the next value, below .5 to the lower one
    (1.6 -> 2, 2.5 -> 3, 4.9 -> 5, 1.1 -> 1, 9.2 -> 9, 3.3 -> 3). Exact fractions; used only to judge a figure the DOCUMENT
    rounded, never to change a figure we show."""
    scale = Fraction(10) ** places
    scaled = abs(value) * scale
    whole = (scaled + Fraction(1, 2)).__floor__()
    return (whole if value >= 0 else -whole) / scale


def compare_half_up(printed_text: str, exact: Fraction) -> str:
    """EXACT, ROUNDED or DIFFERENT. ROUNDED means the document's figure equals our exact value rounded half up to the
    decimals the document shows. A whole-number figure may also be our value rounded half up to a whole number even when it
    is printed with '.00' (documents that round every line to whole dollars print totals that way)."""
    parsed = parse_number(printed_text)
    if parsed is None:
        return "DIFFERENT"
    if parsed.value == exact:
        return "EXACT"
    places = range(parsed.decimals_shown, -1, -1) if parsed.value.denominator == 1 else (parsed.decimals_shown,)
    if any(parsed.value == round_half_up(exact, k) for k in places):
        return "ROUNDED"
    return "DIFFERENT"
