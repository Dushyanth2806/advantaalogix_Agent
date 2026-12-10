"""Checkpoint 1, use cases 'Invoice Document', 'Packing List' and 'Bill of Lading' (owner request 2026-12-09).

Each rule checks and, when it passes, records in `verified` exactly what was found right, in plain words with the values,
so that an email whose documents are all VERIFIED can show WHAT WAS VERIFIED. A failed rule gives a mistake with both
figures and the working. Display-only points (shipment terms, freight terms, HSN code, ports) are shown, never judged,
except that the place of destination and the final place of destination must be the same.

All arithmetic is exact (fractions, second engine); a printed amount is right when it equals ours rounded half up."""
from __future__ import annotations

import re
from fractions import Fraction
from typing import Optional

from ..core.identifiers import check_hsn
from .calc_confirm import _sum
from .checkpoints import (AIR_TYPES, BASE_TYPES, FAIL, NA, PASS, REVIEW, SEA_TYPES, Issue, Item, UseCase, _get, _item, _name, _why_absent,
                          _cargo, _words)
from .checks_pairs import relation
from .docdata import DocData, DocField
from .exact import compare_half_up, format_exact, parse_number
from .normalize import dates_equal, parse_date, parse_volume_m3, parse_weight_kg


def _pair(a: DocData, b: DocData) -> str:
    return f"{a.filename} / {b.filename}"


def _num(text: str):
    n = parse_number(text or "")
    return n.value if n is not None else None


def _column_sum(rows: list[dict], key: str) -> Optional[Fraction]:
    """The sum of one column, exactly and confirmed by a second engine; None unless EVERY row has a number there."""
    values = [_num(r.get(key) or "") for r in rows]
    if not rows or any(v is None for v in values):
        return None
    return _sum(values)


def _weight_sum(rows: list[dict], key: str) -> Optional[Fraction]:
    values = [parse_weight_kg(r.get(key) or "") for r in rows]
    if not rows or any(v is None for v in values):
        return None
    return _sum([v.value for v in values])


def _fx(v: Fraction, unit: str = "") -> str:
    return format_exact(v) + (f" {unit}" if unit else "")


def _line_key(r: dict) -> tuple[str, str]:
    return _words(r.get("part_number") or ""), _words(r.get("description") or "")


def _same_line(a: dict, b: dict) -> bool:
    """The same goods line, decided by the product name and description (owner 2026-12-10): a model or part number alone is
    not enough, because many different products can share one model code ('AT-20HP' with 8 bar or 16 bar). One document may
    give the model in its own column and the other inside the description, so the part number words are added to the description
    words; every number in the shorter text must be in the longer one, and at least 75% of the shorter text's words must be in
    the longer. If both lines have a part number and the two differ, they are different goods."""
    (pa, da), (pb, db) = _line_key(a), _line_key(b)
    if pa and pb and pa != pb:
        return False
    ta, tb = set(f"{da} {pa}".split()), set(f"{db} {pb}".split())
    if not ta or not tb:
        return False
    short, long_ = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    if any(any(c.isdigit() for c in w) and w not in long_ for w in short):
        return False
    return len(short & long_) / len(short) >= 0.75


def _match_lines(inv_rows: list[dict], pl_rows: list[dict]) -> tuple[list[tuple[dict, list[dict]]], list[dict], list[dict]]:
    """Each invoice line with ALL the packing list lines for the same goods (a packing list often splits one product over
    several cartons), the invoice lines that match none, and the packing list lines that match no invoice line."""
    pairs = [(a, [b for b in pl_rows if _same_line(a, b)]) for a in inv_rows]
    pairs = [(a, bs) for a, bs in pairs if bs]
    only_inv = [a for a in inv_rows if not any(a is p[0] for p in pairs)]
    matched = {id(b) for _, bs in pairs for b in bs}
    only_pl = [b for b in pl_rows if id(b) not in matched]
    return pairs, only_inv, only_pl


