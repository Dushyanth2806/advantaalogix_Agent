"""Arithmetic checks. Python re-computes everything exactly (fractions, never rounded) and shows the working.

A figure on a document that is just our exact value written with fewer decimals is reported as
"Usually normal - please confirm (the document rounds its figures)" with both numbers, never as a match.
Where a rule that is not in the document would be needed (the airline's rounding rule, the insurer's GST), the
result is UNABLE_TO_DETERMINE and says so; nothing is assumed.
"""
from __future__ import annotations

from dataclasses import replace
from fractions import Fraction
from typing import Optional

from ..models.enums import Rating, Severity
from .checks_common import Ctx, fmt_date, ident, number, obs, row_text, to_cm, usable
from .docdata import DocData
from .exact import ParsedNumber, compare_half_up, compare_printed, format_exact, parse_number
from .findings import Finding, Observation
from .normalize import parse_volume_m3, parse_weight_kg, words_to_number

NORMAL = Rating.USUALLY_NORMAL_PLEASE_CONFIRM
ROUNDS = "the document rounds its figures (both numbers are shown)"


def _fx(value: Fraction, currency: Optional[str] = None, unit: Optional[str] = None, md: int = 0) -> str:
    return format_exact(value, currency=currency, unit=unit, min_decimals=md)


def _val(doc: DocData, name: str) -> Optional[ParsedNumber]:
    f = next(iter(usable(doc, name)), None)
    return number(f) if f else None


def _first(doc: DocData, name):
    return next(iter(usable(doc, name)), None)


def _row_obs(doc: DocData, row: dict, label: str) -> Observation:
    return Observation(doc.filename, doc.doc_type, row.get("page", 1), label, row_text(row),
                       row.get("snippet", ""), doc.version_no)


def _judge(printed_text: str, exact: Fraction) -> str:
    return compare_printed(printed_text, exact)


def _judge_money(printed_text: str, exact: Fraction) -> str:
    """Printed invoice amounts: the document's figure is right when it is ours rounded half up (owner 2026-12-09)."""
    return compare_half_up(printed_text, exact)


