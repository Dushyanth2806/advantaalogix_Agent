"""The remaining checks: date order, payment against invoice, duplicate lines, strict identifiers, missing fields,
house/master number mix-ups, the FOB checklist and documents still needed."""
from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction
from typing import Optional

from ..core import identifiers
from ..models.enums import Rating, Severity
from .cases import norm_ref
from .checks_common import Ctx, fmt_date, ident, number, obs, row_text, usable
from .docdata import DocData, DocField
from .exact import format_exact, parse_number
from .findings import Finding, Observation
from .normalize import parse_date


from .findings import field_phrase


def _human(name: str) -> str:
    return field_phrase(name)


def _first(doc: DocData, name: str) -> Optional[DocField]:
    return next(iter(usable(doc, name)), None)


# ============ date order ============
def check_sequence(ctx: Ctx) -> list[Finding]:
    out: list[Finding] = []
    for rule in ctx.rules.sequence_rules:
        firsts = [(d, f, parse_date(f.value)) for d in ctx.docs for n in rule.first for f in usable(d, n)]
        thens = [(d, f, parse_date(f.value)) for d in ctx.docs for n in rule.then for f in usable(d, n)]
        firsts, thens = [x for x in firsts if x[2]], [x for x in thens if x[2]]
        working, involved, docs_involved = [], [], []
        for d1, f1, p1 in firsts:
            for d2, f2, p2 in thens:
                days = (p2.value - p1.value).days
                violated = days > rule.max_gap_days if rule.max_gap_days is not None else p1.value > p2.value
                if not violated:
                    continue
                if rule.max_gap_days is not None:
                    working.append(f"{_human(f1.name)} {fmt_date(p1.value)} (on the {ctx.label(d1)}) is {days} days before "
                                   f"{_human(f2.name)} {fmt_date(p2.value)} (on the {ctx.label(d2)}); that is more than {rule.max_gap_days} days")
                else:
                    working.append(f"{_human(f1.name)} {fmt_date(p1.value)} (on the {ctx.label(d1)}) is {-days} day(s) after "
                                   f"{_human(f2.name)} {fmt_date(p2.value)} (on the {ctx.label(d2)})")
                for d, f in ((d1, f1), (d2, f2)):
                    if not any(o.field == f.name and o.filename == d.filename for o in involved):
                        involved.append(obs(d, f))
                        docs_involved.append(d)
        if working:
            first_doc = firsts[0][0]
            out.append(Finding(
                key=f"SEQUENCE|{rule.id}|" + "|".join(sorted({ident(d) for d in docs_involved})), check="SEQUENCE",
                group="dates", title=rule.title, rating=Rating.MISMATCH, severity=rule.severity, observations=involved,
                working=working, why=rule.why,
                action=f"Ask {ctx.issuer(first_doc)} to confirm or correct the date.", corrects=ctx.issuer(first_doc)))
    return out