def _label(r: dict) -> str:
    """How a goods line is named in a message: its description in full, then the model or part number if there is one."""
    desc, part = (r.get("description") or "").strip(), (r.get("part_number") or "").strip()
    if desc and part and part.casefold() not in desc.casefold():
        return f"{desc} ({part})"
    return desc or part or f"line {r.get('line_no', '?')}"


# ================================================================ INVOICE DOCUMENT
def invoice_document(docs: list[DocData], cfg: dict) -> UseCase:
    uc = UseCase("INVOICE_DOCUMENT", "Invoice Document")
    invoices = [d for d in docs if d.doc_type == "COMMERCIAL_INVOICE"]
    lists = [d for d in docs if d.doc_type == "PACKING_LIST"]
    for inv in invoices:
        first = len(uc.items)
        uc.items.append(_invoice_terms(inv, cfg))
        uc.items.append(_invoice_total(inv, cfg))
        for pl in lists:
            uc.items.append(_invoice_vs_packing(inv, pl, cfg))
        for it in uc.items[first:]:
            it.document = _name(inv, cfg)
    return uc


def _invoice_terms(inv: DocData, cfg: dict) -> Item:
    """Display only: the invoice number, the invoice date and the shipment terms, as the invoice states them (shown whether or
    not the packing list could be compared)."""
    title = f"Invoice details - {_name(inv, cfg)}"
    number = _get(inv, ["INVOICE_NO"]) or (DocField("INVOICE_NO", inv.doc_key, 1, "") if inv.doc_key else None)
    date = _get(inv, ["INVOICE_DATE"])
    terms = _get(inv, ["INCOTERMS"])
    if number is None and date is None and terms is None:
        return Item("TERMS", title, NA, [], "shown as written", "the invoice states no number, date or shipment terms")
    shown_date = re.sub(r"[T ]00:00:00(\.0+)?$", "", date.value) if date else None          # a spreadsheet date has no time of day to show
    lines = ([f"Invoice number: {number.value}"] if number and number.value else []) + ([f"Invoice date: {shown_date}"] if shown_date else []) \
        + ([f"Shipment terms on the invoice: {terms.value}"] if terms else [])        # what is not stated is listed once, under missing
    return _item("TERMS", title, [], lines, "shown as written", facts=lines)