# ============ invoice / PO lines and totals ============
def check_lines_and_totals(ctx: Ctx) -> list[Finding]:
    out: list[Finding] = []
    for doc in ctx.docs:
        if not doc.line_items:
            continue
        bad_lines, rounded_lines, observations, amounts = [], [], [], []
        all_amounts = True
        for n, row in enumerate(doc.line_items, start=1):
            q, p, a = (parse_number(row.get(k) or "") for k in ("quantity", "unit_price", "amount"))
            if a is not None:
                amounts.append((n, a))
            else:
                all_amounts = False
            if q is None or p is None or a is None:
                continue
            exact = q.value * p.value
            line = row.get("line_no") or str(n)
            work = f"line {line}: {q.text} x {p.text} = {_fx(exact, a.currency or p.currency, md=2)}; the document shows {row['amount']}"
            verdict = _judge_money(row["amount"], exact)
            if verdict == "DIFFERENT":
                bad_lines.append(work)
                observations.append(_row_obs(doc, row, f"line {line}"))
            elif verdict == "ROUNDED":
                rounded_lines.append(work)
        label = ctx.label(doc)
        if bad_lines:
            out.append(Finding(
                key=f"ARITH|lines|{ident(doc)}", check="ARITHMETIC", group="money",
                title=f"On the {label}, a line amount is not quantity times price", rating=Rating.MISMATCH,
                severity=Severity.IMPORTANT, observations=observations, working=bad_lines,
                why="an amount that does not follow from quantity and price means the invoice total cannot be trusted",
                action=f"Ask {ctx.issuer(doc)} to correct the line or explain it.", corrects=ctx.issuer(doc)))
        if rounded_lines:
            out.append(Finding(
                key=f"ARITH|lines_rounded|{ident(doc)}", check="ARITHMETIC", group="money",
                title=f"On the {label}, a line amount is our exact figure shown with fewer decimals", rating=NORMAL,
                severity=Severity.MINOR, working=rounded_lines, normal_reason=ROUNDS,
                why="exact and printed amounts can differ in the last digits", action="Please confirm."))
        total_name = {"COMMERCIAL_INVOICE": "INVOICE_TOTAL", "PURCHASE_ORDER": "PO_TOTAL"}.get(doc.doc_type)
        total_field = _first(doc, total_name) if total_name else None
        if total_field is not None and all_amounts and amounts:
            total = sum((a.value for _, a in amounts), Fraction(0))
            cur = amounts[0][1].currency or number(total_field).currency
            verdict = _judge_money(total_field.value, total)
            rounded_lines_total = None
            if verdict == "DIFFERENT":                      # the printed lines may each be rounded; the total can follow the exact products
                products = [parse_number(r.get("quantity") or "") for r in doc.line_items], [parse_number(r.get("unit_price") or "") for r in doc.line_items]
                if all(x is not None for x in products[0] + products[1]):
                    exact_total = sum((q.value * u.value for q, u in zip(*products)), Fraction(0))
                    if _judge_money(total_field.value, exact_total) in ("EXACT", "ROUNDED"):
                        verdict, rounded_lines_total = "ROUNDED", exact_total
            if verdict != "EXACT":
                working = [" + ".join(_fx(a.value, md=2) for _, a in amounts) + f" = {_fx(total, cur, md=2)}",
                           f"the document shows {total_field.value}"]
                if rounded_lines_total is not None:
                    working.append(f"the exact sum of quantity x price for every line is {_fx(rounded_lines_total, cur)}, which the "
                                   "document's total shows with fewer decimals; each printed line amount is rounded on its own, "
                                   "so the printed lines add up to a slightly different figure")
                out.append(Finding(
                    key=f"ARITH|total|{ident(doc)}", check="ARITHMETIC", group="money",
                    title=(f"The {label} total is not the sum of its lines" if verdict == "DIFFERENT"
                           else f"The {label} total is our exact sum shown with fewer decimals"),
                    rating=Rating.MISMATCH if verdict == "DIFFERENT" else NORMAL,
                    severity=Severity.IMPORTANT if verdict == "DIFFERENT" else Severity.MINOR,
                    observations=[obs(doc, total_field)], working=working,
                    normal_reason=ROUNDS if verdict == "ROUNDED" else "",
                    why="the total is what is paid and declared to customs",
                    action=f"Ask {ctx.issuer(doc)} to correct the total or the lines.", corrects=ctx.issuer(doc)))
    return out


