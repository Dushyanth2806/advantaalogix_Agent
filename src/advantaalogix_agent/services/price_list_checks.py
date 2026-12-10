"""Checks for a price list (owner request 2026-12-08: "Verify the price list").

Three generic checks, found from the table's own column headings, never from a fixed layout or value:
1. Group subtotals: a row that holds only numbers (a subtotal) must equal the sum of the item rows above it since the
   previous subtotal, for every numeric column that has one (quantity, maximum price, standard price ...).
2. Standard price must not be higher than the maximum price on any line.
3. HSN codes must have 4 to 8 digits, and one HSN code must not carry two different GST rates.

All sums are exact (fractions) and are never rounded. A figure that cannot be read with certainty is reported as "could
not confirm", never as an error. The table is read with pdfplumber (PDF text layer) or openpyxl (Excel)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Optional

from ..core.identifiers import check_hsn
from .exact import format_exact

MAX_LISTED = 8
MIN_ITEM_ROWS = 3

_ROLE_PATTERNS = [
    ("HSN", re.compile(r"\b(?:hsn|sac)\b", re.I)),
    ("GST", re.compile(r"\b(?:gst|igst|vat|tax\s*rate)\b", re.I)),
    ("QTY", re.compile(r"\b(?:qty|quantity|qnty|nos|units?)\b", re.I)),
    ("MAX", re.compile(r"\b(?:max|maximum|mrp|list\s*price|retail)\b", re.I)),
    ("STD", re.compile(r"\b(?:standard|std|net\s*price|dealer|selling)\b", re.I)),
]
_NUMERIC_ROLES = ("QTY", "MAX", "STD")


@dataclass
class RawTable:
    label: str                       # file name and page or sheet
    rows: list[list[str]]


@dataclass
class Row:
    cells: list[str]
    where: str                       # a short phrase to find the row again

    def cell(self, i: Optional[int]) -> str:
        return self.cells[i] if i is not None and i < len(self.cells) else ""


@dataclass
class PriceListResult:
    file: str
    item_rows: int = 0
    subtotals_checked: int = 0
    subtotal_problems: list[str] = field(default_factory=list)
    subtotal_rounded: list[str] = field(default_factory=list)
    subtotal_unconfirmed: int = 0
    pairs_checked: int = 0
    price_problems: list[str] = field(default_factory=list)
    hsn_checked: int = 0
    hsn_problems: list[str] = field(default_factory=list)
    gst_problems: list[str] = field(default_factory=list)
    has_max_std: bool = False
    has_hsn: bool = False


def _show(cell: str) -> str:
    return re.sub(r"\s+", "", cell or "")


def _num(cell: str) -> Optional[Fraction]:
    """A number written with Indian or Western grouping and stray spaces ('1 ,55,127'). Ambiguous ones give None."""
    s = _show(cell)
    if re.search(r",\d{1,2}$", s) and "." not in s:         # '12,50' may be a decimal comma: not guessed
        return None
    s = s.replace(",", "")
    return Fraction(s) if re.fullmatch(r"-?\d+(?:\.\d+)?", s) else None


def _fx(v: Fraction, like: str = "") -> str:
    """Exact text, grouped the way the document groups its own numbers (lakh style when it uses it)."""
    if v.denominator == 1 and re.search(r",\d{2},", _show(like)):
        digits = str(abs(v.numerator))
        head, tail = digits[:-3], digits[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        text = ",".join(groups + [tail]) if len(digits) > 3 else digits
        return ("-" if v < 0 else "") + text
    return format_exact(v, min_decimals=0)


def _roles(header: list[str]) -> dict[str, int]:
    found: dict[str, int] = {}
    for i, text in enumerate(header):
        for role, pattern in _ROLE_PATTERNS:
            if role not in found and pattern.search(text or ""):
                found[role] = i
                break
    return found


def _is_header(roles: dict[str, int]) -> bool:
    return ("MAX" in roles or "STD" in roles) and len(roles) >= 2


def _sum(values: list[Fraction]) -> Fraction:
    return sum(values, Fraction(0))


def check_table(tables: list[RawTable], file: str) -> PriceListResult:
    res = PriceListResult(file=file)
    roles: dict[str, int] = {}
    width = 0
    hsn_gst: dict[str, dict[str, str]] = {}
    for table in tables:
        group: list[Row] = []
        for raw in table.rows:
            cells = [(c or "").strip() for c in raw]
            found = _roles(cells)
            if _is_header(found):
                roles, width, group = found, len(cells), []
                continue
            if not roles or len(cells) != width or not any(cells):
                continue
            numeric_idx = [roles[r] for r in _NUMERIC_ROLES if r in roles]
            label_cells = [c for i, c in enumerate(cells) if i not in numeric_idx and i != roles.get("GST") and c]
            has_numbers = any(_num(cells[i]) is not None for i in numeric_idx)
            if not has_numbers:
                continue
            desc = next((c for c in reversed(cells) if c and _num(c) is None), "")
            row = Row(cells, f'"{desc[:40]}" ({table.label})' if desc else table.label)
            if not label_cells:
                _check_subtotal(res, roles, group, row)
                group = []
                continue
            group.append(row)
            res.item_rows += 1
            _check_price_pair(res, roles, row)
            _check_hsn_row(res, roles, row, hsn_gst)
    for hsn, rates in hsn_gst.items():
        if len({v for v in rates.values()}) > 1:
            res.gst_problems.append(f"HSN {hsn} has more than one GST rate: " +
                                    ", ".join(sorted({f'{r}%' for r in rates.values()})))
    return res


def _check_subtotal(res: PriceListResult, roles: dict[str, int], group: list[Row], sub: Row) -> None:
    if not group:
        return
    for role in _NUMERIC_ROLES:
        i = roles.get(role)
        if i is None:
            continue
        printed = _num(sub.cell(i))
        if printed is None:
            if _show(sub.cell(i)):
                res.subtotal_unconfirmed += 1
            continue
        values = [_num(r.cell(i)) for r in group]
        if any(v is None for v in values):
            res.subtotal_unconfirmed += 1
            continue
        exact = _sum([v for v in values if v is not None])
        res.subtotals_checked += 1
        if exact != printed:
            decimals = max((len(_show(c).split(".")[1]) if "." in _show(c) else 0) for c in [sub.cell(i)] + [r.cell(i) for r in group])
            tolerance = Fraction(len(group), 2 * 10 ** decimals)          # each printed price may be rounded by half a unit
            shown = " + ".join(_show(r.cell(i)) for r in group[:6]) + (" + ..." if len(group) > 6 else "")
            diff = printed - exact
            word = "higher" if diff > 0 else "lower"
            name = {"QTY": "quantity", "MAX": "maximum price", "STD": "standard price"}[role]
            text = (f"The {name} subtotal after {group[-1].where}: {shown} = {_fx(exact, sub.cell(i))}, but the document "
                    f"shows {_show(sub.cell(i))} ({_fx(abs(diff), sub.cell(i))} {word}).")
            (res.subtotal_rounded if abs(diff) <= tolerance else res.subtotal_problems).append(text)


def _check_price_pair(res: PriceListResult, roles: dict[str, int], row: Row) -> None:
    if "MAX" not in roles or "STD" not in roles:
        return
    res.has_max_std = True
    high, low = _num(row.cell(roles["MAX"])), _num(row.cell(roles["STD"]))
    if high is None or low is None:
        return
    res.pairs_checked += 1
    if low > high:
        res.price_problems.append(f"{row.where}: standard price {_show(row.cell(roles['STD']))} is higher than the "
                                  f"maximum price {_show(row.cell(roles['MAX']))}.")


def _check_hsn_row(res: PriceListResult, roles: dict[str, int], row: Row, hsn_gst: dict[str, dict[str, str]]) -> None:
    if "HSN" not in roles:
        return
    res.has_hsn = True
    raw = row.cell(roles["HSN"])
    if not raw:
        return
    res.hsn_checked += 1
    check = check_hsn(raw)
    if not check.valid:
        res.hsn_problems.append(f"{row.where}: HSN {raw} - {check.reason}.")
        return
    rate = row.cell(roles.get("GST"))
    if rate:
        hsn_gst.setdefault(check.value, {})[row.where] = _show(rate).rstrip("%")


def _listed(problems: list[str]) -> list[str]:
    out = [f"    - {p}" for p in problems[:MAX_LISTED]]
    if len(problems) > MAX_LISTED:
        out.append(f"    - ... and {len(problems) - MAX_LISTED} more.")
    return out


def result_lines(res: PriceListResult) -> list[str]:
    if res.item_rows < MIN_ITEM_ROWS:
        return []
    out = [f"{res.file}:"]
    if res.subtotals_checked or res.subtotal_unconfirmed:
        rounded, bad = len(res.subtotal_rounded), len(res.subtotal_problems)
        good = res.subtotals_checked - rounded - bad
        line = f"  Group subtotals: {good} of {res.subtotals_checked} add up exactly."
        if rounded:
            line += (f" {rounded} differ by no more than the rounding of the printed prices can explain (usually normal - "
                     "please confirm; the document rounds its figures).")
        if bad:
            line += f" {bad} do not add up."
        if res.subtotal_unconfirmed:
            line += f" {res.subtotal_unconfirmed} could not be confirmed (a figure was not clearly readable)."
        out.append(line)
        out += _listed(res.subtotal_problems)
        if res.subtotal_rounded:
            out.append("  Examples of the rounding differences (usually normal - please confirm):")
            out += [f"    - {p}" for p in res.subtotal_rounded[:3]]
    if res.has_max_std:
        bad = len(res.price_problems)
        out.append(f"  Standard price not higher than maximum price: "
                   + (f"all {res.pairs_checked} lines are correct." if not bad else
                      f"{res.pairs_checked - bad} of {res.pairs_checked} lines are correct."))
        out += _listed(res.price_problems)
    if res.has_hsn:
        bad = len(res.hsn_problems)
        out.append("  HSN codes (4 to 8 digits): " + (f"all {res.hsn_checked} are valid." if not bad else
                                                     f"{res.hsn_checked - bad} of {res.hsn_checked} are valid."))
        out += _listed(res.hsn_problems)
        out.append("  One GST rate for each HSN code: " + ("yes." if not res.gst_problems else "no."))
        out += _listed(res.gst_problems)
    return out if len(out) > 1 else []


# --------------------------------------------------------------------------- reading the tables
def read_tables(path: Path, filename: str) -> list[RawTable]:
    suffix = path.suffix.lower()
    tables: list[RawTable] = []
    if suffix == ".pdf":
        import pdfplumber
        with pdfplumber.open(str(path)) as pdf:
            for n, page in enumerate(pdf.pages, start=1):
                for t in page.extract_tables():
                    tables.append(RawTable(f"{filename}, page {n}", [[(c or "").replace("\n", " ") for c in r] for r in t]))
    elif suffix == ".xls":
        from ..documents.office_readers import xls_sheets
        for title, rows in xls_sheets(path):
            tables.append(RawTable(f"{filename}, sheet {title}", [["" if c is None else str(c) for c in r] for r in rows]))
    elif suffix in (".xlsx", ".xlsm"):
        import openpyxl
        wb = openpyxl.load_workbook(str(path), data_only=True, read_only=True)
        for ws in wb.worksheets:
            rows = [["" if c is None else str(c) for c in r] for r in ws.iter_rows(values_only=True)]
            tables.append(RawTable(f"{filename}, sheet {ws.title}", rows))
    return tables


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def price_list_section(files: list[tuple[Path, str]]) -> list[str]:
    return price_list_result(files)[0]


def price_list_result(files: list[tuple[Path, str]]) -> tuple[list[str], int, int]:
    """(the reply section, points to correct, rounding differences to confirm) for every attached file whose tables
    look like a price list. The section is empty when none do."""
    out: list[str] = []
    wrong = rounding = 0
    for path, name in files:
        try:
            res = check_table(read_tables(Path(path), name), name)
            lines = result_lines(res)
        except Exception:                       # an unreadable table must never stop the rest of the reply
            continue
        if lines:
            wrong += len(res.subtotal_problems) + len(res.price_problems) + len(res.hsn_problems) + len(res.gst_problems)
            rounding += len(res.subtotal_rounded)
            out += lines
    if not out:
        return [], 0, 0
    verdict = ("Result: " + (f"{_plural(wrong, 'point')} to correct" if wrong else "no errors found")
               + (f"; {_plural(rounding, 'rounding difference')} to confirm" if rounding else "") + ".")
    return ["PRICE LIST CHECKS", verdict] + out, wrong, rounding
