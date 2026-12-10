"""The cost calculation reply. Built from the structured result with fixed wording (Claude writes none of it).

Owner decisions: the reply goes to the sender only, plain English, verdict first, working shown, exact numbers,
signed "Regards, AdvantaaLogix". It never claims an approval (there is none).
"""
from __future__ import annotations

from typing import Optional

from .cost_engine import CostResult, Flag, Line, Scenario, _fx
from .replies import SIGNATURE

SHIPMENT_FIELDS = (("CUSTOMER", "Customer"), ("COMMODITY", "Commodity"), ("ORIGIN", "Origin"),
                   ("LOADING_PORT", "Loading port or airport"), ("DESTINATION", "Destination"),
                   ("DELIVERY_ADDRESS", "Delivery address"), ("GROSS_WEIGHT", "Gross weight"), ("PACKAGES", "Packages"),
                   ("VOLUME", "Volume"), ("READY_DATE", "Cargo ready date"), ("INCOTERM", "Incoterm"))

FOOTER = (
    "These rates apply only to this shipment. They come from your email, its attachments and earlier messages in this "
    "thread. Nothing was taken from any other shipment or from a stored rate sheet.\n"
    "This calculation was made by the agent and checked by a second, separate calculation. Nobody has approved it. "
    "Nothing was sent to anyone else."
)


def _verdict(result: CostResult) -> str:
    if result.state == "FULL":
        return "Here is the cost calculation. Every charge in your email has a rate and is added up."
    if result.state == "PARTIAL":
        return ("This is a partial cost calculation. I added up the charges that have a rate, but some information is "
                "missing, so the total is not complete (see \"What I need from you\").")
    return "I could not calculate a cost yet. I need more information from you (see below)."


def _line_text(ln: Line) -> list[str]:
    basis = f" ({ln.basis})" if ln.basis else ""
    slab = f" [{ln.slab}]" if ln.slab else ""
    if ln.state == "CALCULATED":
        out = [f"- {ln.description}{slab}{basis}: {ln.working} -> {_fx(ln.total, ln.currency)}"]
        if ln.note:
            out.append(f"    Note: {ln.note}.")
    else:
        out = [f"- {ln.description}{slab}{basis}: {ln.note}"]
    if ln.source:
        out.append(f"    Source: {ln.source}")
    return out


def _held_text(held: list[Line]) -> list[str]:
    """Charges that were not added. Charges held back for the SAME reason are explained once, then listed together
    (owner 2026-12-08: do not repeat the same sentence for every charge)."""
    groups: dict[str, list[Line]] = {}
    for ln in held:
        groups.setdefault(ln.note, []).append(ln)
    out: list[str] = []
    for note, lines in groups.items():
        if len(lines) == 1:
            out += _line_text(lines[0])
            continue
        out.append(f"- {note[:1].upper() + note[1:]}. This applies to {len(lines)} charges:")
        out += [f"    {ln.description}" + (f" ({ln.rate_text})" if ln.rate_text else "") for ln in lines]
        places = list(dict.fromkeys(ln.source.split(': "')[0] for ln in lines if ln.source))
        if places:
            out.append("    Source: " + "; ".join(places))
    return out


def _mode_text(mode: str) -> str:
    """AIR-EXW -> 'Air, ex works (EXW)'; unknown parts are named as not known."""
    parts = mode.split("-")
    words = {"AIR": "air", "SEA": "sea", "FCL": "full container (FCL)", "LCL": "shared container (LCL)",
             "EXW": "ex works (EXW)", "FOB": "FOB"}
    shown = [words.get(p, "") for p in parts]
    missing = []
    if parts[0] == "UNKNOWN":
        missing.append("air or sea not known")
    if "UNKNOWN" in parts[1:]:
        missing.append("full or shared container not known")
    if parts[-1] == "ANY":
        missing.append("EXW or FOB not stated")
    return ", ".join(s for s in shown if s) + (("; " if any(shown) else "") + "; ".join(missing) if missing else "")


