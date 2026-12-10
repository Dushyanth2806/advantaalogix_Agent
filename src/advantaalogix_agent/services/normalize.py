"""Deterministic normalisation for comparing values from different documents.

Nothing here guesses silently: a date that could be read two ways is flagged, a unit that was not stated is
flagged, a typo in a name is described letter by letter. Differences are described, never corrected.
"""
from __future__ import annotations

import datetime as dt
import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher, get_close_matches
from fractions import Fraction
from typing import Optional

from .exact import parse_number

# ======================= names =======================
_SUFFIX = {"LIMITED": "LTD", "PRIVATE": "PVT", "CORPORATION": "CORP", "COMPANY": "CO", "INCORPORATED": "INC"}
SIMILAR_RATIO = 0.85


def _clean(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").upper().replace("&", " AND ")


def raw_words(text: str) -> list[str]:
    """Words of the value as written (punctuation and brackets removed, letters and digits kept)."""
    return [w for w in re.sub(r"[^\w]+", " ", _clean(text)).split() if w]


def canonical_name(text: str) -> str:
    words = raw_words(text)
    while words and (words[:2] == ["M", "S"] or words[0] in ("MESSRS", "MR", "MRS", "MS", "THE")):   # "M/s." and the like
        words = words[2:] if words[:2] == ["M", "S"] else words[1:]
    return " ".join(_SUFFIX.get(w, w) for w in words)


def _glue(text: str) -> str:
    return canonical_name(text).replace(" ", "")


def same_as_written(a: str, b: str) -> bool:
    """Identical apart from capitals and extra spaces."""
    return " ".join(_clean(a).split()) == " ".join(_clean(b).split())


@dataclass(frozen=True)
class Relation:
    kind: str                    # IDENTICAL | FORMAT_ONLY | TYPO | DIFFERENT
    differences: tuple[str, ...] = ()


def describe_chars(x: str, y: str) -> str:
    """Letter-level difference between two words, using the exact characters."""
    parts = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, x, y, autojunk=False).get_opcodes():
        if tag == "insert":
            parts.append(f"missing '{y[j1:j2]}'")
        elif tag == "delete":
            parts.append(f"extra '{x[i1:i2]}'")
        elif tag == "replace":
            parts.append(f"'{x[i1:i2]}' where the other has '{y[j1:j2]}'")
    return ", ".join(parts)


def _plain(word: str) -> str:
    return re.sub(r"[^\w]+", "", word)


def _merge_spacing(words: list[str], other: list[str], notes: list[str], words_first: bool) -> list[str]:
    """Join two adjacent words of `words` when together they equal one word of `other` ("MICRO SYSTEMS" and
    "MICROSYSTEMS"), noting it, so the rest of the two values can be compared word for word."""
    by_plain = {_plain(w): w for w in other}
    out, i = [], 0
    while i < len(words):
        joined = _plain(words[i]) + _plain(words[i + 1]) if i + 1 < len(words) else None
        if joined and joined in by_plain and joined not in (_plain(words[i]), _plain(words[i + 1])):
            pair = f"{words[i]} {words[i + 1]}"
            notes.append(f"spaced differently: '{pair}' and '{by_plain[joined]}'" if words_first
                         else f"spaced differently: '{by_plain[joined]}' and '{pair}'")
            out.append(by_plain[joined])
            i += 2
        else:
            out.append(words[i])
            i += 1
    return out


def describe_difference(a: str, b: str) -> tuple[str, ...]:
    """Exact differences between two written values (first = the value being checked, second = the reference),
    word by word and letter by letter."""
    out: list[str] = []
    wa = " ".join(_clean(a).split()).split(" ")
    wb = " ".join(_clean(b).split()).split(" ")
    wa = _merge_spacing(wa, wb, out, True)
    wb = _merge_spacing(wb, wa, out, False)
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, wa, wb, autojunk=False).get_opcodes():
        left, right = " ".join(wa[i1:i2]), " ".join(wb[j1:j2])
        if tag == "replace":
            if left.replace(" ", "") == right.replace(" ", ""):
                out.append(f"spaced differently: '{left}' and '{right}'")
            elif i2 - i1 == j2 - j1:
                for x, y in zip(wa[i1:i2], wb[j1:j2]):
                    px, py = _plain(x), _plain(y)
                    if px == py:
                        out.append(f"punctuation differs: '{x}' and '{y}'")
                    elif _SUFFIX.get(px, px) == _SUFFIX.get(py, py):
                        out.append(f"'{x}' and '{y}' (the same word written in full and in short)")
                    elif px.isdigit() and py.isdigit():
                        out.append(f"'{x}' and '{y}'")
                    else:
                        out.append(f"'{x}' and '{y}' ({describe_chars(px, py)})")
            else:
                out.append(f"'{left}' and '{right}'")
        elif tag == "delete":
            out.append(f"'{left}' appears only in the first")
        elif tag == "insert":
            out.append(f"'{right}' appears only in the second")
    return tuple(out)


