"""Check every TOTAL in the tables of the documents by adding the column above it (owner request 2026-12-08:
"whenever you see the total amount or something related to total which has numbers, calculate them").

It reads the table layout of the text itself (a heading row, the data rows, a row that starts with "total"), so it
needs no Claude call and is not tied to any one document layout. Sums are exact (never rounded) and confirmed by a
second arithmetic engine (calc_confirm._sum). A total that equals the sum of a column is CONFIRMED; one that equals
it apart from the document's own rounding is ROUNDED; a total that matches no column is a real mismatch only when
the table's own heading says which column it is (for example "TOTAL AMOUNT" over an "Amount" column). Otherwise it
is reported as "could not confirm", never as an error. Summary lines such as "Quantity: 16 CTNs" or "CBM: 1.05 CBM"
are checked against the same column sums."""
from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction
from typing import Optional

from ..documents.types import DocumentText
from .calc_confirm import CONFIRMED, DIFFERENT, ROUNDED, UNCONFIRMED, Confirmation, _fx, _sum
from .exact import compare_printed, parse_number

_CELL_SPLIT = re.compile(r"\s\|\s|\t| {2,}")
_PURE_NUMBER = re.compile(r"^-?\d[\d,]*(?:\.\d+)?$|^-?\.\d+$")
_TOTAL_ROW = re.compile(r"^\s*(?:grand\s+)?total\b", re.I)
_SUMMARY = re.compile(r"^\s*([A-Za-z][A-Za-z/.\- ]{1,30}?)\s*[:：]\s*(-?\d[\d,]*(?:\.\d+)?)\s*([A-Za-z³]{0,6})\s*$")
_SUMMARY_WORDS = ("total", "quantity", "qty", "weight", "wt", "cbm", "volume", "packages", "cartons", "ctns", "pcs", "amount")
MAX_SHOWN = 6


@dataclass
class _Column:
    header: str
    values: list[Fraction]
    texts: list[str]
    total: Optional[Fraction] = None


def _cells(line: str) -> list[str]:
    return [c.strip() for c in _CELL_SPLIT.split(line.strip()) if c.strip()]


def _is_number(cell: str) -> bool:
    return bool(_PURE_NUMBER.match(cell.replace(" ", "")))


def _num(cell: str) -> Optional[Fraction]:
    p = parse_number(cell)
    return p.value if p is not None else None


def _float_noise(token: str) -> bool:
    """1.0452450000000002 is a spreadsheet's binary-float artefact, not a figure anyone typed."""
    return "." in token and len(token.split(".")[1]) >= 12


def _judge(token: str, exact: Fraction) -> str:
    if _float_noise(token):
        value = _num(token)
        return CONFIRMED if value is not None and abs(value - exact) < Fraction(1, 10 ** 9) else DIFFERENT
    verdict = compare_printed(token, exact)
    return {"EXACT": CONFIRMED, "ROUNDED": ROUNDED}.get(verdict, DIFFERENT)


def _tables(text: str) -> list[tuple[list[str], list[list[str]], list[str]]]:
    """(heading cells, data rows, total row cells) for each table that has all three."""
    lines = text.split("\n")
    out = []
    i = 0
    while i < len(lines):
        head = _cells(lines[i])
        if len(head) >= 3 and sum(1 for c in head if not _is_number(c)) >= max(2, len(head) - 1) and i + 1 < len(lines):
            rows: list[list[str]] = []
            j = i + 1
            while j < len(lines):
                row = _cells(lines[j])
                if _TOTAL_ROW.match(lines[j]):
                    break
                if len(row) == len(head) and sum(1 for c in row if _is_number(c)) >= 2:
                    rows.append(row)
                    j += 1
                    continue
                rows = []
                break
            else:
                j = len(lines)
            if rows and j < len(lines) and _TOTAL_ROW.match(lines[j]):
                out.append((head, rows, _cells(lines[j])))
                i = j
        i += 1
    return out


