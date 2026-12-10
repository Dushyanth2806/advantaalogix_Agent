"""What can be confirmed from the tables in the documents even when the email has no rates (owner request 2026-12-07:
"even for a small part, to confirm if it is correct").

Python does all of it, exactly (never rounded), and every product or sum is checked a second time with a different
arithmetic engine (Decimal) before it is shown. Passes are shown as well as failures, each with its working.
Nothing here is a rate, a cost or a decision: it is only quantity x price, sums, and package sizes read from the
documents. A figure the document rounds is labelled, never called a match."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, localcontext
from fractions import Fraction
from typing import Optional

from .checks_arith import _judge, _volume_cm3
from .docdata import DocData
from .exact import compare_half_up, compare_printed, format_exact, parse_number
from .normalize import parse_volume_m3

CONFIRMED, ROUNDED, DIFFERENT = "CONFIRMED", "ROUNDED", "DIFFERENT"
UNCONFIRMED = "UNCONFIRMED"      # the figures do not agree, but the column meanings are not certain, so it is not called an error
TABLE_TYPES = {"COMMERCIAL_INVOICE", "PACKING_LIST", "PURCHASE_ORDER"}
MAX_LISTED = 6


@dataclass
class Confirmation:
    title: str
    status: str
    working: list[str] = field(default_factory=list)


def _dec(f: Fraction) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = 100
        return Decimal(f.numerator) / Decimal(f.denominator)


def _product(a: Fraction, b: Fraction) -> Optional[Fraction]:
    """a x b, confirmed by Decimal arithmetic. None if the two engines disagree (the line is then not shown)."""
    exact = a * b
    with localcontext() as ctx:
        ctx.prec = 100
        other = _dec(a) * _dec(b)
        return exact if _dec(exact) == other else None


def _sum(values: list[Fraction]) -> Optional[Fraction]:
    exact = sum(values, Fraction(0))
    with localcontext() as ctx:
        ctx.prec = 100
        other = sum((_dec(v) for v in values), Decimal(0))
        return exact if _dec(exact) == other else None


def _fx(v: Fraction, **kw) -> str:
    return format_exact(v, **kw)


def _first(doc: DocData, name: str):
    found = doc.all(name)
    return found[0] if found else None


def _verdict(printed: str, exact: Fraction) -> str:
    return {"EXACT": CONFIRMED, "ROUNDED": ROUNDED}.get(compare_printed(printed, exact), DIFFERENT)


def _amount_verdict(printed: str, exact: Fraction) -> str:
    """Printed money amounts: correct when the document's figure is ours rounded half up (owner 2026-12-09)."""
    return {"EXACT": CONFIRMED, "ROUNDED": CONFIRMED}.get(compare_half_up(printed, exact), DIFFERENT)


def _label(doc: DocData) -> str:
    kind = {"COMMERCIAL_INVOICE": "invoice", "PACKING_LIST": "packing list", "PURCHASE_ORDER": "purchase order"}.get(doc.doc_type, "document")
    return f"{kind} {doc.filename}"


def _lines_check(doc: DocData) -> list[Confirmation]:
    done, bad, rounded = [], [], []
    amounts: list[Fraction] = []
    all_amounts = bool(doc.line_items)
    for n, row in enumerate(doc.line_items, start=1):
        q, p, a = (parse_number(row.get(k) or "") for k in ("quantity", "unit_price", "amount"))
        if a is None:
            all_amounts = False
        else:
            amounts.append(a.value)
        if q is None or p is None or a is None:
            continue
        exact = _product(q.value, p.value)
        if exact is None:
            continue
        work = f"line {row.get('line_no') or n}: {q.text} x {p.text} = {_fx(exact)}; the document shows {row['amount']}"
        v = _amount_verdict(row["amount"], exact)
        if v == CONFIRMED and compare_half_up(row["amount"], exact) == "ROUNDED":
            work += " (rounded half up)"
        {CONFIRMED: done, ROUNDED: rounded, DIFFERENT: bad}[v].append(work)
    out: list[Confirmation] = []
    checked = len(done) + len(bad) + len(rounded)
    if checked:
        status = DIFFERENT if bad else (ROUNDED if rounded else CONFIRMED)
        title = (f"{_label(doc)}: quantity x price = amount, {checked} line(s) checked: {len(done)} correct"
                 + (f", {len(rounded)} correct apart from the document's own rounding" if rounded else "")
                 + (f", {len(bad)} do not match" if bad else ""))
        shown = bad + rounded + done
        work = shown[:MAX_LISTED] + ([f"... and {len(shown) - MAX_LISTED} more line(s)"] if len(shown) > MAX_LISTED else [])
        out.append(Confirmation(title, status, work))
    return out


_PER_CARTON = re.compile(r"[^\t|\n]{0,12}(?:g\.?\s?w|n\.?\s?w|gross|net|weight|wt)[^\t|\n]{0,16}(?:/|per\s+)\s*(?:ctns?|cartons?|box(?:es)?|pkgs?|packages?)[^\t|\n]{0,10}", re.I)
_PER_UNIT = re.compile(r"[^\t|\n]{0,12}(?:g\.?\s?w|n\.?\s?w|gross|net|weight|wt)[^\t|\n]{0,16}(?:/|per\s+)\s*(?:pcs?|pieces?|units?|nos?|qty)[^\t|\n]{0,10}", re.I)