def _invoice_total(inv: DocData, cfg: dict) -> Item:
    """The invoice total is calculated in full: the goods lines, then every charge printed below them (freight, services,
    tax, discount), and compared with the total the invoice shows. The subtotal, when there is one, is checked on its own."""
    title = f"Invoice total is calculated from the lines - {_name(inv, cfg)}"
    shown = _get(inv, ["INVOICE_TOTAL"])
    rows = inv.line_items
    amounts = [parse_number(r.get("amount") or "") for r in rows]
    if not rows or any(a is None for a in amounts):
        return Item("TOTAL", title, NA, [], "the lines add up to the total", "the lines do not all show an amount, so no total was calculated")
    printed_sum = _sum([a.value for a in amounts])
    products = [(_num(r.get("quantity") or ""), _num(r.get("unit_price") or "")) for r in rows]
    exact_sum = _sum([q * p for q, p in products]) if all(q is not None and p is not None for q, p in products) else None
    cur = amounts[0].currency or ""
    charges, unreadable = [], []
    for c in inv.charges:
        n = parse_number(re.sub(r"(?<=\d),\s+(?=\d{3}(?!\d))", ",", c.get("amount") or ""))     # "2, 112.00" is 2,112.00
        label = (c.get("label") or "").strip().rstrip(":") or "charge"       # a label or amount not found in the document is None, not missing
        (charges if n is not None else unreadable).append((label, n, c.get("amount") or ""))
    charges_sum = _sum([n.value for _, n, _ in charges]) if charges else Fraction(0)
    values = [f"goods lines ({len(rows)}) add up to {_fx(printed_sum)} {cur}".strip()]
    values += [f"{label}: {amount}" for label, _, amount in charges]
    issues: list[Issue] = []
    ok: list[str] = []
    subtotal = _get(inv, ["SUBTOTAL"])
    if subtotal is not None:
        values.append(f"subtotal shown on the invoice: {subtotal.value}")
        hits = [compare_half_up(subtotal.value, printed_sum)] + ([compare_half_up(subtotal.value, exact_sum)] if exact_sum is not None else [])
        if any(v in ("EXACT", "ROUNDED") for v in hits):
            ok.append(f"Subtotal {subtotal.value} is correct: the {len(rows)} goods lines add up to {_fx(printed_sum)}")
        else:
            issues.append(Issue(inv.filename, "Subtotal", subtotal.value, "-", f"the calculation is wrong: the {len(rows)} goods lines add up to "
                                f"{_fx(printed_sum)} but the invoice shows the subtotal {subtotal.value}", FAIL))
    for label, _, amount in unreadable:
        issues.append(Issue(inv.filename, "Charges", f"{label}: {amount}", "-", "a charge below the goods lines could not be read as a number, so the total was not fully calculated"))
    working = " + ".join([_fx(printed_sum)] + [f"{_fx(n.value)} ({label})" for label, n, _ in charges])
    expected = printed_sum + charges_sum
    expected_exact = (exact_sum + charges_sum) if exact_sum is not None else None
    if shown is None:
        issues.append(Issue(inv.filename, "Invoice total", "-", "-", f"{_why_absent(inv, 'invoice total')}; the calculated total is {_fx(expected)}"))
        return _item("TOTAL", title, issues, values, "the lines and charges add up to the total", verified=ok)
    values.append(f"total shown on the invoice: {shown.value}")
    hits = [compare_half_up(shown.value, expected)] + ([compare_half_up(shown.value, expected_exact)] if expected_exact is not None else [])
    if any(v in ("EXACT", "ROUNDED") for v in hits):
        how = "" if "EXACT" in hits else " (the invoice rounds half up)"
        if hits[0] in ("EXACT", "ROUNDED") or expected_exact is None:
            ok.append(f"Invoice total {shown.value} is correct: {working} = {_fx(expected)}{how}" if charges else
                      f"Invoice total {shown.value} is correct: the {len(rows)} lines add up to {_fx(printed_sum)}{how}")
        else:       # the exact quantity x unit price sum is what matches; the printed line amounts are each rounded
            working_exact = " + ".join([_fx(expected_exact - charges_sum)] + [f"{_fx(n.value)} ({label})" for label, n, _ in charges])
            ok.append(f"Invoice total {shown.value} is correct: quantity x unit price on the {len(rows)} lines gives "
                      + (f"{working_exact} = " if charges else "") + f"{_fx(expected_exact)}, which rounds half up to the invoice total "
                      f"(the printed line amounts add up to {_fx(printed_sum)} because each one is rounded)")
    else:
        diff = (_num(shown.value) - expected) if _num(shown.value) is not None else None
        text = (f"the calculation is wrong: {working} = {_fx(expected)}, but the invoice shows {shown.value}"
                + (f" (difference {_fx(diff)})" if diff is not None else ""))
        if not charges and subtotal is None:               # nothing below the goods lines was read: the gap may be charges that were not read
            issues.append(Issue(inv.filename, "Invoice total", shown.value, "-",
                                text + ". No freight, tax or other charge below the lines was read; if the invoice has any, please confirm "
                                "that they explain the difference"))
        else:
            issues.append(Issue(inv.filename, "Invoice total", shown.value, "-", text, FAIL))
    return _item("TOTAL", title, issues, values, "the lines and charges add up to the total", verified=ok)


