"""Hallucination guard: a value Claude returns must literally appear in the source text.

Matching ignores case, spacing and punctuation differences ("074 0572 0783" = "07405720783") but never
accepts a value that is not there. A number the OCR was unsure about is never accepted as verified.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Iterable

from ..documents.types import Page

_NUMBER = re.compile(r"\d[\d.,/\-]*\d|\d")


def _norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _alnum(text: str) -> str:
    return re.sub(r"[\W_]+", "", _norm(text))


_MAX_PATTERN_CHARS = 80


def _pattern(value: str) -> re.Pattern[str] | None:
    """The value's letters and digits in order, with any spacing or punctuation allowed between them,
    and NOT touching other letters or digits on either side ("16" is not found inside "1678")."""
    chars = _alnum(value)
    if not chars:
        return None
    body = r"[\W_]*".join(re.escape(c) for c in chars)
    # also not the tail or head of a longer NUMBER: "654.00" is not in "1,654.00", "16" is not in "16.5"
    return re.compile(rf"(?<![^\W_])(?<!\d[,.]){body}(?![^\W_])(?![,.]\d)")


def literal_in_source(value: str, texts: Iterable[str]) -> bool:
    value = (value or "").strip()
    if not value:
        return False
    n_value = _norm(value)
    if not _alnum(value):                       # a symbol such as a currency sign: match it as written
        return any(n_value in _norm(t) for t in texts)
    pattern = _pattern(value) if len(_alnum(value)) <= _MAX_PATTERN_CHARS else None
    if pattern is None and len(_alnum(value)) <= _MAX_PATTERN_CHARS:
        return False
    for text in texts:
        n_text = _norm(text)
        if pattern is not None:
            if pattern.search(n_text):
                return True
        elif n_value in n_text:          # very long value: plain substring
            return True
    return False


def find_snippet(value: str, text: str, limit: int = 220) -> str:
    """The line of the source that contains the value, copied from the source itself (never written by Claude)."""
    pattern = _pattern(value) if len(_alnum(value)) <= _MAX_PATTERN_CHARS else None
    for line in (text or "").splitlines():
        if pattern is not None and pattern.search(_norm(line)):
            return " ".join(line.split())[:limit]
        if pattern is None and _norm(value) in _norm(line):
            return " ".join(line.split())[:limit]
    return ""


_TOKEN = re.compile(r"[0-9]+(?:[.,][0-9]+)*|[^\W\d_]+")


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall(_norm(text))


def loose_in_source(value: str, text: str, slack: int = 6) -> bool:
    """Every number and word of the value is in the text, in the same order, within a short span. This accepts
    "36,910.000 KGS" where the page has the number and the unit a few words apart, and still rejects any value
    containing a number or word that is not on the page."""
    wanted = _tokens(value)
    if not wanted:
        return False
    have = _tokens(text)
    limit = len(wanted) + slack
    for start, token in enumerate(have):
        if token != wanted[0]:
            continue
        j = 1
        for k in range(start + 1, min(len(have), start + limit)):
            if j < len(wanted) and have[k] == wanted[j]:
                j += 1
        if j == len(wanted):
            return True
    # Table layouts put a unit or a word far from its number. Accept only when EVERY token is on the page and the
    # value is anchored on a real number (3 or more characters, so never a bare '1' or '12') or is a long description.
    have_set = set(have)
    if not all(t in have_set for t in wanted):
        return False
    numeric = [t for t in wanted if t[0].isdigit()]
    if any(len(t) < 3 for t in numeric) and len(wanted) < 5:
        return False
    return any(len(t) >= 3 for t in numeric) or len(wanted) >= 5


@dataclass(frozen=True)
class GuardResult:
    ok: bool
    reason: str = ""     # "", "not_in_source", "uncertain_ocr"


def check_value(value: str, pages: list[Page]) -> GuardResult:
    """ok only if the value is literally on at least one page and not an uncertain OCR reading."""
    found = [p for p in pages if p.readable and (literal_in_source(value, [p.text]) or loose_in_source(value, p.text))]
    if not found:
        return GuardResult(False, "not_in_source")
    tokens = {m.group(0).replace(",", "") for m in _NUMBER.finditer(value)}
    if tokens and all(tokens & set(p.uncertain_numbers) for p in found):
        return GuardResult(False, "uncertain_ocr")
    return GuardResult(True)