def _columns(head: list[str], rows: list[list[str]]) -> list[_Column]:
    cols = []
    for k, name in enumerate(head):
        cells = [r[k] for r in rows]
        if all(_is_number(c) for c in cells):
            cols.append(_Column(name, [_num(c) for c in cells], cells))
    return cols


def _working(col: _Column, total: Fraction) -> str:
    shown = " + ".join(_fx(v) for v in col.values[:MAX_SHOWN]) + (" + ..." if len(col.values) > MAX_SHOWN else "")
    return f'"{col.header}": {shown} = {_fx(total)}'


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{4,}", text.lower())}


def _check_table(label: str, head, rows, total_cells) -> tuple[list[Confirmation], list[_Column]]:
    cols = _columns(head, rows)
    sums = []
    for c in cols:
        s = _sum(c.values)
        sums.append(s)
    out: list[Confirmation] = []
    label_words = _words(total_cells[0])
    for cell in total_cells[1:]:
        if not _is_number(cell):
            continue
        value = _num(cell)
        if value is None or value == 0:
            continue
        best: Optional[tuple[str, _Column, Fraction]] = None
        for c, s in zip(cols, sums):
            if s is None:
                continue
            verdict = _judge(cell, s)
            if verdict != DIFFERENT and (best is None or (best[0] == ROUNDED and verdict == CONFIRMED)):
                best = (verdict, c, s)
        if best:
            verdict, c, s = best
            note = ["the document's figure is shown with fewer or extra digits"] if verdict == ROUNDED or _float_noise(cell) else []
            out.append(Confirmation(f'{label}: the total {cell} is the sum of the "{c.header}" column', verdict,
                                    [_working(c, s), f"the document shows {cell}"] + note))
            c.total = s
            continue
        named = [(c, s) for c, s in zip(cols, sums) if s is not None and label_words & _words(c.header)]
        if len(named) == 1:
            c, s = named[0]
            out.append(Confirmation(f'{label}: the total {cell} does not equal the sum of the "{c.header}" column', DIFFERENT,
                                    [_working(c, s), f"the document shows {cell}"]))
        else:
            out.append(Confirmation(f"{label}: the total {cell} does not equal the sum of any single column",
                                    UNCONFIRMED, ["I could not tell which column it belongs to, so this is not called an error"]))
    return out, cols


def confirm_table_totals(docs: list[DocumentText]) -> list[Confirmation]:
    out: list[Confirmation] = []
    for doc in docs:
        for page in doc.pages:
            if not page.readable or not page.text.strip():
                continue
            label = f"{doc.filename}" + (f" (sheet {page.label})" if page.label else f" (page {page.page})")
            all_cols: list[_Column] = []
            for head, rows, total_cells in _tables(page.text):
                items, cols = _check_table(label, head, rows, total_cells)
                out += items
                all_cols += cols
            out += _summary_lines(label, page.text, all_cols)
    return out


def _summary_lines(label: str, text: str, cols: list[_Column]) -> list[Confirmation]:
    out: list[Confirmation] = []
    sums = [(c, _sum(c.values)) for c in cols]
    for line in text.split("\n"):
        m = _SUMMARY.match(line)
        if not m or not any(w in m.group(1).lower() for w in _SUMMARY_WORDS):
            continue
        token, unit = m.group(2), m.group(3)
        if not sums:
            continue
        hit = None
        for c, s in sums:
            if s is None:
                continue
            verdict = _judge(token, s)
            if verdict != DIFFERENT and (hit is None or (hit[0] == ROUNDED and verdict == CONFIRMED)):
                hit = (verdict, c, s)
        if hit:
            verdict, c, s = hit
            out.append(Confirmation(f'{label}: "{line.strip()}" is the sum of the "{c.header}" column', verdict,
                                    [_working(c, s), f"the document shows {token}"]))
        else:
            out.append(Confirmation(f'{label}: "{line.strip()}" does not equal the sum of any column in the table above it',
                                    UNCONFIRMED, ["I could not tell which column it belongs to, so this is not called an error"]))
    return out