def check_amount_in_words(ctx: Ctx) -> list[Finding]:
    out: list[Finding] = []
    for doc in ctx.docs:
        words = _first(doc, "AMOUNT_IN_WORDS")
        total = _first(doc, "INVOICE_TOTAL") or _first(doc, "PO_TOTAL")
        if words is None or total is None:
            continue
        result = words_to_number(words.value)
        label = ctx.label(doc)
        if result is None:
            out.append(Finding(key=f"ARITH|words|{ident(doc)}", check="ARITHMETIC", group="money",
                               title=f"The amount in words on the {label} could not be read as a number",
                               rating=Rating.UNABLE_TO_DETERMINE, severity=Severity.MINOR,
                               observations=[obs(doc, words), obs(doc, total)],
                               why="the amount in words should equal the amount in figures",
                               action="Please read it and confirm it equals the figure."))
            continue
        figure = number(total)
        if figure is not None and figure.value != result.value and \
                Fraction(int(figure.value)) == result.value and figure.value > result.value:
            out.append(Finding(
                key=f"ARITH|words|{ident(doc)}", check="ARITHMETIC", group="money",
                title=f"The amount in words on the {label} leaves out the part after the decimal point", rating=NORMAL,
                severity=Severity.MINOR, observations=[obs(doc, words), obs(doc, total)],
                working=[f"in words: {_fx(Fraction(result.value))}", f"in figures: {total.value}",
                         f"the figure is {_fx(figure.value - result.value, md=2)} more than the words"],
                normal_reason="the words often give only the whole amount (the figures are not rounded here: both are shown)",
                why="a bank or customs may query words and figures that differ", action="Please confirm."))
        elif figure is not None and figure.value != result.value:
            out.append(Finding(
                key=f"ARITH|words|{ident(doc)}", check="ARITHMETIC", group="money",
                title=f"The amount in words on the {label} does not equal the amount in figures",
                rating=Rating.MISMATCH, severity=Severity.IMPORTANT, observations=[obs(doc, words), obs(doc, total)],
                working=[f"in words: {_fx(Fraction(result.value))}", f"in figures: {total.value}"],
                why="a bank or customs may refuse a document whose words and figures differ",
                action=f"Ask {ctx.issuer(doc)} to correct it.", corrects=ctx.issuer(doc)))
        for written, meant in result.typos:
            out.append(Finding(
                key=f"SPELLING|words|{ident(doc)}|{written}", check="SPELLING", group="money",
                title=f"A word in the amount in words on the {label} is misspelt", rating=Rating.MISMATCH,
                severity=Severity.MINOR,
                observations=[Observation(doc.filename, doc.doc_type, words.page, "TEXT", written, words.snippet, doc.version_no)],
                differences=[f"'{written}' should read '{meant}'"], why="a small spelling error, but it is on a financial document",
                action=f"Ask {ctx.issuer(doc)} to correct the spelling.", fix_to=meant, corrects=ctx.issuer(doc)))
    return out


# ============ insurance ============
def _currency_of(doc: DocData, n: ParsedNumber) -> Optional[str]:
    """The currency written with the number, else the document's single CURRENCY value, else unknown."""
    if n.currency:
        return n.currency
    found = {c.value.strip().upper() for c in usable(doc, "CURRENCY")}
    return next(iter(found)) if len(found) == 1 else None


def check_insurance(ctx: Ctx) -> list[Finding]:
    out: list[Finding] = []
    invoices = [d for d in ctx.of_type("COMMERCIAL_INVOICE") if _first(d, "INVOICE_TOTAL")]
    for policy in ctx.of_type("INSURANCE_POLICY"):
        insured = _first(policy, "SUM_INSURED")
        if insured is None or not invoices:
            continue
        quoted = _first(policy, "INVOICE_NO")
        invoice = next((d for d in invoices if quoted and d.doc_key and d.doc_key in "".join(
            c for c in quoted.value.upper() if c.isalnum())), invoices[0] if len(invoices) == 1 else None)
        if invoice is None:
            continue
        total_f = _first(invoice, "INVOICE_TOTAL")
        inv_n, sum_n = number(total_f), number(insured)
        if inv_n is None or sum_n is None:
            continue
        # A bare number takes its currency from the document's own CURRENCY value, when there is exactly one.
        inv_cur = _currency_of(invoice, inv_n)
        policy_cur = {c.value.strip().upper() for c in usable(policy, "CURRENCY")}
        sum_cur = _currency_of(policy, sum_n)
        if inv_cur and sum_cur is None:                       # never assume the policy uses the invoice's currency
            out.append(Finding(key=f"ARITH|insured|{ident(policy)}", check="ARITHMETIC", group="money",
                               title="The currency of the sum insured is not clear, so it cannot be checked against the invoice",
                               rating=Rating.UNABLE_TO_DETERMINE, severity=Severity.IMPORTANT,
                               observations=[obs(invoice, total_f), obs(policy, insured)],
                               why="the policy shows the amount without saying which single currency it is in"
                               + (f" (it names {', '.join(sorted(policy_cur))})" if len(policy_cur) > 1 else ""),
                               action="Please confirm the currency and the exchange rate used by the insurer."))
            continue
        inv_n, sum_n = replace(inv_n, currency=inv_cur), replace(sum_n, currency=sum_cur)
        if inv_n.currency and sum_n.currency and inv_n.currency != sum_n.currency:
            out.append(Finding(key=f"ARITH|insured|{ident(policy)}", check="ARITHMETIC", group="money",
                               title="The sum insured and the invoice are in different currencies",
                               rating=Rating.UNABLE_TO_DETERMINE, severity=Severity.IMPORTANT,
                               observations=[obs(invoice, total_f), obs(policy, insured)],
                               why="the sum insured cannot be checked against the invoice value",
                               action="Please confirm the exchange rate used by the insurer."))
            continue
        pct = Fraction(str(ctx.settings.insurance_cover_percent)) / 100
        expected = inv_n.value * pct
        if sum_n.value == expected:
            continue
        diff = sum_n.value - expected
        cur = sum_n.currency or inv_n.currency
        small = abs(diff) <= expected / 100
        out.append(Finding(
            key=f"ARITH|insured|{ident(policy)}", check="ARITHMETIC", group="money",
            title="The sum insured is not 110% of the invoice value" if ctx.settings.insurance_cover_percent == 110
            else f"The sum insured is not {ctx.settings.insurance_cover_percent}% of the invoice value",
            rating=Rating.MISMATCH, severity=Severity.MINOR if small else Severity.IMPORTANT,
            observations=[obs(invoice, total_f), obs(policy, insured)],
            working=[f"invoice value {_fx(inv_n.value, cur, md=2)} x {ctx.settings.insurance_cover_percent}% = {_fx(expected, cur, md=2)}",
                     f"sum insured on the policy: {_fx(sum_n.value, cur, md=2)}",
                     f"difference: {_fx(diff, cur, md=2)}"],
            why="an insured value that differs from the invoice basis can reduce a claim",
            action=f"Ask {ctx.issuer(policy)} to confirm or correct the sum insured.", corrects=ctx.issuer(policy)))
    return out