# ============ payment ============
def check_payment(ctx: Ctx) -> list[Finding]:
    out: list[Finding] = []
    invoices = [d for d in ctx.of_type("COMMERCIAL_INVOICE") if _first(d, "INVOICE_TOTAL") and number(_first(d, "INVOICE_TOTAL"))]
    orders = [d for d in ctx.of_type("PURCHASE_ORDER") if _first(d, "PO_TOTAL") and number(_first(d, "PO_TOTAL"))]
    for pay in ctx.of_type("PAYMENT_ADVICE"):
        amount_f = _first(pay, "PAYMENT_AMOUNT")
        amount = number(amount_f) if amount_f else None
        if amount is None or not invoices:
            continue
        totals = [(d, number(_first(d, "INVOICE_TOTAL"))) for d in invoices]
        cur_ok = all(not (amount.currency and t.currency and amount.currency != t.currency) for _, t in totals)
        if not cur_ok:
            out.append(Finding(key=f"PAYMENT|currency|{ident(pay)}", check="PAYMENT", group="money",
                               title="The payment and the invoice are in different currencies",
                               rating=Rating.UNABLE_TO_DETERMINE, severity=Severity.IMPORTANT,
                               observations=[obs(pay, amount_f)] + [obs(d, _first(d, "INVOICE_TOTAL")) for d, _ in totals],
                               why="the payment cannot be checked against the invoice",
                               action="Please confirm the exchange rate used."))
            continue
        invoice_sum = sum((t.value for _, t in totals), Fraction(0))
        if amount.value in [t.value for _, t in totals] or amount.value == invoice_sum:
            continue
        cur = amount.currency or totals[0][1].currency
        working = []                                  # the values themselves are shown side by side above
        equals_po = next(((po, number(_first(po, "PO_TOTAL"))) for po in orders
                          if number(_first(po, "PO_TOTAL")).value == amount.value), None)
        if equals_po:
            po, po_n = equals_po
            working.append(f"the payment equals the whole purchase order {po.doc_key or ''} ({_first(po, 'PO_TOTAL').value}); "
                           f"the invoice covers only {format_exact(invoice_sum, currency=cur, min_decimals=2)}".replace("  ", " "))
        remit = _first(pay, "REMITTANCE_INFO")
        if remit is not None and not any(d.doc_key and d.doc_key in norm_ref(remit.value) for d, _ in totals):
            working.append(f"the payment message does not name an invoice: '{remit.value}'")
        out.append(Finding(
            key=f"PAYMENT|invoice|{ident(pay)}", check="PAYMENT", group="money",
            title="The payment does not match the invoice", rating=Rating.MISMATCH, severity=Severity.BLOCKING,
            observations=[obs(pay, amount_f)] + [obs(d, _first(d, "INVOICE_TOTAL")) for d, _ in totals] +
                         ([obs(equals_po[0], _first(equals_po[0], "PO_TOTAL"))] if equals_po else []),
            working=working, why="the bank record and the invoice will not reconcile, and any balance is unaccounted for",
            action=("The person responsible for payments should confirm that this payment is an advance for the whole order "
                    "and note how the balance will be applied to later invoices; ask the supplier for an advance-payment statement."
                    if equals_po else "The person responsible for payments should check this payment against the invoice "
                                      "with the bank and the supplier.")))
    return out


# ============ duplicate lines ============
def check_duplicates(ctx: Ctx) -> list[Finding]:
    out: list[Finding] = []
    for doc in ctx.docs:
        groups: dict[tuple, list[int]] = {}
        for n, row in enumerate(doc.line_items, start=1):
            key = tuple(" ".join((row.get(k) or "").upper().split()) for k in
                        ("part_number", "description", "hsn", "quantity", "unit_price", "amount"))
            if row.get("quantity") and (row.get("amount") or row.get("unit_price")):
                groups.setdefault(key, []).append(n)
        for key, rows in groups.items():
            if len(rows) < 2:
                continue
            sample = doc.line_items[rows[0] - 1]
            out.append(Finding(
                key=f"DUPLICATE|{ident(doc)}|{'|'.join(key)}", check="DUPLICATE", group="goods",
                title=f"Two or more lines on the {ctx.label(doc)} are identical", rating=Rating.DUPLICATE_SUSPECTED,
                severity=Severity.IMPORTANT,
                observations=[Observation(doc.filename, doc.doc_type, doc.line_items[r - 1].get("page", 1),
                                          f"line {doc.line_items[r - 1].get('line_no') or r}",
                                          row_text(doc.line_items[r - 1]),
                                          doc.line_items[r - 1].get("snippet", ""), doc.version_no) for r in rows],
                working=[f"lines {', '.join(str(doc.line_items[r - 1].get('line_no') or r) for r in rows)} all show "
                         + ", ".join(f"{k.replace('_', ' ')} {sample[k]}" for k in
                                     ("part_number", "description", "quantity", "unit_price", "amount") if sample.get(k))],
                why="a line entered twice doubles the quantity and the value; it may also be two genuine lots",
                action=f"Ask {ctx.issuer(doc)} to confirm whether this is one line entered twice or two separate lots.",
                corrects=ctx.issuer(doc)))
    return out


# ============ strict identifiers ============
_FIELD_CHECKS = (("GSTIN", "GSTIN", identifiers.check_gstin), ("IEC", "Importer Exporter Code", identifiers.check_iec),
                 ("PAN", "PAN", identifiers.check_pan), ("MAWB_NO", "air waybill number", identifiers.check_awb),
                 ("HSN_CODE", "HSN code", identifiers.check_hsn))