def words_contained(a: str, b: str) -> bool:
    """All the words of the shorter text appear, in order, in the longer one (even a single word)."""
    wa, wb = raw_words(a), raw_words(b)
    short, long_ = (wa, wb) if len(wa) <= len(wb) else (wb, wa)
    if not short or len(short) == len(long_):
        return False
    it = iter(long_)
    return all(word in it for word in short)


def _is_shortened(a: str, b: str) -> bool:
    """All the words of the shorter name appear, in order, in the longer one (at least two words, so a single
    common word never makes two companies 'the same')."""
    wa, wb = canonical_name(a).split(), canonical_name(b).split()
    short, long_ = (wa, wb) if len(wa) <= len(wb) else (wb, wa)
    if len(short) >= 2 and len(short) != len(long_):
        it = iter(long_)
        if all(word in it for word in short):
            return True
    # same, ignoring spaces and allowing one small typo: "DEMOMICROSYSTEMS" against "DEMOMICOSYSTEMSINDIALTD"
    ga, gb = "".join(wa), "".join(wb)
    gs, gl = (ga, gb) if len(ga) <= len(gb) else (gb, ga)
    if len(gs) < 8 or len(gl) - len(gs) < 3:
        return False
    return SequenceMatcher(None, gs, gl[: len(gs) + 1], autojunk=False).ratio() >= 0.88


def name_relation(a: str, b: str) -> Relation:
    if same_as_written(a, b):
        return Relation("IDENTICAL")
    diffs = describe_difference(a, b)
    if canonical_name(a) == canonical_name(b) or _glue(a) == _glue(b):
        return Relation("FORMAT_ONLY", diffs)
    if SequenceMatcher(None, _glue(a), _glue(b), autojunk=False).ratio() >= SIMILAR_RATIO:
        return Relation("TYPO", diffs)
    if _is_shortened(a, b):
        return Relation("SHORTENED", diffs)           # one name is the other with words left off
    return Relation("DIFFERENT", diffs)


# ======================= addresses =======================
_ADDRESS_LABELS = {"ADD", "ADDR", "ADDRESS"}


def _address_words(text: str) -> list[str]:
    words = raw_words(text)
    while words and words[0] in _ADDRESS_LABELS:
        words = words[1:]                       # a label like "ADD:" in front of the address is not part of it
    return words


def address_relation(a: str, b: str) -> Relation:
    ta, tb = _address_words(a), _address_words(b)
    if ta == tb:
        return Relation("IDENTICAL")            # only capitals, punctuation or spacing differ: nobody cares for an address
    diffs = describe_difference(a, b)
    alpha_a = [w for w in ta if not any(c.isdigit() for c in w)]
    alpha_b = [w for w in tb if not any(c.isdigit() for c in w)]
    if alpha_a == alpha_b:
        return Relation("DIGITS_ONLY", diffs)           # e.g. street number 36 versus 38
    if len(alpha_a) == len(alpha_b) and all(
            x == y or SequenceMatcher(None, x, y).ratio() >= SIMILAR_RATIO for x, y in zip(alpha_a, alpha_b)):
        return Relation("TYPO", diffs)
    short, long_ = (set(ta), set(tb)) if len(set(ta)) <= len(set(tb)) else (set(tb), set(ta))
    matched = sum(1 for t in short if t in long_ or (len(t) > 3 and any(
        len(u) > 3 and SequenceMatcher(None, t, u).ratio() >= SIMILAR_RATIO for u in long_)))
    if len(short) >= 4 and matched / len(short) >= 0.8:
        return Relation("SHORTENED", diffs)             # the same address with more or less detail (and maybe a typo)
    return Relation("DIFFERENT", diffs)