def check_premium(ctx: Ctx) -> list[Finding]:
    out: list[Finding] = []
    for policy in ctx.of_type("INSURANCE_POLICY"):
        total_f = _first(policy, "PREMIUM_TOTAL")
        marine, war = _val(policy, "PREMIUM_MARINE"), _val(policy, "PREMIUM_WAR")
        if total_f is None or marine is None or war is None:
            continue
        total = number(total_f)
        stamp, gst_amount, gst_rate = (_val(policy, n) for n in ("STAMP_DUTY", "GST_AMOUNT", "GST_RATE"))
        base = marine.value + war.value
        cur = total.currency or marine.currency
        working = [f"marine {marine.text} + war {war.text} = {_fx(base, cur, md=2)}"]
        gst = gst_amount.value if gst_amount else (base * gst_rate.value / 100 if gst_rate else None)
        obs_list = [obs(policy, total_f)]
        if gst is None:
            known_extra = stamp.value if stamp else Fraction(0)
            gap = total.value - base
            unexplained = gap - known_extra
            working += [f"premium total stated: {total_f.value}", f"total minus marine and war = {_fx(gap, cur, md=2)}",
                        (f"minus stamp duty {_fx(stamp.value, cur, md=2)} leaves {_fx(unexplained, cur, md=2)} that the policy does not explain"
                         if stamp else f"{_fx(gap, cur, md=2)} is not explained by the policy")]
            if base != 0:
                working.append(f"that is {_fx(unexplained / base * 100, unit='%')} of marine plus war; the policy prints no GST rate or amount")
            out.append(Finding(
                key=f"ARITH|premium|{ident(policy)}", check="ARITHMETIC", group="money",
                title="The insurer's premium total could not be reproduced", rating=Rating.UNABLE_TO_DETERMINE,
                severity=Severity.MINOR, observations=obs_list, working=working,
                why="the policy does not show how the tax and charges were calculated",
                action=f"Please ask {ctx.issuer(policy)} for the premium breakdown.", corrects=ctx.issuer(policy)))
            continue
        rebuilt = base + gst + (stamp.value if stamp else Fraction(0))
        working.append(f"+ GST {_fx(gst, cur)}" + (f" + stamp duty {stamp.text}" if stamp else "") +
                       f" = {_fx(rebuilt, cur, md=2)}; the policy shows {total_f.value}")
        if rebuilt != total.value:
            out.append(Finding(
                key=f"ARITH|premium|{ident(policy)}", check="ARITHMETIC", group="money",
                title="The premium total is not the sum of its parts", rating=Rating.MISMATCH,
                severity=Severity.MINOR, observations=obs_list, working=working,
                why="the premium charged should equal marine, war, tax and duty added up",
                action=f"Ask {ctx.issuer(policy)} to correct or explain it.", corrects=ctx.issuer(policy)))
    return out