def _invoice_vs_packing(inv: DocData, pl: DocData, cfg: dict) -> Item:
    """Date, number, line items and quantity of the invoice against the packing list."""
    issues: list[Issue] = []
    ok: list[str] = []
    pair = _pair(inv, pl)
    # -- date
    idate, pdate = _get(inv, ["INVOICE_DATE"]), _get(pl, ["INVOICE_DATE", "ISSUE_DATE"])
    if idate is None or pdate is None:
        for d, f in ((inv, idate), (pl, pdate)):
            if f is None:
                issues.append(Issue(d.filename, "Invoice date", "-", "-", f"{_why_absent(d, 'date')}, so the invoice date could not be compared with the packing list"))
    else:
        a, b = parse_date(idate.value), parse_date(pdate.value)
        if a is None or b is None:
            issues.append(Issue(pair, "Invoice date", idate.value, pdate.value, "a date could not be read as a date"))
        elif dates_equal(a, b)[0]:
            ok.append(f"Invoice date {idate.value} matches the packing list date {pdate.value}")
        else:
            issues.append(Issue(pair, "Invoice date", idate.value, pdate.value, "the invoice date and the packing list date are different", FAIL))
    # -- number: the invoice number the packing list QUOTES; a packing list that only has its own number is not a mismatch
    inum = _get(inv, ["INVOICE_NO"]) or (DocField("INVOICE_NO", inv.doc_key, 1, "") if inv.doc_key else None)
    quoted = _get(pl, ["INVOICE_NO"])
    own = DocField("INVOICE_NO", pl.doc_key, 1, "") if pl.doc_key else None
    if inum is None:
        issues.append(Issue(inv.filename, "Invoice number", "-", "-", f"{_why_absent(inv, 'invoice number')}, so it could not be matched with the packing list"))
    elif quoted is not None:
        if relation("ID", inum, quoted).kind == "EQUAL":
            ok.append(f"Invoice number {inum.value} matches the invoice number quoted on the packing list ({quoted.value})")
        else:
            issues.append(Issue(pair, "Invoice number", inum.value, quoted.value, "the invoice number quoted on the packing list is not the invoice's number", FAIL))
    elif own is not None and relation("ID", inum, own).kind == "EQUAL":
        ok.append(f"Invoice number {inum.value} matches the packing list number ({own.value})")
    else:
        issues.append(Issue(pl.filename, "Invoice number", inum.value, own.value if own else "-",
                            "the packing list does not quote the invoice number" + (f" (its own number is {own.value})" if own else "")
                            + ", so it could not be matched; please confirm"))
    # -- line items and quantity
    ir, pr = [r for r in inv.line_items if (r.get("description") or r.get("part_number"))], [r for r in pl.line_items if (r.get("description") or r.get("part_number"))]
    if ir and pr:
        pairs, only_i, only_p = _match_lines(ir, pr)
        if not only_i and not only_p:
            ok.append(f"All {len(pairs)} invoice line items are on the packing list, and all {len(pr)} packing list lines are on the invoice")
        else:
            shown = lambda rows: "; ".join(dict.fromkeys(_label(r) for r in rows[:5])) + (f" (and {len(rows) - 5} more)" if len(rows) > 5 else "") if rows else "-"
            issues.append(Issue(pair, "Line items", shown(only_i), shown(only_p),
                                ("no line item is the same on both documents" if not pairs else
                                 f"{len(only_i)} invoice line(s) are not on the packing list and {len(only_p)} packing list line(s) are not on the invoice"),
                                FAIL if not pairs else REVIEW))
        iq, pq = _column_sum(ir, "quantity"), _column_sum(pr, "quantity")
        if iq is None or pq is None:
            for d, v in ((inv, iq), (pl, pq)):
                if v is None:
                    issues.append(Issue(d.filename, "Quantity", "-", "-", f"{_why_absent(d, 'quantity on every line')}, so the total quantity was not calculated"))
        elif iq == pq:
            ok.append(f"Total quantity {_fx(iq)} is the same on the invoice and the packing list")
        else:
            issues.append(Issue(pair, "Quantity", _fx(iq), _fx(pq),
                                f"the invoice quantities add up to {_fx(iq)} but the packing list quantities add up to {_fx(pq)}", FAIL))
        bad = []                                       # (invoice line, packing list quantity added over the lines for the same goods)
        for a, bs in pairs:
            qa = _num(a.get("quantity") or "")
            qs = [_num(b.get("quantity") or "") for b in bs]
            if qa is not None and qs and all(q is not None for q in qs) and qa != _sum(qs):
                bad.append((a, _sum(qs), len(bs)))
        if bad:
            issues.append(Issue(pair, "Quantity per line", "; ".join(f"{_label(a)}: {a['quantity']}" for a, _, _ in bad[:5]),
                                "; ".join(f"{_label(a)}: {_fx(q)} (over {n} packing list line(s))" for a, q, n in bad[:5]),
                                f"{len(bad)} matching goods have a different quantity on the two documents", FAIL))
        elif pairs and iq is not None and pq is not None and iq == pq:
            ok.append(f"The quantity of each of the {len(pairs)} matching lines is the same on both documents")
    elif (_cargo(inv)[0] is not None and _cargo(pl)[0] is not None):
        a_, b_ = _cargo(inv)[0], _cargo(pl)[0]
        rel = relation("TEXT", a_, b_)
        if rel.kind == "EQUAL" or _words(a_.value) == _words(b_.value):
            ok.append(f"Cargo description is the same on the invoice and the packing list ({a_.value})")
        else:
            issues.append(Issue(pair, "Cargo description", a_.value, b_.value, "the cargo is described differently on the two documents",
                                REVIEW if rel.kind == "SHORTENED" else FAIL))
    else:
        for d, rows in ((inv, ir), (pl, pr)):
            if not rows:
                issues.append(Issue(d.filename, "Line items", "-", "-", f"{_why_absent(d, 'line item table')}, so line items and quantity could not be compared"))
    return _item("INVOICE_VS_PL", f"Invoice matches the packing list - {_name(inv, cfg)} / {_name(pl, cfg)}", issues,
                 [f"checked: {_name(inv, cfg)} against {_name(pl, cfg)}"], "date, number, line items and quantity are the same", verified=ok)