def check_identifiers(ctx: Ctx) -> list[Finding]:
    out: list[Finding] = []

    def add(doc, f_obs, what, value, reason, kind):
        out.append(Finding(
            key=f"IDENTIFIER|{kind}|{ident(doc)}|{norm_ref(value)}", check="IDENTIFIER", group="identifiers",
            title=f"The {ctx.label(doc)} has a {what} that is not valid", rating=Rating.MISMATCH,
            severity=Severity.IMPORTANT, observations=[f_obs], differences=[f"{value}: {reason}"],
            why="an invalid identifier cannot be matched by customs, the bank or the airline; it is reported, not corrected",
            action=f"Ask {ctx.issuer(doc)} for the correct {what}.", corrects=ctx.issuer(doc)))

    for doc in ctx.docs:
        for name, what, check in _FIELD_CHECKS:
            for f in usable(doc, name):
                r = check(f.value)
                if not r.valid:
                    add(doc, obs(doc, f), what, f.value, r.reason, name)
        seen = set()
        for row in doc.line_items:                       # HSN codes written on lines
            hsn = (row.get("hsn") or "").strip()
            if hsn and hsn not in seen and not identifiers.check_hsn(hsn).valid:
                seen.add(hsn)
                add(doc, Observation(doc.filename, doc.doc_type, row.get("page", 1), "HSN_CODE", hsn,
                                     row.get("snippet", ""), doc.version_no), "HSN code", hsn,
                    identifiers.check_hsn(hsn).reason, "HSN_LINE")
        for c in doc.containers:
            number_ = (c.get("number") or "").strip()
            if number_ and not identifiers.check_container(number_).valid:
                add(doc, Observation(doc.filename, doc.doc_type, c.get("page", 1), "CONTAINER_NO", number_,
                                     c.get("snippet", ""), doc.version_no), "container number", number_,
                    identifiers.check_container(number_).reason, "CONTAINER")
        gstin, pan = _first(doc, "GSTIN"), _first(doc, "PAN")
        if gstin and pan and identifiers.check_gstin(gstin.value).valid and identifiers.check_pan(pan.value).valid \
                and identifiers.gstin_embedded_pan(gstin.value) != pan.value:
            out.append(Finding(
                key=f"IDENTIFIER|PANGSTIN|{ident(doc)}", check="IDENTIFIER", group="identifiers",
                title=f"The PAN on the {ctx.label(doc)} does not match the PAN inside its GSTIN", rating=Rating.MISMATCH,
                severity=Severity.IMPORTANT, observations=[obs(doc, gstin), obs(doc, pan)],
                differences=[f"the GSTIN contains {identifiers.gstin_embedded_pan(gstin.value)} but the PAN shown is {pan.value}"],
                why="the PAN is part of the GSTIN, so they must agree", action=f"Ask {ctx.issuer(doc)} to correct it.",
                corrects=ctx.issuer(doc)))
    return out


# ============ missing fields ============
# Some expected details can be written under more than one field name (a flight or a vessel; an air waybill or a
# bill of lading number). Any of them satisfies the expectation.
_EQUIVALENT = {"VESSEL_OR_FLIGHT": ("FLIGHT_NO", "VESSEL", "VOYAGE_NO"),
               "TRANSPORT_DOC_NO": ("HAWB_NO", "MAWB_NO", "BL_NO")}


def _names(name: str) -> tuple[str, ...]:
    return (name, *_EQUIVALENT.get(name, ()))


