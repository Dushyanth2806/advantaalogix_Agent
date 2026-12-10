"""A quantity that was taken from the description instead of the quantity column.

Claude copies the cells of each table row. When the description itself ends in a number ("... oil filter each 10 no") and
the real quantity follows it ("... each 10 no 30 $6.00 $180"), Claude can copy the 10 as the quantity. The guard accepts
it because "10" is written on the page. This step looks at the row as it is written: the quantity is the number that
stands immediately before the unit price. If the copied quantity is a number from inside the description and the number
right before the price is different, the quantity is read from that position instead, and a READING NOTE says so.

It is decided by POSITION only, never by whether the arithmetic then works, so a wrong amount is still found by the
arithmetic checks. It never touches a row unless all of these hold, and the document itself is never changed."""
from __future__ import annotations

import re
from typing import Optional

from ..documents.types import Page
from .exact import parse_number

NOTE_PREFIX = "READING NOTE: "
_PLAIN_NUMBER = re.compile(r"^\d[\d,]*(?:\.\d+)?$")
_QTY_WORD = re.compile(r"\b(?:qty|quantity|qnty|pcs)\b", re.I)
_PRICE_WORD = re.compile(r"\b(?:price|rate)\b", re.I)


def _value(token: str):
    n = parse_number(token)
    return n.value if n is not None else None


def _header_puts_quantity_first(text: str) -> Optional[bool]:
    """True/False from the table's own heading line when it has both words, None when there is no such line."""
    for line in text.splitlines():
        q, p = _QTY_WORD.search(line), _PRICE_WORD.search(line)
        if q and p:
            return q.start() < p.start()
    return None


def fix_quantity_columns(rows: list[dict], pages: dict[int, Page]) -> list[str]:
    """Correct rows in place; returns one READING NOTE per corrected row."""
    notes: list[str] = []
    for n, row in enumerate(rows, start=1):
        qty, price, amount = (row.get(k) or "" for k in ("quantity", "unit_price", "amount"))
        page = pages.get(int(row.get("page") or 1))
        if not (qty and price and amount) or page is None or not page.readable:
            continue
        qv, pv, av = _value(qty), _value(price), _value(amount)
        if qv is None or pv is None or av is None:
            continue
        if _header_puts_quantity_first(page.text) is False:             # "Price ... Quantity": the position rule does not apply
            continue
        for line in page.text.splitlines():
            tokens = line.split()
            hit = next((i for i, t in enumerate(tokens) if i > 0 and _value(t) == pv
                        and any(_value(a) == av for a in tokens[i + 1:])), None)
            if hit is None:
                continue
            before = tokens[hit - 1]
            if not _PLAIN_NUMBER.match(before) or _value(before) == qv:
                break                                                   # already right, or the cell before the price is not a number
            if not any(_PLAIN_NUMBER.match(t) and _value(t) == qv for t in tokens[: hit - 1]):
                break                                                   # the copied quantity is not a number from inside the description
            line_no = (row.get("line_no") or str(n)).strip() if isinstance(row.get("line_no"), str) else str(n)
            notes.append(f"{NOTE_PREFIX}line {line_no}: the quantity is {before} (the number just before the unit price on that line). "
                         f"{qty} is written inside the description, so it was not used as the quantity.")
            row["quantity"] = before
            break
    return notes