# ============ dimensions, volume, chargeable weight, freight ============
UNIT_NOT_STATED = ("the document does not state the unit of the package sizes, so centimetres is assumed "
                   "(the usual unit on waybills and packing lists)")


def _volume_cm3(doc: DocData) -> Optional[tuple[Fraction, list[str], bool]]:
    """Total volume from all dimension groups in cm3, with the working and whether the unit had to be assumed.
    None unless every group is complete."""
    if not doc.dimensions:
        return None
    total, lines, assumed = Fraction(0), [], False
    for g in doc.dimensions:
        sides = [parse_number(g.get(k) or "") for k in ("length", "width", "height")]
        pieces = parse_number(g.get("pieces") or "")
        if any(s is None for s in sides) or pieces is None or g.get("_unverified"):
            return None
        unit = (g.get("unit") or "").strip()
        if not unit:
            assumed, unit = True, "cm"
        cm = [to_cm(s.value, unit) for s in sides]
        if any(c is None for c in cm):
            return None
        part = cm[0] * cm[1] * cm[2] * pieces.value
        total += part
        lines.append(f"{sides[0].text} x {sides[1].text} x {sides[2].text} {unit} x {pieces.text} piece(s) = {_fx(part)} cm3")
    return total, lines, assumed


def check_volume_and_chargeable(ctx: Ctx) -> list[Finding]:
    out: list[Finding] = []
    divisor = Fraction(str(ctx.settings.default_volumetric_divisor))
    for dims_doc in ctx.docs:
        computed = _volume_cm3(dims_doc)
        if computed is None:
            continue
        cm3, lines, assumed = computed
        m3 = cm3 / 1_000_000
        working_vol = lines + [f"total {_fx(cm3)} cm3 = {_fx(m3, unit='m3')}"]
        assumption = [f"note: {UNIT_NOT_STATED}"] if assumed else []
        dim_obs = Observation(dims_doc.filename, dims_doc.doc_type, dims_doc.dimensions[0].get("page", 1), "DIMENSIONS",
                              "; ".join(f"{g['length']} x {g['width']} x {g['height']} {g.get('unit') or ''}"
                                        f" x {g.get('pieces')} piece(s)" for g in dims_doc.dimensions),
                              dims_doc.dimensions[0].get("snippet", ""), dims_doc.version_no)
        for doc in ctx.docs:
            vol_f = _first(doc, "VOLUME")
            if vol_f is None:
                continue
            q = parse_volume_m3(vol_f.value)
            verdict = _judge(vol_f.value, m3) if q else "DIFFERENT"
            if verdict == "EXACT":
                continue
            undecided = verdict == "DIFFERENT" and assumed          # a different volume could just mean another unit
            out.append(Finding(
                key=f"ARITH|volume|{ident(dims_doc)}|{ident(doc)}", check="ARITHMETIC", group="goods",
                title=(f"The volume on the {ctx.label(doc)} is our exact volume shown with fewer decimals"
                       if verdict == "ROUNDED" else f"The volume on the {ctx.label(doc)} does not match the package sizes"),
                rating=NORMAL if verdict == "ROUNDED" else (Rating.UNABLE_TO_DETERMINE if undecided else Rating.MISMATCH),
                severity=Severity.MINOR if (verdict == "ROUNDED" or undecided) else Severity.IMPORTANT,
                observations=[dim_obs, obs(doc, vol_f)],
                working=working_vol + [f"the {ctx.label(doc)} shows {vol_f.value}"] + assumption,
                normal_reason=ROUNDS if verdict == "ROUNDED" else "",
                why="volume affects the chargeable weight and the freight",
                action=f"Ask {ctx.issuer(doc)} to correct the volume." if verdict != "ROUNDED" else "Please confirm.",
                corrects=ctx.issuer(doc) if verdict != "ROUNDED" else None))
        # chargeable weight on the same document as the dimensions
        gross_f, charge_f = _first(dims_doc, "GROSS_WEIGHT"), _first(dims_doc, "CHARGEABLE_WEIGHT")
        if gross_f is None or charge_f is None:
            continue
        gross = parse_weight_kg(gross_f.value)
        if gross is None:
            continue
        volumetric = cm3 / divisor
        exact = max(gross.value, volumetric)
        verdict = _judge(charge_f.value, exact)
        if verdict == "EXACT":
            continue
        working = working_vol[:-1] + [
            f"volumetric weight = {_fx(cm3)} / {_fx(divisor)} = {_fx(volumetric, unit='kg')}"
            f" (divisor {_fx(divisor)}: the document states none, so the standard default is used)",
            f"gross weight {gross_f.value}",
            f"chargeable weight = the larger of the two = {_fx(exact, unit='kg')}",
            f"the document shows {charge_f.value}"] + assumption
        out.append(Finding(
            key=f"ARITH|chargeable|{ident(dims_doc)}", check="ARITHMETIC", group="goods",
            title=("The chargeable weight is our exact figure shown with fewer decimals" if verdict == "ROUNDED"
                   else "The chargeable weight cannot be reproduced exactly"),
            rating=NORMAL if verdict == "ROUNDED" else Rating.UNABLE_TO_DETERMINE,
            severity=Severity.MINOR, observations=[dim_obs, obs(dims_doc, gross_f), obs(dims_doc, charge_f)],
            working=working, normal_reason=ROUNDS if verdict == "ROUNDED" else "",
            why="freight is charged on the chargeable weight",
            action=("Please confirm." if verdict == "ROUNDED" else
                    "The airline's rounding rule is not known; please confirm with the airline.")))
    return out