# ======================= dates =======================
_MONTHS = {m: i for i, names in enumerate(
    ["JAN JANUARY", "FEB FEBRUARY", "MAR MARCH", "APR APRIL", "MAY", "JUN JUNE", "JUL JULY", "AUG AUGUST",
     "SEP SEPT SEPTEMBER", "OCT OCTOBER", "NOV NOVEMBER", "DEC DECEMBER"], start=1) for m in names.split()}


@dataclass(frozen=True)
class ParsedDate:
    value: dt.date
    text: str
    ambiguous: bool = False                  # numeric day/month that could be read either way
    alternative: Optional[dt.date] = None    # the other reading, when ambiguous


def _date(y: int, m: int, d: int) -> Optional[dt.date]:
    try:
        return dt.date(y, m, d)
    except ValueError:
        return None


def _year(text: str) -> int:
    n = int(text)
    return n if len(text) == 4 else 2000 + n


def parse_date(text: str, *, yymmdd: bool = False) -> Optional[ParsedDate]:
    """Read a date exactly as written. Numeric dates are read day-first and flagged when month-first is possible."""
    raw = (text or "").strip()
    s = re.sub(r"(?<=\d)(st|nd|rd|th)\b", "", raw, flags=re.IGNORECASE)
    if yymmdd and re.fullmatch(r"\d{6}", s):
        d = _date(2000 + int(s[:2]), int(s[2:4]), int(s[4:]))
        return ParsedDate(d, raw) if d else None
    m = re.search(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", s)
    if m:
        d = _date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        return ParsedDate(d, raw) if d else None
    m = re.search(r"(\d{1,2})\W{0,4}([A-Za-z]{3,9})\W{0,4}(\d{2,4})", s)          # 19.NOV.2026, 4, Nov, 2026
    if m and m.group(2).upper() in _MONTHS:
        d = _date(_year(m.group(3)), _MONTHS[m.group(2).upper()], int(m.group(1)))
        return ParsedDate(d, raw) if d else None
    m = re.search(r"([A-Za-z]{3,9})\W{0,4}(\d{1,2})\W{1,4}(\d{4})", s)             # Nov 19, 2026
    if m and m.group(1).upper() in _MONTHS:
        d = _date(int(m.group(3)), _MONTHS[m.group(1).upper()], int(m.group(2)))
        return ParsedDate(d, raw) if d else None
    m = re.search(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})", s)
    if m:
        a, b, y = int(m.group(1)), int(m.group(2)), _year(m.group(3))
        day_first, month_first = _date(y, b, a), _date(y, a, b)
        if day_first and month_first and day_first != month_first:
            return ParsedDate(day_first, raw, True, month_first)
        d = day_first or month_first
        return ParsedDate(d, raw) if d else None
    return None


def dates_equal(a: ParsedDate, b: ParsedDate) -> tuple[bool, str]:
    if a.value == b.value:
        return True, ("date written in a way that could be read two ways" if a.ambiguous or b.ambiguous else "")
    if (a.ambiguous and a.alternative == b.value) or (b.ambiguous and b.alternative == a.value):
        return True, "equal only if the day and month are swapped in one of them: please confirm the format"
    return False, ""


# ======================= weights and volumes =======================
@dataclass(frozen=True)
class Quantity:
    value: Fraction            # in kg or m3
    text: str
    unit_stated: bool
    decimals_shown: int


_KG = {"KG": 1, "KGS": 1, "KGM": 1, "KILOGRAM": 1, "KILOGRAMS": 1, "K": 1}
_OTHER_WEIGHT = {"G": Fraction(1, 1000), "GM": Fraction(1, 1000), "GMS": Fraction(1, 1000),
                 "T": 1000, "MT": 1000, "TON": 1000, "TONS": 1000, "TONNE": 1000, "TONNES": 1000,
                 "LB": Fraction(45359237, 100000000), "LBS": Fraction(45359237, 100000000)}