# ================================================================ PACKING LIST
def packing_list(docs: list[DocData], cfg: dict) -> UseCase:
    uc = UseCase("PACKING_LIST_CHECKS", "Packing List")
    for pl in (d for d in docs if d.doc_type == "PACKING_LIST"):
        uc.items.append(_packing_calculations(pl, cfg))
        uc.items[-1].document = _name(pl, cfg)
    return uc


def _partial_sum(rows: list[dict], key: str, weight: bool) -> Optional[tuple[Fraction, int]]:
    """The sum of one column over the rows that show a number there, with how many rows did. A carton row that holds several
    products shows its weight and carton count on its first product line only, so blanks are normal in a packing list."""
    values = []
    for r in rows:
        text = (r.get(key) or "").strip()
        if not text:
            continue
        v = parse_weight_kg(text).value if weight and parse_weight_kg(text) else _num(text)
        if v is None:
            return None
        values.append(v)
    return (_sum(values), len(values)) if values else None


def _stated_lines(pl: DocData) -> list[str]:
    out = []
    for label, name in (("packages", "PACKAGES"), ("quantity", "QUANTITY_TOTAL"), ("gross weight", "GROSS_WEIGHT"),
                        ("net weight", "NET_WEIGHT"), ("volume", "VOLUME")):
        f = _get(pl, [name])
        if f is not None:
            out.append(f"{label} {f.value}")
    return out