def _scenario_text(sc: Scenario, result: CostResult, facts_shown: bool) -> list[str]:
    out: list[str] = []
    title = f"OPTION: {sc.name}" if sc.name else "CALCULATION"
    out += [title, "-" * len(title)]
    if sc.mode is None:
        out.append("I could not tell the type of shipment, so no cost is calculated for this one.")
        out += [f"- {q}" for q in sc.questions]
        return out
    # Short line (owner 2026-12-08): the type, plus only the reason air or sea was chosen, e.g. "(air waybill found)".
    why = [w.split("(", 1)[1].rstrip(")") for w in sc.mode_working if w.startswith(("by air (", "by sea ("))]
    out.append(f"Type of shipment: {_mode_text(sc.mode)}" + (f" ({'; '.join(why)})" if why else ""))
    if facts_shown:
        out.append("")
        out.append("Shipment details found in your email:")
        for key, label in SHIPMENT_FIELDS:
            fact = result.facts.get(key)
            out.append(f"- {label}: {fact.value if fact else 'Not found'}")
    if sc.quantity_working:
        out += ["", "Quantities (working):"] + [f"- {w}" for w in sc.quantity_working]
    for section in ("Origin", "Freight", "Destination", "Other"):
        lines = [ln for ln in sc.lines if ln.section == section and ln.state in ("CALCULATED",)]
        if lines:
            out += ["", f"{section} charges:"]
            for ln in lines:
                out += _line_text(ln)
    if sc.totals:
        out += ["", "Totals (each currency on its own):"]
        for cur in sorted(sc.totals):
            out.append(f"- Total {cur}: {_fx(sc.totals[cur], cur)}")
        for g in sc.gst:
            out.append(f"- GST in {g.currency}: {g.working}")
            out.append(f"- Total {g.currency} with GST: {_fx(sc.totals[g.currency] + g.amount, g.currency)}")
        if sc.gst_note:
            out.append(f"- {sc.gst_note}")
        for c in sc.converted:
            out.append(f"- Converted: {c}")
        if sc.grand_total:
            out.append(f"- Combined total in {sc.grand_total[0]} (using the exchange rate in your email): "
                       f"{_fx(sc.grand_total[1], sc.grand_total[0])}")
    actuals = [ln for ln in sc.lines if ln.state == "AT_ACTUALS"]
    if actuals:
        out += ["", "At actuals, not added to the total:"]
        for ln in actuals:
            out += _line_text(ln)
    held = [ln for ln in sc.lines if ln.state in ("NOT_COMPUTED", "EXCLUDED")]
    if held:
        out += ["", "Not calculated or not added:"] + _held_text(held)
    need = list(sc.questions) + [f"Missing: {m}" for m in sc.missing_facts] + \
        [f"Missing charge: {m}. The email gives no rate for it." for m in sc.missing_charges]
    if need:
        out += ["", "What I need from you:"] + [f"- {n}" for n in need]
    if sc.not_quoted:
        out += ["", "Not quoted in your email (not added; please tell me if any of these apply):"] + \
               [f"- {n}" for n in sc.not_quoted]
    if sc.validity_text:
        out += ["", "Rate validity as written in your email: " + "; ".join(sc.validity_text)]
    else:
        out += ["", "Rate validity: not stated in your email."]
    flags = [f for f in sc.flags if f.kind != "INFO"] + [f for f in sc.flags if f.kind == "INFO"]
    if flags:
        out += ["", "Please check:"] + [f"- {f.text}" for f in flags]
    return out


def cost_text(result: CostResult, extra: Optional[list[str]] = None) -> str:
    out = [_verdict(result), ""]
    multi = len(result.scenarios) > 1
    for i, sc in enumerate(result.scenarios):
        out += _scenario_text(sc, result, facts_shown=(i == 0))
        out.append("")
    shared = [f for f in result.flags]
    if shared:
        out += ["General notes:"] + [f"- {f.text}" for f in shared] + [""]
    if multi:
        out += ["Each option above is calculated separately and the options are not added together.", ""]
    if result.sources:
        out += ["Rates were read from: " + "; ".join(result.sources) + ".", ""]
    if extra:
        out += extra
    out += [FOOTER, "", SIGNATURE]
    return "\n".join(out) + "\n"


def cost_unreadable_text() -> str:
    return ("I could not calculate the shipment cost because I could not read the request reliably enough.\n\n"
            "Nothing was calculated and nothing was sent to anyone else. Please send the rates again as text in the email "
            f"or as a clear attachment, or ask a colleague to calculate it.\n\n{SIGNATURE}\n")


def cost_check_failed_text(problems: list[str]) -> str:
    items = "\n".join(f"- {p}" for p in problems[:8])
    return ("I did not send a calculation because my second, separate check did not agree with the first.\n\n"
            f"What did not agree:\n{items}\n\n"
            "A person should calculate this one. Nothing was sent to anyone else.\n\n" + SIGNATURE + "\n")


__all__ = ["cost_text", "cost_unreadable_text", "cost_check_failed_text", "Flag"]