def check_freight(ctx: Ctx) -> list[Finding]:
    out: list[Finding] = []
    for doc in ctx.docs:
        rate, weight, freight = (_val(doc, n) for n in ("RATE_PER_KG", "CHARGEABLE_WEIGHT", "FREIGHT_AMOUNT"))
        if rate is None or weight is None or freight is None:
            continue
        exact = rate.value * weight.value
        cur = freight.currency or rate.currency
        if _judge(_first(doc, "FREIGHT_AMOUNT").value, exact) != "EXACT":
            out.append(Finding(
                key=f"ARITH|freight|{ident(doc)}", check="ARITHMETIC", group="money",
                title=f"The freight on the {ctx.label(doc)} is not rate times chargeable weight", rating=Rating.MISMATCH,
                severity=Severity.IMPORTANT, observations=[obs(doc, _first(doc, "FREIGHT_AMOUNT"))],
                working=[f"{rate.text} x {weight.text} = {_fx(exact, cur, md=2)}", f"the document shows {freight.text}"],
                why="the freight charged must follow from the rate and the weight",
                action=f"Ask {ctx.issuer(doc)} to correct it.", corrects=ctx.issuer(doc)))
        other, total = _val(doc, "OTHER_CHARGES_TOTAL"), _val(doc, "TOTAL_PREPAID") or _val(doc, "TOTAL_COLLECT")
        if other is not None and total is not None:
            rebuilt = freight.value + other.value
            if rebuilt != total.value:
                out.append(Finding(
                    key=f"ARITH|freight_total|{ident(doc)}", check="ARITHMETIC", group="money",
                    title=f"The total charges on the {ctx.label(doc)} are not freight plus other charges",
                    rating=Rating.MISMATCH, severity=Severity.IMPORTANT,
                    working=[f"freight {freight.text} + other charges {other.text} = {_fx(rebuilt, cur, md=2)}",
                             f"the document shows {total.text}"],
                    why="the total is what is charged", action=f"Ask {ctx.issuer(doc)} to correct it.",
                    corrects=ctx.issuer(doc)))
    return out