def _packing_calculations(pl: DocData, cfg: dict) -> Item:
    """Calculate, column by column, gross weight, net weight, quantity, packages and line items; show each with the total
    the packing list states, and report a stated total that the lines do not give. When the lines are complete a stated total
    that differs is a mistake; when some lines show no value (several products in one carton) it is a point to confirm. When
    the line table could not be read, the stated totals are still shown."""
    rows = [r for r in pl.line_items if (r.get("description") or r.get("part_number") or r.get("quantity"))]
    issues: list[Issue] = []
    ok: list[str] = []
    values: list[str] = []
    title = f"Packing list calculations - {_name(pl, cfg)}"
    if not rows:
        stated = _stated_lines(pl)
        if not stated:
            return Item("PL_CALC", title, NA, [], "totals calculated from the lines", "the packing list lines could not be read")
        shown = "Packing list states " + ", ".join(stated) + " (its line table could not be read, so these totals were not calculated from the lines)"
        return _item("PL_CALC", title, [], [shown], "stated totals equal the sum of the lines", verified=[shown])
    ok.append(f"{len(rows)} line item(s) on the packing list")
    values.append(f"line items: {len(rows)}")
    spec = (("Gross weight", "gross_weight", "GROSS_WEIGHT", "kg", True), ("Net weight", "net_weight", "NET_WEIGHT", "kg", True),
            ("Quantity", "quantity", "QUANTITY_TOTAL", "", False), ("Packages", "count", "PACKAGES", "", False))
    for label, key, field_name, unit, is_weight in spec:
        got = _partial_sum(rows, key, is_weight)
        stated = _get(pl, [field_name])
        if got is None:
            if stated is not None:
                values.append(f"{label.lower()} stated: {stated.value} (the lines do not show it, so it was not calculated)")
            continue
        calc, n_with = got
        complete = n_with == len(rows)
        how = f"the {len(rows)} lines" if complete else f"the {n_with} lines that show it (the others are products in the same carton)"
        values.append(f"{label.lower()} calculated from {how}: {_fx(calc, unit)}")
        if stated is None:
            ok.append(f"{label} calculated from {how}: {_fx(calc, unit)} (the packing list states no total)")
            continue
        sv = parse_weight_kg(stated.value).value if is_weight and parse_weight_kg(stated.value) else _num(stated.value)
        if sv is None:
            issues.append(Issue(pl.filename, label, stated.value, "-", f"the stated {label.lower()} could not be read as a number"))
        elif sv == calc:
            ok.append(f"{label} {stated.value} is correct: {how} add up to {_fx(calc, unit)}")
        elif complete:
            issues.append(Issue(pl.filename, label, stated.value, _fx(calc, unit),
                                f"the calculation is wrong: the lines add up to {_fx(calc, unit)} but the packing list shows {stated.value} "
                                f"(difference {_fx(sv - calc, unit)})", FAIL))
        else:
            issues.append(Issue(pl.filename, label, stated.value, _fx(calc, unit),
                                f"{how} add up to {_fx(calc, unit)} but the packing list shows {stated.value}; some lines show no value, "
                                "so please confirm"))
    return _item("PL_CALC", title, issues, values, "stated totals equal the sum of the lines", verified=ok)


# ================================================================ BILL OF LADING and AIR WAYBILL
MASTER_TYPES = ("MAWB", "BILL_OF_LADING_MASTER")


def bill_of_lading(docs: list[DocData], cfg: dict) -> UseCase:
    uc = UseCase("BILL_OF_LADING_CHECKS", "Bill of Lading")
    lists = [d for d in docs if d.doc_type == "PACKING_LIST"]
    for bl in (d for d in docs if d.doc_type in SEA_TYPES):
        uc.items.append(_transport_checks(bl, lists, cfg, air=False))
        uc.items[-1].document = _name(bl, cfg)
    return uc


def air_waybill(docs: list[DocData], cfg: dict) -> UseCase:
    uc = UseCase("AIR_WAYBILL_CHECKS", "Air Waybill")
    lists = [d for d in docs if d.doc_type == "PACKING_LIST"]
    for awb in (d for d in docs if d.doc_type in AIR_TYPES):
        uc.items.append(_transport_checks(awb, lists, cfg, air=True))
        uc.items[-1].document = _name(awb, cfg)
    return uc


def _pl_total(pl: DocData, name: str, key: str, weight: bool) -> Optional[DocField]:
    f = _get(pl, [name])
    if f is not None:
        return f
    rows = [r for r in pl.line_items if r.get(key)]
    calc = (_weight_sum(rows, key) if weight else _column_sum(rows, key)) if rows else None
    return DocField(name, _fx(calc, "kg" if weight else ""), 1, "calculated from the lines") if calc is not None else None


