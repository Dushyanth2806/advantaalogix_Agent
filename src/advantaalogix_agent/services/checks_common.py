"""Shared helpers for the checks. Pure functions over DocData; no database, no Claude."""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from fractions import Fraction
from typing import Optional

from ..core.settings import Settings
from .docdata import DocData, DocField
from .exact import ParsedNumber, parse_number
from .findings import Observation
from .rules import Rules


@dataclass
class Ctx:
    docs: list[DocData]
    rules: Rules
    settings: Settings

    def of_type(self, *types: str) -> list[DocData]:
        return [d for d in self.docs if d.doc_type in types]

    def label(self, doc: DocData) -> str:
        return self.rules.label(doc.doc_type)

    def issuer(self, doc: DocData) -> str:
        return self.rules.issuer(doc.doc_type)


def ident(doc: DocData) -> str:
    """Stable identity of a document across versions: its type and its own number."""
    return f"{doc.doc_type}:{doc.doc_key or ''}"


def obs(doc: DocData, f: DocField) -> Observation:
    return Observation(doc.filename, doc.doc_type, f.page, f.name, f.value, f.snippet, doc.version_no)


def usable(doc: DocData, name: str) -> list[DocField]:
    """Values that can be used in a check: present, and not an uncertain scan reading."""
    return [f for f in doc.all(name) if not f.uncertain]


def number(f: DocField) -> Optional[ParsedNumber]:
    return parse_number(f.value)


def row_text(row: dict) -> str:
    """A table row in words, as written: used as the 'value' of a line-item observation."""
    parts = [f"{label} {row[key]}" for key, label in (("part_number", "part"), ("description", ""), ("quantity", "quantity"),
                                                   ("unit_price", "price"), ("amount", "amount")) if row.get(key)]
    return ", ".join(p.strip() for p in parts) or (row.get("snippet") or "")[:120]


def fmt_date(d: dt.date) -> str:
    return d.strftime("%d-%b-%Y")


def to_cm(value: Fraction, unit: Optional[str]) -> Optional[Fraction]:
    """A length in centimetres. Unit not stated: centimetres is assumed ONLY if the caller says so (None here)."""
    u = (unit or "").strip().lower().rstrip(".")
    if u in ("cm", "centimetre", "centimetres", "centimeter", "centimeters"):
        return value
    if u in ("mm", "millimetre", "millimetres"):
        return value / 10
    if u in ("m", "metre", "metres", "meter", "meters"):
        return value * 100
    return None


def severity_max(*items):
    from .findings import SEVERITY_ORDER
    return min(items, key=lambda s: SEVERITY_ORDER[s])