def check_container_totals(ctx: Ctx) -> list[Finding]:
    out: list[Finding] = []
    for doc in ctx.docs:
        rows = [c for c in doc.containers if not c.get("_unverified")]
        if len(rows) < 2:
            continue
        for label, key, field, parse in (("packages", "packages", "PACKAGES", lambda t: parse_number(t)),
                                         ("gross weight", "gross_weight", "GROSS_WEIGHT", parse_weight_kg),
                                         ("volume", "volume", "VOLUME", parse_volume_m3)):
            parts = [parse(c.get(key) or "") for c in rows]
            stated = _first(doc, field)
            if stated is None or any(p is None for p in parts):
                continue
            values = [p.value for p in parts]
            total = sum(values, Fraction(0))
            verdict = _judge(stated.value, total)
            if verdict == "EXACT":
                continue
            unit = {"packages": None, "gross weight": "kg", "volume": "m3"}[label]
            out.append(Finding(
                key=f"ARITH|containers_{key}|{ident(doc)}", check="ARITHMETIC", group="goods",
                title=(f"The total {label} on the {ctx.label(doc)} is our exact sum shown with fewer decimals"
                       if verdict == "ROUNDED" else f"The total {label} on the {ctx.label(doc)} is not the sum of the containers"),
                rating=NORMAL if verdict == "ROUNDED" else Rating.MISMATCH,
                severity=Severity.MINOR if verdict == "ROUNDED" else Severity.IMPORTANT, observations=[obs(doc, stated)],
                working=[" + ".join(_fx(v) for v in values) + f" = {_fx(total, unit=unit)}", f"the document shows {stated.value}"],
                normal_reason=ROUNDS if verdict == "ROUNDED" else "", why=f"the {label} total should add up",
                action=f"Ask {ctx.issuer(doc)} to correct it." if verdict != "ROUNDED" else "Please confirm.",
                corrects=ctx.issuer(doc) if verdict != "ROUNDED" else None))
    return out


def _line_names(labels: list[str]) -> str:
    """'Line 16' / 'Lines 1-5' / 'Lines 1, 2 and 16'. Consecutive plain numbers are shown as a range."""
    nums = [int(x) for x in labels if x.isdigit()]
    if len(nums) == len(labels) and len(nums) >= 3 and nums == list(range(nums[0], nums[0] + len(nums))):
        return f"Lines {nums[0]}-{nums[-1]}"
    if len(labels) == 1:
        return f"Lines {labels[0]}" if "-" in labels[0] else f"Line {labels[0]}"
    return "Lines " + ", ".join(labels[:-1]) + " and " + labels[-1]


def _gap_insights(gaps: list[tuple[str, Fraction]], right: list[str]) -> list[str]:
    """What the pattern of differences tells us, from the exact differences (nothing is rounded or guessed)."""
    out: list[str] = []
    groups: dict[Fraction, list[str]] = {}
    for label, gap in gaps:
        groups.setdefault(gap, []).append(label)
    for gap, labels in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        more = "an additional" if gap > 0 else "less by"
        each = " each" if len(labels) > 1 else ""
        out.append(f"{_line_names(labels)} {'have' if (len(labels) > 1 or '-' in labels[0]) else 'has'} {more} {_fx(abs(gap), unit='kg')}{each}.")
    if gaps and right:
        out.append(f"{_line_names(right)} {'are' if (len(right) > 1 or '-' in right[0]) else 'is'} calculated correctly.")
    return out