def _container_totals(t: DocData) -> dict[str, DocField]:
    """FCL bill of lading: the packages, gross weight and volume added up over the container lines (exact, second engine), each
    only when EVERY container line states it. Used when the bill states no total of its own, and to check a stated total."""
    out: dict[str, DocField] = {}
    rows = [c for c in t.containers if c.get("number") or c.get("packages") or c.get("gross_weight") or c.get("volume")]
    if not rows:
        return out
    page = rows[0].get("page") or 1
    for name, key, parse, unit in (("PACKAGES", "packages", lambda x: parse_number(x), ""), ("GROSS_WEIGHT", "gross_weight", parse_weight_kg, " kg"),
                                   ("VOLUME", "volume", parse_volume_m3, " cbm")):
        parsed = [parse(c.get(key) or "") for c in rows]
        if all(v is not None for v in parsed):
            total = _sum([v.value for v in parsed])
            out[name] = DocField(name, _fx(total) + unit, page, "added up from the container lines")
    return out


def _container_facts(t: DocData) -> list[str]:
    """FCL bill of lading: each container's number, seal and size, then its packages, gross weight and volume, as written."""
    facts: list[str] = []
    for i, c in enumerate(t.containers, start=1):
        facts.append(f"Container {i}: number {c.get('number') or 'not stated'}; seal number {c.get('seal') or 'not stated'}; "
                     f"size {c.get('container_type') or 'not stated'}")
        facts.append(f"Container {i}: packages {c.get('packages') or 'not stated'}; gross weight {c.get('gross_weight') or 'not stated'}; "
                     f"volume {c.get('volume') or 'not stated'}")
    return facts