def parse_weight_kg(text: str) -> Optional[Quantity]:
    n = parse_number(text)
    if n is None:
        return None
    after = re.sub(r"[^A-Za-z]+", " ", (text or "")[(text or "").find(n.text) + len(n.text):]).split()
    unit = after[0].upper() if after else ""
    factor = _KG.get(unit) or _OTHER_WEIGHT.get(unit)
    return Quantity(n.value * (factor if factor else 1), text, bool(factor), n.decimals_shown)


def parse_volume_m3(text: str) -> Optional[Quantity]:
    n = parse_number(text)
    if n is None:
        return None
    tail = (text or "")[(text or "").find(n.text) + len(n.text):].upper().replace("³", "3").replace(" ", "")
    if tail.startswith(("CM3", "CC", "CUBICCENTIMET")):
        return Quantity(n.value / 1_000_000, text, True, n.decimals_shown)
    if tail.startswith(("CBM", "M3", "CUM", "CUBICMET")):
        return Quantity(n.value, text, True, n.decimals_shown)
    return Quantity(n.value, text, False, n.decimals_shown)


# ======================= amount in words =======================
_UNITS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen".split())}
_TENS = {w: 10 * i for i, w in enumerate("_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()) if w != "_"}
_SCALES = {"thousand": 1_000, "lakh": 100_000, "lakhs": 100_000, "lac": 100_000, "lacs": 100_000,
           "crore": 10_000_000, "crores": 10_000_000, "million": 1_000_000, "billion": 1_000_000_000}
_IGNORE = {"say", "and", "only", "euro", "euros", "rupee", "rupees", "dollar", "dollars", "usd", "eur", "inr", "rs", "us",
           "of", "the", "total", "amount", "in", "words", "indian", "cents", "paise"}
_VOCAB = list(_UNITS) + list(_TENS) + list(_SCALES) + ["hundred"] + list(_IGNORE)


_MINOR = {"cent", "cents", "paisa", "paise"}
_VOCAB = _VOCAB + sorted(_MINOR)


@dataclass(frozen=True)
class WordsResult:
    value: Fraction                              # the whole amount, plus the part in cents or paise as hundredths
    typos: tuple[tuple[str, str], ...] = ()      # (as written, what it was read as)


def _number_of(words: list[str]) -> tuple[int, bool]:
    """'thirteen thousand five hundred ninety nine' -> 13599. Returns (value, whether any number word was seen)."""
    total = current = 0
    seen = False
    for w in words:
        if w in _IGNORE:
            continue
        seen = True
        if w in _UNITS:
            current += _UNITS[w]
        elif w in _TENS:
            current += _TENS[w]
        elif w == "hundred":
            current = (current or 1) * 100
        else:
            total += (current or 1) * _SCALES[w]
            current = 0
    return total + current, seen


def words_to_number(text: str) -> Optional[WordsResult]:
    """'Seven lakhs sixty nine thousand six hndred and thirty seven only' -> 769637, noting 'hndred'.
    'Thirteen thousand five hundred ninety nine and fifty cents only' -> 13599.50: the number just before 'cents' or
    'paise' is the minor part (hundredths), never added to the whole amount."""
    typos: list[tuple[str, str]] = []
    words: list[str] = []
    for word in re.findall(r"[A-Za-z]+", text or ""):
        w = word.lower()
        if w not in _VOCAB:
            close = get_close_matches(w, _VOCAB, n=1, cutoff=0.8)
            if not close:
                return None
            typos.append((word, close[0]))
            w = close[0]
        words.append(w)
    minor_at = next((i for i, w in enumerate(words) if w in _MINOR), None)
    if minor_at is None:
        value, seen = _number_of(words)
        return WordsResult(Fraction(value), tuple(typos)) if seen else None
    start = minor_at                                   # walk back over the number words that belong to the cents
    while start > 0 and (words[start - 1] in _UNITS or words[start - 1] in _TENS or words[start - 1] == "hundred"):
        start -= 1
    cents, got_cents = _number_of(words[start:minor_at])
    whole, got_whole = _number_of(words[:start] + [w for w in words[minor_at + 1:] if w not in _MINOR])
    if not (got_whole or got_cents):
        return None
    return WordsResult(Fraction(whole) + Fraction(cents, 100), tuple(typos))
