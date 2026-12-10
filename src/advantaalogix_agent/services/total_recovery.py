"""When Claude's reading of an invoice or purchase order has no total, look for a clearly labelled total row in the
page text itself (owner request 2026-12-08: do not report "no invoice total" when the document has one).

This copies, it does not calculate: the value and the line are taken from the document text. Only rows labelled
"TOTAL AMOUNT", "GRAND TOTAL", "INVOICE TOTAL", "TOTAL INVOICE VALUE" or "TOTAL VALUE" count (a plain "TOTAL" row is
usually a column total of quantity or weight). If the page text gives two different totals, nothing is added."""
from __future__ import annotations

import re
from typing import Optional

from ..documents.types import DocumentText
from .docdata import DocData, DocField
from .exact import parse_number

_LABEL = re.compile(r"^\s*(?:grand\s+total|(?:invoice|po|purchase\s+order)\s+total|total\s+(?:amount|value|invoice\s+value|invoice\s+amount))\b[^\d\n]*",
                    re.I)
_NUMBER = re.compile(r"-?\d[\d,]*(?:\.\d+)?")
_TOTAL_FIELD = {"COMMERCIAL_INVOICE": "INVOICE_TOTAL", "PURCHASE_ORDER": "PO_TOTAL"}


def recover_total(data: DocData, doc: DocumentText) -> Optional[DocField]:
    name = _TOTAL_FIELD.get(data.doc_type)
    if name is None or any(f.name == name for f in data.fields):
        return None
    found: list[tuple[str, int, str]] = []
    for page in doc.pages:
        if not page.readable:
            continue
        for line in page.text.split("\n"):
            m = _LABEL.match(line)
            if not m:
                continue
            nums = _NUMBER.findall(line[m.end():]) or _NUMBER.findall(line)
            if nums and parse_number(nums[-1]) is not None:
                found.append((nums[-1], page.page, line.strip()))
    if not found or len({parse_number(v).value for v, _, _ in found}) != 1:
        return None
    value, page_no, line = found[0]
    return DocField(name=name, value=value, page=page_no, snippet=line[:300], confidence=1.0)