def weight_basis(text: str) -> tuple[str, str]:
    """('count' | 'quantity' | '', the heading as written). Read from the document's own column heading, so the
    meaning of the column is not guessed. Both kinds of heading, or none: '' (then the check cannot be decided)."""
    carton, unit = _PER_CARTON.search(text or ""), _PER_UNIT.search(text or "")
    if carton and not unit:
        return "count", " ".join(carton.group(0).split())
    if unit and not carton:
        return "quantity", " ".join(unit.group(0).split())
    return "", ""


def _weight_check(doc: DocData, text: str = "") -> list[Confirmation]:
    basis, heading = weight_basis(text)
    done, bad = [], []
    for n, row in enumerate(doc.line_items, start=1):
        w, lw = parse_number(row.get("unit_weight") or ""), parse_number(row.get("line_weight") or "")
        if w is None or lw is None:
            continue
        names = (basis,) if basis else ("count", "quantity")
        factors = [parse_number(row.get(k) or "") for k in names]
        tried = []
        ok = None
        for f, name in zip(factors, names):
            if f is None:
                continue
            exact = _product(f.value, w.value)
            if exact is None:
                continue
            v = _verdict(row["line_weight"], exact)
            tried.append(f"{name} {f.text} x {w.text} = {_fx(exact)}")
            if v != DIFFERENT:
                ok = (v, tried[-1])
                break
        if not tried:
            continue
        line = row.get("line_no") or n
        if ok:
            done.append(f"line {line}: {ok[1]}; the document shows {row['line_weight']}")
        else:
            bad.append(f"line {line}: " + "; ".join(tried) + f"; the document shows {row['line_weight']}")
    if not (done or bad):
        return []
    shown = bad + done
    what = (f'the column "{heading}" x {"the number of cartons" if basis == "count" else "the quantity"} = line weight'
            if basis else "weight per unit x number = line weight")
    return [Confirmation(f"{_label(doc)}: {what}, {len(done) + len(bad)} line(s) checked: "
                         f"{len(done)} correct" + (f", {len(bad)} do not match" if bad and basis else
                                                   f", {len(bad)} could not be confirmed" if bad else ""),
                         (DIFFERENT if basis else UNCONFIRMED) if bad else CONFIRMED,
                         shown[:MAX_LISTED] + ([f"... and {len(shown) - MAX_LISTED} more line(s)"] if len(shown) > MAX_LISTED else []))]


def _count_sums(doc: DocData) -> list[Confirmation]:
    out = []
    for field_name, key, what in (("PACKAGES", "count", "packages"), ("QUANTITY_TOTAL", "quantity", "quantity")):
        printed = _first(doc, field_name)
        values = [parse_number(r.get(key) or "") for r in doc.line_items]
        if printed is None or not doc.line_items or any(v is None for v in values):
            continue
        s = _sum([v.value for v in values])
        if s is None:
            continue
        v = _verdict(printed.value, s)
        out.append(Confirmation(f"{_label(doc)}: the lines add up to the total {what}", UNCONFIRMED if v == DIFFERENT else v,
                                [" + ".join(_fx(v.value) for v in values[:MAX_LISTED]) + (" + ..." if len(values) > MAX_LISTED else "")
                                 + f" = {_fx(s)}", f"the document shows {printed.value}"]))
    return out


def _volume_check(doc: DocData) -> list[Confirmation]:
    computed = _volume_cm3(doc)
    printed = _first(doc, "VOLUME")
    if computed is None or printed is None:
        return []
    cm3, lines, assumed = computed
    m3 = cm3 / 1_000_000
    q = parse_volume_m3(printed.value)
    if q is None:
        return []
    v = {"EXACT": CONFIRMED, "ROUNDED": ROUNDED}.get(_judge(printed.value, m3), DIFFERENT)
    if assumed and v == DIFFERENT:
        return []                          # a different volume may just be another unit: not decided here
    return [Confirmation(f"{_label(doc)}: package sizes give the volume", v,
                         lines + [f"total {_fx(cm3)} cm3 = {_fx(m3, unit='m3')}", f"the document shows {printed.value}"]
                         + (["the unit of the sizes is not stated in the document, so centimetres were assumed"] if assumed else []))]


def confirm_from_documents(data: list[DocData], texts: Optional[dict[str, str]] = None) -> list[Confirmation]:
    out: list[Confirmation] = []
    for doc in data:
        if doc.doc_type not in TABLE_TYPES:
            continue
        out += _lines_check(doc) + _volume_check(doc)          # no row-wise weight check: weights are added column by column (table_totals)
    return out


_WORDS = {CONFIRMED: "Correct", ROUNDED: "Usually normal - please confirm (the document rounds its figures)",
          DIFFERENT: "Does not match",
          UNCONFIRMED: "Could not confirm (the columns may not mean what I assumed; please look)"}


def confirm_lines(items: list[Confirmation], tried: bool) -> list[str]:
    """The reply section. `tried` is False when the documents could not be read at all."""
    head = ["WHAT I COULD CONFIRM FROM THE TABLES IN YOUR DOCUMENTS (no rates needed)"]
    if not tried:
        return head + ["I could not read the tables in the attached documents, so I confirmed nothing from them.", ""]
    if not items:
        return []          # for example only a rate sheet attached: nothing to say (owner 2026-12-08)
    out = head
    for i, c in enumerate(items, 1):
        out.append(f"{i}. {_WORDS[c.status]}: {c.title}")
        out += [f"   {w}" for w in c.working]
    return out + ["", "These checks use only the numbers written in your documents. They do not confirm any rate or charge.", ""]