def check_missing(ctx: Ctx) -> list[Finding]:
    out: list[Finding] = []
    for doc in ctx.docs:
        if not doc.fields and doc.unreadable:
            continue                                             # an unreadable document is reported as such
        for name, sev in ctx.rules.expected_fields.get(doc.doc_type, []):
            if any(usable(doc, n) for n in _names(name)):
                continue
            if any(doc.all(n) for n in _names(name)):            # only an uncertain scan reading exists
                rating, why = Rating.UNABLE_TO_DETERMINE, "it was read from a scan and could not be confirmed"
            elif doc.unreadable:
                rating, why = Rating.UNABLE_TO_DETERMINE, "part of the document could not be read"
            elif doc.scan_confidence is not None:
                rating, why = Rating.UNABLE_TO_DETERMINE, (f"this document is a scan or photo, read with {doc.scan_confidence:.0f}% "
                                                          "confidence, so I cannot tell whether the detail is missing or only unreadable")
            else:
                rating, why = Rating.MISSING, "a detail that is normally on this document is missing"
            out.append(Finding(
                key=f"MISSING|{name}|{ident(doc)}", check="MISSING", group="identifiers",
                title=f"The {ctx.label(doc)} has no {_human(name)}" if rating is Rating.MISSING
                else (f"The {_human(name)} on the {ctx.label(doc)} could not be read from the scan"
                      if doc.scan_confidence is not None and not doc.all(name) and not doc.unreadable
                      else f"The {_human(name)} on the {ctx.label(doc)} could not be confirmed"),
                rating=rating, severity=Severity(sev), observations=[], why=why,
                action=(f"Please read it from the original, or ask {ctx.issuer(doc)} for a text copy (PDF, not a photo)."
                        if rating is Rating.UNABLE_TO_DETERMINE and doc.scan_confidence is not None
                        else f"Ask {ctx.issuer(doc)} to add it, or confirm in writing that it does not apply."),
                corrects=ctx.issuer(doc)))
    return out


# ============ house / master number mix-up ============
def check_swapped_references(ctx: Ctx) -> list[Finding]:
    out: list[Finding] = []
    masters = {norm_ref(f.value): (d, f) for d in ctx.docs for f in usable(d, "MAWB_NO")}
    for d in ctx.docs:
        for name in ("HAWB_NO", "BL_NO"):
            for f in usable(d, name):
                hit = masters.get(norm_ref(f.value))
                if hit and not (hit[0] is d and hit[1] is f):
                    md, mf = hit
                    what = "house air waybill number" if name == "HAWB_NO" else "house bill of lading number"
                    out.append(Finding(
                        key=f"SWAPPED|{name}|{ident(d)}|{ident(md)}", check="SWAPPED", group="identifiers",
                        title=f"A number labelled as the {what} on the {ctx.label(d)} is the master air waybill number",
                        rating=Rating.MISMATCH, severity=Severity.IMPORTANT, observations=[obs(d, f), obs(md, mf)],
                        why="the house number identifies the importer's shipment; the master number identifies the whole consolidation",
                        action=f"Ask {ctx.issuer(d)} to quote the house number, or relabel the number.",
                        corrects=ctx.issuer(d)))
    return out


# ============ freight prepaid / collect by kind of document ============
def freight_said(text: str) -> Optional[str]:
    """PREPAID or COLLECT as written on the document; None when it says neither (or both)."""
    up = text.upper().replace("PRE-PAID", "PREPAID").replace("PRE PAID", "PREPAID")
    prepaid, collect = "PREPAID" in up, "COLLECT" in up
    return "PREPAID" if prepaid and not collect else "COLLECT" if collect and not prepaid else None


def check_freight_terms(ctx: Ctx) -> list[Finding]:
    """Owner rule: master documents say freight prepaid, house documents say freight collect (config freight_by_document)."""
    out: list[Finding] = []
    fob_words = [w.upper() for w in ctx.rules.fob_checklist.get("incoterms", [])]
    covered = {e["doc_type"] for e in ctx.rules.fob_checklist.get("expected", [])}
    fob_on = any(re.search(rf"\b{re.escape(w)}\b", f.value.upper()) for d in ctx.docs for f in usable(d, "INCOTERMS") for w in fob_words)
    for doc_type, want in ctx.rules.freight_by_document.items():
        if doc_type.startswith("_"):
            continue
        for doc in ctx.of_type(doc_type):
            ft = _first(doc, "FREIGHT_TERMS")
            said = freight_said(ft.value) if ft is not None else None
            if said is None or said == want or (fob_on and doc_type in covered):   # the FOB checklist reports that one
                continue
            out.append(Finding(
                key=f"FREIGHTTERMS|FREIGHT_TERMS|{ident(doc)}", check="FREIGHTTERMS", group="money",
                title=f"The {ctx.label(doc)} says freight {said.lower()}, but it should say freight {want.lower()}",
                rating=Rating.MISMATCH, severity=Severity.IMPORTANT, observations=[obs(doc, ft)],
                why=f"on a {ctx.label(doc)} the freight is shown as {want.lower()}",
                action=f"Ask {ctx.issuer(doc)} to confirm or correct the freight terms.", corrects=ctx.issuer(doc),
                fix_to=want))
    return out