def _transport_checks(t: DocData, lists: list[DocData], cfg: dict, air: bool) -> Item:
    """Bill of lading or air waybill against the packing list (gross weight, packages) plus the facts to show. A MASTER
    document can cover more than this one shipment, so a difference on a master is a point to confirm, not a mistake."""
    kind_word = "air waybill" if air else "bill of lading"
    master = t.doc_type in MASTER_TYPES
    issues: list[Issue] = []
    ok: list[str] = []
    values: list[str] = []
    gross, pk = _get(t, ["GROSS_WEIGHT"]), _get(t, ["PACKAGES"])
    compared = [("Gross weight", gross, "GROSS_WEIGHT", "gross_weight", True, "WEIGHT"), ("Packages", pk, "PACKAGES", "count", False, "COUNT")]
    fcl = (not air) and bool(t.containers)               # owner 2026-12-10: a sea bill that lists containers (FCL) also shows and compares them; an air waybill never does
    if fcl:
        sums = _container_totals(t)
        vol = _get(t, ["VOLUME"])
        gross, pk = gross or sums.get("GROSS_WEIGHT"), pk or sums.get("PACKAGES")
        compared = [("Gross weight", gross, "GROSS_WEIGHT", "gross_weight", True, "WEIGHT"), ("Packages", pk, "PACKAGES", "count", False, "COUNT"),
                    ("Volume (CBM)", vol or sums.get("VOLUME"), "VOLUME", "volume", False, "VOLUME")]
        for label, stated, name, kind in (("Gross weight", _get(t, ["GROSS_WEIGHT"]), "GROSS_WEIGHT", "WEIGHT"), ("Packages", _get(t, ["PACKAGES"]), "PACKAGES", "COUNT"),
                                          ("Volume (CBM)", vol, "VOLUME", "VOLUME")):
            if stated is not None and name in sums:      # the bill's own total against the sum of its container lines
                rel = relation(kind, stated, sums[name])
                if rel.kind == "EQUAL":
                    ok.append(f"{label} {stated.value} on the bill of lading equals the sum of its container lines ({sums[name].value})")
                else:
                    issues.append(Issue(t.filename, label, stated.value, sums[name].value, f"the {label.lower()} on the bill of lading is not the sum of its container lines",
                                        REVIEW if rel.kind in ("ROUNDED", "UNPARSED") else FAIL))
    for pl in lists:
        pair = _pair(t, pl)
        for label, mine, name, key, weight, kind in compared:
            theirs = _pl_total(pl, name, key, weight)
            if mine is None or theirs is None:
                for d, f in ((t, mine), (pl, theirs)):
                    if f is None:
                        issues.append(Issue(d.filename, label, "-", "-", f"{_why_absent(d, label.lower())}, so it could not be matched with the {'packing list' if d is t else kind_word}"))
                continue
            values.append(f"{label.lower()}: {kind_word} {mine.value}; packing list {theirs.value}")
            rel = relation(kind, mine, theirs)
            if rel.kind == "EQUAL":
                ok.append(f"{label} {mine.value} on the {kind_word} matches the packing list ({theirs.value})")
            elif rel.kind in ("ROUNDED", "UNPARSED"):
                issues.append(Issue(pair, label, mine.value, theirs.value, "the values are written differently; please confirm they mean the same"))
            elif master:
                issues.append(Issue(pair, label, mine.value, theirs.value,
                                    f"the {label.lower()} on the master {kind_word} is not the same as on the packing list; a master can cover more than this "
                                    "shipment, please confirm"))
            else:
                issues.append(Issue(pair, label, mine.value, theirs.value, f"the {label.lower()} on the {kind_word} is not the same as on the packing list", FAIL))
    facts: list[str] = []
    if air:        # an air waybill states a gross weight and a chargeable weight (not a net weight): both are shown as written
        chargeable = _get(t, ["CHARGEABLE_WEIGHT"])
        facts.append(f"Gross weight on the air waybill: {gross.value if gross else 'not stated'}")
        facts.append(f"Chargeable weight on the air waybill: {chargeable.value if chargeable else 'not stated'}")
    release = _get(t, ["RELEASE_TYPE"])                                # shown on either document when it is printed
    if release is not None:
        facts.append(f"Release type on the {kind_word}: {release.value}")
    freight = _get(t, ["FREIGHT_TERMS"])
    if fcl:
        facts += _container_facts(t)
    facts.append(f"Freight on the {kind_word}: " + (freight.value if freight else "not stated"))
    values.append("freight: " + (freight.value if freight else "not stated"))
    hsn = list(dict.fromkeys(f.value for f in t.all("HSN_CODE") if not f.uncertain))
    bad_hsn = [(c, check_hsn(c)) for c in hsn if not check_hsn(c).valid]
    facts.append(f"HSN code on the {kind_word}: " + (", ".join(hsn) if hsn else "not stated"))
    for code, chk in bad_hsn:                                          # the same HSN rule for a bill of lading and an air waybill
        issues.append(Issue(t.filename, "HSN code", code, "-", f"the code is not a valid HSN code: {chk.reason}", FAIL))
    start, end, final = ((_get(t, ["AIRPORT_DEPARTURE"]), _get(t, ["AIRPORT_DESTINATION"]), _get(t, ["PLACE_OF_DELIVERY"])) if air
                         else (_get(t, ["PORT_OF_LOADING"]), _get(t, ["PORT_OF_DISCHARGE"]), _get(t, ["PLACE_OF_DELIVERY"])))
    facts.append(("Airport of departure: " if air else "Port of loading: ") + (start.value if start else "not stated"))
    facts.append(("Airport of destination: " if air else "Port of discharge: ") + (end.value if end else "not stated"))
    if final is not None:       # owner 2026-12-10: the place of delivery (final place of destination) is optional and may differ from the port of discharge
        facts.append("Place of delivery (final place of destination): " + final.value)
    return _item("AWB_CHECKS" if air else "BL_CHECKS", f"{kind_word.capitalize()} checks - {_name(t, cfg)}", issues, values,
                 "gross weight and packages match the packing list", verified=ok, facts=facts)