def check_packing_rows(ctx: Ctx) -> list[Finding]:
    out: list[Finding] = []
    for doc in ctx.docs:
        rows = doc.line_items
        if not rows:
            continue
        bad, row_obs = [], []
        gaps: list[tuple[str, Fraction]] = []      # (line label, shown minus exact) for the lines that do not match
        right: list[str] = []                       # labels of the lines that do match
        for n, row in enumerate(rows, start=1):
            c, uw, lw = (parse_number(row.get(k) or "") for k in ("count", "unit_weight", "line_weight"))
            if c is None or uw is None or lw is None:
                continue
            exact = c.value * uw.value
            label = str(row.get('line_no') or n)
            if _judge(row["line_weight"], exact) == "EXACT":
                right.append(label)
            else:
                gaps.append((label, lw.value - exact))
            if _judge(row["line_weight"], exact) != "EXACT":
                bad.append(f"line {row.get('line_no') or n}: {c.text} x {uw.text} = {_fx(exact, unit='kg')}; "
                           f"the document shows {row['line_weight']} for the line")
                row_obs.append(_row_obs(doc, row, f"line {row.get('line_no') or n}"))
        # no row-wise 'weight per carton x cartons' finding (owner 2026-12-09): weights are added column by column below
        weights = [parse_weight_kg(r.get("line_weight") or "") for r in rows]
        stated = _first(doc, "GROSS_WEIGHT")
        if stated is not None and rows and all(w is not None for w in weights):
            total = sum((w.value for w in weights), Fraction(0))
            sq = parse_weight_kg(stated.value)
            if sq is not None and _judge(stated.value, total) != "EXACT":
                out.append(Finding(
                    key=f"ARITH|packing_total|{ident(doc)}", check="ARITHMETIC", group="goods",
                    title=f"The total weight on the {ctx.label(doc)} is not the sum of its lines", rating=Rating.MISMATCH,
                    severity=Severity.IMPORTANT, observations=[obs(doc, stated)],
                    working=[" + ".join(_fx(w.value) for w in weights) + f" = {_fx(total, unit='kg')}",
                             f"the document shows {stated.value}"],
                    why="the total weight is declared to the airline and customs",
                    action=f"Ask {ctx.issuer(doc)} to correct it.", corrects=ctx.issuer(doc)))
    return out


_SINGLE_VALUED = ("INVOICE_TOTAL", "PO_TOTAL", "SUM_INSURED", "PREMIUM_TOTAL", "STAMP_DUTY", "GROSS_WEIGHT",
                  "PACKAGES", "PAYMENT_AMOUNT", "INVOICE_NO", "PO_NO", "POLICY_NO")


def check_internal_consistency(ctx: Ctx) -> list[Finding]:
    out: list[Finding] = []
    for doc in ctx.docs:
        for name in _SINGLE_VALUED:
            fields = usable(doc, name)
            distinct = {}
            for f in fields:
                n = number(f)
                distinct.setdefault(n.value if n and name not in ("INVOICE_NO", "PO_NO", "POLICY_NO") else "".join(
                    c for c in f.value.upper() if c.isalnum()), f)
            if len(distinct) > 1:
                shown = list(distinct.values())
                out.append(Finding(
                    key=f"INTERNAL|{name}|{ident(doc)}", check="INTERNAL", group="money",
                    title=f"The {ctx.label(doc)} states the {name.lower().replace('_', ' ')} in two different ways",
                    rating=Rating.MISMATCH, severity=Severity.MINOR, observations=[obs(doc, f) for f in shown],
                    why="a document should not contradict itself", action=f"Ask {ctx.issuer(doc)} to clarify.",
                    corrects=ctx.issuer(doc)))
    return out


def run_arithmetic(ctx: Ctx) -> list[Finding]:
    out: list[Finding] = []
    for fn in (check_lines_and_totals, check_amount_in_words, check_insurance, check_premium,
               check_volume_and_chargeable, check_freight, check_container_totals, check_packing_rows,
               check_internal_consistency):
        out += fn(ctx)
    return out