# ============ FOB checklist ============
def check_fob(ctx: Ctx) -> list[Finding]:
    out: list[Finding] = []
    words = [w.upper() for w in ctx.rules.fob_checklist.get("incoterms", [])]
    terms = [f.value.upper() for d in ctx.docs for f in usable(d, "INCOTERMS")]
    if not any(re.search(rf"\b{re.escape(w)}\b", t) for w in words for t in terms):
        return out
    for exp in ctx.rules.fob_checklist.get("expected", []):
        e = type("E", (), exp)
        for doc in ctx.of_type(e.doc_type):
            f = _first(doc, e.field)
            if f is not None and e.value.upper() not in f.value.upper():
                out.append(Finding(
                    key=f"FOB|{e.field}|{ident(doc)}", check="FOB", group="money",
                    title=f"For an air import on FOB terms the {ctx.label(doc)} should say freight {e.value.lower()}",
                    rating=Rating.MISMATCH, severity=Severity.IMPORTANT, observations=[obs(doc, f)], why=e.why,
                    action=f"Ask {ctx.issuer(doc)} to confirm or correct the freight terms.", corrects=ctx.issuer(doc),
                    fix_to=e.value))
    return out


# ============ spelling ============
def check_spelling(ctx: Ctx) -> list[Finding]:
    out: list[Finding] = []
    for doc in ctx.docs:
        for issue in doc.spelling:
            out.append(Finding(
                key=f"SPELLING|{ident(doc)}|{norm_ref(issue['written'])}", check="SPELLING", group="identifiers",
                title=f"A word on the {ctx.label(doc)} is misspelt", rating=Rating.MISMATCH, severity=Severity.MINOR,
                observations=[Observation(doc.filename, doc.doc_type, issue.get("page", 1), "TEXT", issue["written"],
                                          issue.get("snippet", ""), doc.version_no)],
                differences=[f"'{issue['written']}' should read '{issue['suggested']}'"],
                why="a small spelling error; customs officers can query documents with spelling mistakes in place names",
                action=f"Ask {ctx.issuer(doc)} to correct the spelling.", fix_to=issue["suggested"], corrects=ctx.issuer(doc)))
    return out


# ============ documents still needed / could not be read ============
@dataclass
class Needed:
    label: str
    reason: str


def _same_ref(a: str, b: str) -> bool:
    return a == b or (min(len(a), len(b)) >= 6 and (a.startswith(b) or b.startswith(a)))


def needed_documents(ctx: Ctx) -> tuple[list[Needed], Optional[str]]:
    needed: list[Needed] = []
    asked_types: set[str] = set()
    for r in ctx.rules.references_other_documents:
        for doc in ctx.of_type(*r.doc_types):
            for f in usable(doc, r.field):
                key = norm_ref(f.value)
                if not any(d.doc_type == r.needs and d.doc_key and _same_ref(d.doc_key, key) for d in ctx.docs) \
                        and not any(r.needs in d.includes for d in ctx.docs):
                    needed.append(Needed(f"{r.label} {f.value}",
                                         f"it is quoted on the {ctx.label(doc)} (page {f.page}) but was not sent"))
                    asked_types.add(r.needs)
    modes = [m for m, types in ctx.rules.mode_signals.items() if any(d.doc_type in types for d in ctx.docs)]
    for m in modes:
        for t in ctx.rules.required_documents.get(m, []):
            if t not in asked_types and not ctx.of_type(t) and not any(t in d.includes for d in ctx.docs):
                needed.append(Needed(ctx.rules.label(t), "it is needed to finish checking the transport documents "
                                                        "against the goods and the values"))
                asked_types.add(t)
    seen, unique = set(), []
    for n in needed:
        if (n.label, n.reason) not in seen:
            seen.add((n.label, n.reason))
            unique.append(n)
    return unique, ("/".join(sorted(modes)) if modes else None)
