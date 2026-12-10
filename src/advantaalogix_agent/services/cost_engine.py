"""Shipment cost calculation (use case 1). Python does every decision and every calculation; Claude only copied
the rates and facts out of the email thread (agents/cost_extractor.py).

Rules kept here (CLAUDE.md, docs/AGENT_WORKFLOW.md section 9):
- Everything is exact (fractions.Fraction). Nothing is rounded.
- No rate, GST rate, exchange rate, container count or weight is ever invented. Missing means it is listed.
- A later message in the same thread that revises a rate wins, and the change is reported.
- A different currency is never combined unless the email states an exchange rate.
- The result is checked by a second, independently written calculation (verify()).
"""
from __future__ import annotations

import datetime as dt
import json
import math
import re
from dataclasses import dataclass, field
from fractions import Fraction
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path
from typing import Optional

from .checks_common import to_cm
from .exact import currency_code, format_exact, parse_number
from .normalize import parse_volume_m3, parse_weight_kg

RULES_PATH = Path(__file__).resolve().parents[3] / "config" / "cost_rules.json"
NUMERIC_FACTS = {"GROSS_WEIGHT", "CHARGEABLE_WEIGHT", "VOLUME", "PACKAGES", "GST_RATE", "VOLUMETRIC_DIVISOR",
                 "LCL_MINIMUM", "ASSESSABLE_VALUE", "INSURED_VALUE"}


@lru_cache(maxsize=2)
def load_cost_rules(path: Optional[str] = None) -> dict:
    return json.loads(Path(path or RULES_PATH).read_text(encoding="utf-8"))


# ------------------------------------------------------------------ input
@dataclass
class Fact:
    name: str
    value: str
    message: int
    page: int = 1
    source: str = ""          # where it was written, for the report
    verified: bool = True


@dataclass
class Rate:
    idx: int
    description: str
    section: str = "Other"
    role: str = ""
    rate: str = ""
    currency: str = ""
    basis: str = ""
    minimum: str = ""
    slab: str = ""
    validity: str = ""
    taxable: str = ""
    option: str = ""
    at_actuals: str = ""
    message: int = 1
    page: int = 1
    source: str = ""
    verified: bool = True
    unverified_reason: str = ""


@dataclass
class Dim:
    length: str
    width: str
    height: str
    unit: str
    pieces: str
    message: int
    page: int
    source: str = ""


@dataclass
class Cont:
    count: str
    container_type: str
    message: int
    page: int
    source: str = ""


@dataclass
class Exch:
    from_currency: str
    to_currency: str
    rate: str
    message: int
    page: int = 1
    source: str = ""


@dataclass
class Flag:
    kind: str                 # MISSING | DUPLICATE | REVISED | CONFLICT | UNVERIFIED | EXPIRED | CURRENCY | TAX | ASSUMPTION | INFO
    text: str


@dataclass
class CostInput:
    facts: list[Fact] = field(default_factory=list)
    rates: list[Rate] = field(default_factory=list)
    dims: list[Dim] = field(default_factory=list)
    containers: list[Cont] = field(default_factory=list)
    exchanges: list[Exch] = field(default_factory=list)
    corpus: str = ""                              # all message text, quotes removed, for the air/sea/FCL/LCL/Incoterm words
    today: Optional[dt.date] = None
    default_divisor: Fraction = Fraction(6000)
    message_labels: dict[int, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)   # things Claude said were unclear
    default_currency: str = ""                       # used when no currency is written next to an amount (owner rule 2026-12-08: INR)
    type_hint: str = ""                              # AIR or SEA from the shipment's documents on file (air waybill / bill of lading), or ""


# ------------------------------------------------------------------ output
@dataclass
class Line:
    ref: int
    section: str
    description: str
    basis: str = ""
    slab: str = ""
    state: str = "CALCULATED"    # CALCULATED | AT_ACTUALS | NOT_QUOTED | NOT_COMPUTED | EXCLUDED
    qty: Optional[Fraction] = None
    qty_label: str = ""
    rate: Optional[Fraction] = None
    currency: Optional[str] = None
    minimum: Optional[Fraction] = None
    minimum_applied: bool = False
    total: Optional[Fraction] = None
    taxable: bool = False
    working: str = ""
    source: str = ""
    note: str = ""
    rate_text: str = ""
    currency_assumed: bool = False
    unit_assumed: bool = False


@dataclass
class GstResult:
    currency: str
    taxable_base: Fraction
    rate_percent: Fraction
    amount: Fraction
    working: str


@dataclass
class Scenario:
    name: str                                   # option label, "" when the email offers one option only
    mode: Optional[str] = None
    mode_working: list[str] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)       # what the sender must tell us
    quantity_working: list[str] = field(default_factory=list)
    missing_facts: list[str] = field(default_factory=list)
    lines: list[Line] = field(default_factory=list)
    not_quoted: list[str] = field(default_factory=list)      # typical charges the email does not give
    missing_charges: list[str] = field(default_factory=list)  # charges that must be rated but are not
    totals: dict[str, Fraction] = field(default_factory=dict)
    gst: list[GstResult] = field(default_factory=list)
    gst_note: str = ""
    converted: list[str] = field(default_factory=list)
    grand_total: Optional[tuple[str, Fraction]] = None
    flags: list[Flag] = field(default_factory=list)
    state: str = "CANNOT"                      # FULL | PARTIAL | CANNOT
    validity_text: list[str] = field(default_factory=list)

    @property
    def included(self) -> list[Line]:
        return [ln for ln in self.lines if ln.state == "CALCULATED"]


@dataclass
class CostResult:
    scenarios: list[Scenario]
    facts: dict[str, Fact]
    flags: list[Flag]
    state: str                                   # FULL | PARTIAL | CANNOT
    sources: list[str] = field(default_factory=list)


# ------------------------------------------------------------------ small helpers
def _fx(value: Fraction, cur: Optional[str] = None, unit: Optional[str] = None) -> str:
    """Exact text. Money gets at least two decimals (padding zeros is not rounding)."""
    return format_exact(value, currency=cur, unit=unit, min_decimals=2 if cur else 0)


def _n(text: str) -> str:
    return re.sub(r"[^a-z0-9%/]+", " ", (text or "").lower()).strip()


_NUM = r"(\d[\d,]*(?:\.\d+)?)"


_STYLE: ContextVar[Optional[str]] = ContextVar("decimal_style", default=None)
_DEFAULT_CUR: ContextVar[str] = ContextVar("default_currency", default="")


def decimal_style(corpus: str) -> Optional[str]:
    """DOT when the email writes decimals with a point (4.35) and never with a comma, COMMA for the opposite."""
    dot = re.search(r"\d\.\d{1,2}(?!\d)", corpus or "") or re.search(r"\d,\d{3}\.\d", corpus or "")
    comma = re.search(r"(?<![\d.])\d+,\d{1,2}(?![\d,])", corpus or "")
    if dot and not comma:
        return "DOT"
    if comma and not dot:
        return "COMMA"
    return None


def _num(text: str, cur: Optional[str] = None) -> Optional[Fraction]:
    """The number exactly. '3,500' could be 3500 or 3.5: it is read as 3500 only when the email's own style (decimals
    with a point) or the currency (INR never uses a decimal comma) settles it; otherwise None (the sender is asked)."""
    parsed = parse_number(text)
    if parsed is None:
        return None
    if parsed.ambiguous:
        if _STYLE.get() == "DOT" or (cur or parsed.currency) == "INR":
            return Fraction(parsed.text.replace(",", "").lstrip("-")) * (-1 if parsed.text.startswith("-") else 1)
        return None
    return parsed.value


# ------------------------------------------------------------------ mode
_SIGNALS = {
    "AIR": re.compile(r"\b(?:air|awb|mawb|hawb|airport|flight|airline|airfreight)\b", re.I),
    "SEA": re.compile(r"\b(?:sea|ocean|seafreight|container|containers|vessel|port|fcl|lcl|cbm|reefer|teu|feu|cfs)\b"
                      r"|(?<!\w)b/l(?!\w)|\bbill of lading\b|\b(?:20|40|45)\s*(?:ft|gp|hc|dc|rf)\b", re.I),
    "FCL": re.compile(r"\bfcl\b|\bfull container\b", re.I),
    "LCL": re.compile(r"\blcl\b|\bless than (?:a )?container\b", re.I),
    "EXW": re.compile(r"\bex[\s-]?works?\b|\bexw\b", re.I),
    "FOB": re.compile(r"\bfob\b|\bfree on board\b", re.I),
    "OTHER": re.compile(r"\b(?:cif|cfr|cnf|fca|fas|cpt|cip|dap|dpu|ddp|dat)\b", re.I),
}


def signals(text: str) -> set[str]:
    return {name for name, rx in _SIGNALS.items() if rx.search(text or "")}


def _pick(texts: list[str], a: str, b: str) -> tuple[Optional[str], bool]:
    """First text that names exactly one of a, b. (value, ambiguous): ambiguous means a text named both."""
    for text in texts:
        sig = signals(text)
        if a in sig and b in sig:
            return None, True
        if a in sig:
            return a, False
        if b in sig:
            return b, False
    return None, False


# Owner rule (2026-12-07): an air waybill (AWB) means air and a bill of lading (BL) means sea. Words such as "air" or
# "sea" in a file name or sheet title, a port, or CBM are weak: they only decide when nothing stronger is present.
_DECISIVE_AIR = re.compile(r"\b(?:awb|mawb|hawb|air\s*waybill|airway\s*bill|flight|airline|airfreight|air\s*freight|airport)\b", re.I)
_DECISIVE_SEA = re.compile(r"\b(?:containers?|vessel|seafreight|sea\s*freight|ocean|fcl|lcl|teu|feu|reefer)\b"
                           r"|(?<!\w)b/l(?!\w)|\bbill of lading\b|\b(?:20|40|45)\s*(?:ft|gp|hc|dc|rf)\b", re.I)


def _transport(option_text: str, fact_text: str, corpus: str, type_hint: str) -> tuple[Optional[str], bool, str]:
    """(AIR | SEA | None, ambiguous, how it was seen). The email's own statement first, then decisive words
    (AWB / BL), then the shipment's documents on file, then the weak words."""
    stated, amb = _pick([t for t in (option_text, fact_text) if t], "AIR", "SEA")
    if stated:
        return stated, False, ""
    air, sea = bool(_DECISIVE_AIR.search(corpus or "")), bool(_DECISIVE_SEA.search(corpus or ""))
    if air != sea:
        return ("AIR", False, "an air waybill or flight is in the documents") if air else                ("SEA", False, "a bill of lading, container or vessel is in the documents")
    if air and sea:
        return None, True, ""
    if type_hint in ("AIR", "SEA"):
        return type_hint, False, ("an air waybill is on file for this shipment" if type_hint == "AIR"
                                  else "a bill of lading is on file for this shipment")
    weak, amb2 = _pick([corpus] if corpus else [], "AIR", "SEA")
    return weak, amb2 or amb, ""


def detect_mode(option_text: str, facts: dict[str, Fact], corpus: str, has_containers: bool,
                has_volume_cargo: bool, type_hint: str = "") -> tuple[Optional[str], list[str], list[str]]:
    """(mode, how it was decided, questions to the sender). The mode is None while any part is unknown."""
    fact_text = " ".join(facts[k].value for k in ("TRANSPORT", "LOAD_TYPE", "INCOTERM") if k in facts)
    sources = [t for t in (option_text, fact_text, corpus) if t]
    how: list[str] = []
    questions: list[str] = []

    transport, amb, why = _transport(option_text, fact_text, corpus, type_hint)
    if transport is None:
        questions.append("Is this shipment by air or by sea? The email names both or neither. Until you tell me, only the "
                         "charges that need no weight, volume or container count are added."
                         if amb else "Is this shipment by air or by sea? The email does not say. Until you tell me, only the "
                         "charges that need no weight, volume or container count are added.")
    else:
        how.append(("by air" if transport == "AIR" else "by sea") + (f" ({why})" if why else ""))

    load = None
    if transport == "SEA":
        load, amb = _pick(sources, "FCL", "LCL")
        if load is None and not amb:
            if has_containers:
                load = "FCL"
                how.append("full container (FCL): the email gives a container type or count")
            elif has_volume_cargo:
                load = "LCL"
                how.append("shared container (LCL): the email gives only volume, cartons or pallets")
        elif load:
            how.append("full container (FCL)" if load == "FCL" else "shared container (LCL)")
        if load is None:
            questions.append("Is it a full container (FCL) or a shared container (LCL)? "
                             "Please give the container type and number, or the volume in CBM.")

    terms, amb = _pick(sources, "EXW", "FOB")
    if terms is None:
        sig = set().union(*(signals(t) for t in sources)) if sources else set()
        if "OTHER" in sig and not amb:
            questions.append("The Incoterm in the email is not EXW or FOB. I only calculate EXW and FOB. "
                             "Please confirm which one applies.")
        else:
            questions.append("Is the shipment EXW (ex works) or FOB? The email names both or neither. Until you tell me, "
                             "every charge it lists is added, including origin charges. If it is FOB, tell me and I will "
                             "take the origin charges out." if amb else
                             "Is the shipment EXW (ex works) or FOB? The email does not say. Until you tell me, every charge "
                             "it lists is added, including origin charges. If it is FOB, tell me and I will take the origin "
                             "charges out.")
    else:
        how.append("Ex Works (EXW): origin charges are included" if terms == "EXW" else "FOB: no origin charges")

    # Owner rule 2026-12-08: when the type is not clear, do the work the email asks for. Calculate every charge the
    # email lists that can be calculated, say what was assumed, and ask only for what would improve the result.
    t_part = terms or "ANY"
    if transport is None:
        mode = f"UNKNOWN-{t_part}"
    elif transport == "AIR":
        mode = f"AIR-{t_part}"
    else:
        mode = f"SEA-{load or 'UNKNOWN'}-{t_part}"
    if terms is None:
        how.append("EXW or FOB not stated: every charge the email lists is added, including origin charges")
    return mode, how, questions


def _category(mode: str) -> str:
    if mode.startswith("AIR"):
        return "AIR"
    if "FCL" in mode:
        return "SEA-FCL"
    return "SEA-LCL" if "LCL" in mode else "NONE"


# ------------------------------------------------------------------ facts and rates resolution
def _same_numeric(a: str, b: str) -> bool:
    pa, pb = parse_number(a), parse_number(b)
    if pa is not None and pb is not None:
        return pa.value == pb.value and _n(re.sub(_NUM, "", a)) == _n(re.sub(_NUM, "", b))
    return _n(a) == _n(b)


def resolve_facts(facts: list[Fact], flags: list[Flag]) -> tuple[dict[str, Fact], set[str]]:
    """The latest message wins. Two different numbers for the same thing in one message are a conflict."""
    by_name: dict[str, list[Fact]] = {}
    for f in facts:
        if f.value.strip():
            by_name.setdefault(f.name, []).append(f)
    out: dict[str, Fact] = {}
    conflicts: set[str] = set()
    for name, items in by_name.items():
        top = max(f.message for f in items)
        latest = [f for f in items if f.message == top]
        distinct: list[Fact] = []
        for f in latest:
            if not any(_same_numeric(f.value, d.value) if name in NUMERIC_FACTS else _n(f.value) == _n(d.value)
                       for d in distinct):
                distinct.append(f)
        if len(distinct) > 1 and name in NUMERIC_FACTS:
            conflicts.add(name)
            flags.append(Flag("CONFLICT", f"{_label(name)}: the same message gives different values ("
                              + "; ".join(f"{d.value!r} ({d.source})" for d in distinct)
                              + "). I did not use any of them."))
            continue
        chosen = distinct[0]
        out[name] = chosen
        for older in items:
            if older.message < top and not (_same_numeric(older.value, chosen.value) if name in NUMERIC_FACTS
                                            else _n(older.value) == _n(chosen.value)):
                flags.append(Flag("REVISED", f"{_label(name)} changed: {older.value!r} ({older.source}) was replaced by "
                                  f"{chosen.value!r} ({chosen.source}). The later message is used."))
                break
    return out, conflicts


def _label(name: str) -> str:
    return {"GROSS_WEIGHT": "Gross weight", "CHARGEABLE_WEIGHT": "Chargeable weight", "VOLUME": "Volume",
            "PACKAGES": "Number of packages", "GST_RATE": "GST rate", "VOLUMETRIC_DIVISOR": "Volumetric divisor",
            "LCL_MINIMUM": "LCL minimum", "ASSESSABLE_VALUE": "Assessable value", "INSURED_VALUE": "Insured value",
            "INCOTERM": "Incoterm", "VALIDITY": "Validity"}.get(name, name.replace("_", " ").capitalize())


def _same_rate(a: Rate, b: Rate) -> bool:
    return (_same_numeric(a.rate, b.rate) if a.rate and b.rate else a.rate == b.rate) \
        and _n(a.currency) == _n(b.currency) and _n(a.basis) == _n(b.basis) and _n(a.minimum) == _n(b.minimum)


def resolve_rates(rates: list[Rate], flags: list[Flag]) -> tuple[list[Rate], set[int]]:
    """One rate per charge. The latest message wins; same value twice in one message is counted once;
    different values in the latest message are a conflict (returned as ids, never calculated)."""
    groups: dict[tuple, list[Rate]] = {}
    for r in rates:
        if r.description.strip():
            # the slab text keeps its signs: "-45" (below 45) and "+45" (45 and above) are different slabs
            groups.setdefault((_n(r.description), r.slab.strip().lower().replace(" ", ""), _n(r.option)), []).append(r)
    kept: list[Rate] = []
    conflicted: set[int] = set()
    for items in groups.values():
        top = max(r.message for r in items)
        latest = [r for r in items if r.message == top]
        good = [r for r in latest if r.verified] or latest[:1]
        distinct: list[Rate] = []
        for r in good:
            match = next((d for d in distinct if _same_rate(r, d)), None)
            if match is None:
                distinct.append(r)
            else:
                flags.append(Flag("DUPLICATE", f"'{r.description}' appears more than once with the same rate "
                                  f"({match.source}; {r.source}). It is counted once."))
        chosen = distinct[0]
        if len(distinct) > 1:
            for r in distinct:
                conflicted.add(r.idx)
            flags.append(Flag("CONFLICT", f"'{chosen.description}' is given with different rates in the same message ("
                              + "; ".join(f"{d.rate} {d.currency} {d.basis} - {d.source}".replace("  ", " ") for d in distinct)
                              + "). I did not calculate it."))
            kept.extend(distinct)
            continue
        kept.append(chosen)
        for older in (r for r in items if r.message < top):
            if not _same_rate(older, chosen):
                flags.append(Flag("REVISED", f"'{chosen.description}' was revised: "
                                  f"{older.rate or 'no rate'} {older.currency} {older.basis} ({older.source}) is replaced by "
                                  f"{chosen.rate or 'no rate'} {chosen.currency} {chosen.basis} ({chosen.source}). "
                                  "The later message is used.".replace("  ", " ")))
                break
    return kept, conflicted


# ------------------------------------------------------------------ quantities
@dataclass
class Quantities:
    gross_kg: Optional[Fraction] = None
    chargeable_kg: Optional[Fraction] = None
    cbm: Optional[Fraction] = None
    tonnes: Optional[Fraction] = None
    wm: Optional[Fraction] = None
    containers: list[tuple[Fraction, str]] = field(default_factory=list)
    packages: Optional[Fraction] = None
    working: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


def _sources_equal(items: list, key) -> tuple[Optional[list], bool, bool]:
    """Items of the latest message that has any. Two sources (pages or attachments) with the same list count once.
    Returns (items, was_duplicated, conflict)."""
    if not items:
        return None, False, False
    top = max(i.message for i in items)
    latest = [i for i in items if i.message == top]
    by_source: dict[int, list] = {}
    for i in latest:
        by_source.setdefault(i.page, []).append(i)
    lists = list(by_source.values())
    if len(lists) == 1:
        return lists[0], False, False
    first = sorted(map(key, lists[0]))
    if all(sorted(map(key, other)) == first for other in lists[1:]):
        return lists[0], True, False
    return None, False, True


def _volume_cm3(dims: list[Dim], flags: list[Flag], missing: list[str], working: list[str]
                ) -> Optional[Fraction]:
    chosen, duplicated, conflict = _sources_equal(
        dims, lambda d: (_n(d.length), _n(d.width), _n(d.height), _n(d.unit), _n(d.pieces)))
    if conflict:
        flags.append(Flag("CONFLICT", "The package sizes differ between the email text and an attachment (or between "
                          "attachments). I did not use any of them."))
        missing.append("package sizes (the sources disagree)")
        return None
    if chosen is None:
        return None
    if duplicated:
        flags.append(Flag("DUPLICATE", "The same package sizes are given more than once (email text and attachment). "
                          "They are counted once."))
    total, lines, assumed = Fraction(0), [], False
    for d in chosen:
        sides = [_num(d.length), _num(d.width), _num(d.height)]
        pieces = _num(d.pieces) if d.pieces.strip() else Fraction(1)
        if any(s is None for s in sides) or pieces is None:
            missing.append("package sizes (a size or the number of pieces could not be read)")
            return None
        unit = d.unit.strip()
        if not unit:
            assumed, unit = True, "cm"
        cm = [to_cm(s, unit) for s in sides]
        if any(c is None for c in cm):
            missing.append(f"unit of the package sizes ('{d.unit}' is not cm, mm or m)")
            return None
        part = cm[0] * cm[1] * cm[2] * pieces
        total += part
        lines.append(f"{d.length} x {d.width} x {d.height} {unit} x {_fx(pieces)} piece(s) = {_fx(part)} cm3")
    working.extend(lines)
    if assumed:
        flags.append(Flag("ASSUMPTION", "The email does not state the unit of the package sizes, so centimetres is assumed. "
                          "Please confirm."))
    working.append(f"total volume {_fx(total)} cm3")
    return total


def compute_quantities(mode: str, facts: dict[str, Fact], inp: CostInput, flags: list[Flag], rules: dict,
                       conflicts: set[str]) -> Quantities:
    q = Quantities()
    cat = _category(mode)
    pk = _num(facts["PACKAGES"].value) if "PACKAGES" in facts else None
    q.packages = pk
    # gross weight is needed by air and LCL; read it whenever given
    gross = None
    if "GROSS_WEIGHT" in facts:
        g = parse_weight_kg(facts["GROSS_WEIGHT"].value)
        if g is None or not g.unit_stated:
            q.missing.append("unit of the gross weight (kg or another unit written next to the number)")
        else:
            gross = g.value
            q.gross_kg = gross
            q.tonnes = gross / 1000
    elif "GROSS_WEIGHT" in conflicts:
        q.missing.append("gross weight (the sources disagree)")

    cm3_dims = [d for d in inp.dims]
    if cat == "NONE":
        q.missing.append("type of shipment (air or sea, and full or shared container)")
        return q
    if cat == "AIR":
        divisor = inp.default_divisor
        stated = False
        if "VOLUMETRIC_DIVISOR" in facts and _num(facts["VOLUMETRIC_DIVISOR"].value):
            divisor, stated = _num(facts["VOLUMETRIC_DIVISOR"].value), True
        sub: list[str] = []
        cm3 = _volume_cm3(cm3_dims, flags, q.missing, sub)
        stated_charge = None
        if "CHARGEABLE_WEIGHT" in facts:
            c = parse_weight_kg(facts["CHARGEABLE_WEIGHT"].value)
            if c is not None and c.unit_stated:
                stated_charge = c.value
        if gross is not None and cm3 is not None:
            q.working.extend(sub)
            vol = cm3 / divisor
            q.working.append(f"volumetric weight = {_fx(cm3)} / {_fx(divisor)} = {_fx(vol, unit='kg')}"
                             + ("" if stated else f" (the email states no divisor; the standard {_fx(divisor)} is used)"))
            q.working.append(f"gross weight = {_fx(gross, unit='kg')}")
            q.chargeable_kg = max(gross, vol)
            q.working.append(f"chargeable weight = the larger of the two = {_fx(q.chargeable_kg, unit='kg')}")
            if not stated:
                flags.append(Flag("ASSUMPTION", f"No volumetric divisor is stated in the email; the standard divisor "
                                  f"{_fx(divisor)} was used. Please confirm."))
            if stated_charge is not None and stated_charge != q.chargeable_kg:
                flags.append(Flag("CONFLICT", f"The email states a chargeable weight of {_fx(stated_charge, unit='kg')} but "
                                  f"the weight and sizes give {_fx(q.chargeable_kg, unit='kg')}. The calculated figure is used."))
        elif stated_charge is not None:
            q.chargeable_kg = stated_charge
            q.working.append(f"chargeable weight stated in the email = {_fx(stated_charge, unit='kg')} "
                             "(not recalculated: the weight or the sizes are missing)")
        else:
            if gross is None and not any("gross weight" in m for m in q.missing):
                q.missing.append("gross weight")
            if cm3 is None and not any("package sizes" in m or "unit of the package" in m for m in q.missing):
                q.missing.append("package sizes (length, width, height and pieces)")
    elif cat == "SEA-LCL":
        sub = []
        cm3 = _volume_cm3(cm3_dims, flags, q.missing, sub)
        if "VOLUME" in facts:
            v = parse_volume_m3(facts["VOLUME"].value)
            if v is not None and v.unit_stated:
                q.cbm = v.value
                q.working.append(f"volume stated in the email = {_fx(q.cbm, unit='CBM')}")
                if cm3 is not None and cm3 / 1_000_000 != q.cbm:
                    flags.append(Flag("CONFLICT", f"The email states {facts['VOLUME'].value} but the package sizes give "
                                      f"{_fx(cm3 / 1_000_000, unit='CBM')}. The stated volume is used; please confirm."))
            else:
                q.missing.append("unit of the volume (CBM or m3)")
        elif cm3 is not None:
            q.working.extend(sub)
            q.cbm = cm3 / 1_000_000
            q.working.append(f"volume = {_fx(cm3)} cm3 / 1,000,000 = {_fx(q.cbm, unit='CBM')}")
        elif "VOLUME" in conflicts:
            q.missing.append("volume (the sources disagree)")
        else:
            if not any("package sizes" in m for m in q.missing):
                q.missing.append("volume in CBM, or the package sizes")
        if gross is None and "GROSS_WEIGHT" not in conflicts and not any("gross" in m for m in q.missing):
            q.missing.append("gross weight (needed to find the larger of volume and weight)")
        if q.cbm is not None and gross is not None:
            q.working.append(f"weight = {_fx(gross, unit='kg')} / 1,000 = {_fx(q.tonnes, unit='tonnes')}")
            minimum = Fraction(rules.get("lcl_minimum_revenue_ton", "1"))
            note = f"the email states no minimum; {_fx(minimum)} W/M is the standard"
            if "LCL_MINIMUM" in facts and _num(facts["LCL_MINIMUM"].value):
                minimum, note = _num(facts["LCL_MINIMUM"].value), "minimum stated in the email"
            q.wm = max(q.cbm, q.tonnes, minimum)
            q.working.append(f"W/M = the larger of volume {_fx(q.cbm)}, weight {_fx(q.tonnes)} and the minimum "
                             f"{_fx(minimum)} ({note}) = {_fx(q.wm)}")
    else:   # SEA-FCL
        chosen, duplicated, conflict = _sources_equal(inp.containers, lambda c: (_n(c.count), _n(c.container_type)))
        if conflict:
            flags.append(Flag("CONFLICT", "The container numbers or types differ between the email text and an attachment. "
                              "I did not use any of them."))
            q.missing.append("number and type of containers (the sources disagree)")
        elif chosen is None:
            q.missing.append("number and type of containers")
        else:
            if duplicated:
                flags.append(Flag("DUPLICATE", "The same containers are listed more than once (email text and attachment). "
                                  "They are counted once."))
            for c in chosen:
                n = _num(c.count) if c.count.strip() else None
                if n is None or n.denominator != 1 or n <= 0:
                    q.missing.append(f"number of containers ('{c.count}' is not a whole number)")
                    q.containers = []
                    break
                q.containers.append((n, c.container_type))
            if q.containers:
                q.working.append("containers: " + ", ".join(f"{_fx(n)} x {t or 'type not stated'}" for n, t in q.containers)
                                 + f" = {_fx(sum(n for n, _ in q.containers))} container(s)")
                if any(not t.strip() for _, t in q.containers):
                    flags.append(Flag("MISSING", "The container type (size) is not stated for every container."))
    return q


# ------------------------------------------------------------------ basis -> quantity
def basis_kind(basis: str, rate_text: str = "") -> tuple[str, str]:
    """(kind, size filter). kind: KG CONTAINER CBM WM TONNE SHIPMENT PACKAGE PERCENT UNKNOWN"""
    b = " " + (basis or "").lower() + " "
    if "%" in b or "percent" in b or "%" in (rate_text or ""):
        return "PERCENT", ""
    if re.search(r"\b(?:w/m|wm|revenue ton|rt|freight ton|weight or measure)\b", b):
        return "WM", ""
    if re.search(r"\b(?:cbm|cubic|m3)\b", b):
        return "CBM", ""
    if re.search(r"\b(?:kg|kgs|kilo|kilogram|kilos)\b", b):
        return "KG", ""
    if re.search(r"\b(?:container|containers|cntr|ctr|teu|feu|cont|box|20|40|45|20gp|40gp|40hc|20ft|40ft)\b", b):
        size = re.search(r"\b(20|40|45)", b)
        return "CONTAINER", size.group(1) if size else ""
    if re.search(r"\b(?:tonne|tonnes|ton|tons|mt)\b", b):
        return "TONNE", ""
    if re.search(r"\b(?:shipment|awb|bl|b/l|hbl|hawb|mawb|document|doc|set|lot|lump|lumpsum|flat|trip|consignment|job|bill|entry|invoice|do|order|delivery order)\b", b):
        return "SHIPMENT", ""
    if re.search(r"\b(?:package|packages|pkg|pkgs|carton|cartons|ctn|ctns|pallet|pallets|piece|pieces|pcs)\b", b):
        return "PACKAGE", ""
    return "UNKNOWN", ""


def _qty_for(kind: str, size: str, mode: str, q: Quantities) -> tuple[Optional[Fraction], str, str]:
    """(quantity, label, problem)"""
    if kind == "SHIPMENT":
        return Fraction(1), "shipment", ""
    if kind == "KG":
        if mode.startswith("AIR"):
            return (q.chargeable_kg, "kg chargeable weight", "") if q.chargeable_kg is not None else (None, "", "chargeable weight is not known")
        return (q.gross_kg, "kg gross weight", "") if q.gross_kg is not None else (None, "", "gross weight is not known")
    if kind == "CONTAINER":
        if not q.containers:
            return None, "", "the number of containers is not known"
        if size:
            n = sum(c for c, t in q.containers if re.match(rf"\s*{size}", t or ""))
            if n == 0:
                return None, "", f"no {size} foot container is listed in the email"
            return Fraction(n), f"{size}' container(s)", ""
        return Fraction(sum(c for c, _ in q.containers)), "container(s)", ""
    if kind == "CBM":
        return (q.cbm, "CBM", "") if q.cbm is not None else (None, "", "the volume is not known")
    if kind == "WM":
        if q.wm is not None:
            return q.wm, "W/M", ""
        return None, "", "the volume or weight is not known"
    if kind == "TONNE":
        return (q.tonnes, "tonnes", "") if q.tonnes is not None else (None, "", "the gross weight is not known")
    if kind == "PACKAGE":
        return (q.packages, "packages", "") if q.packages is not None else (None, "", "the number of packages is not given")
    return None, "", "the email does not say what the rate is per (per kg, per container, per shipment ...)"


# ------------------------------------------------------------------ slabs
def parse_slab(text: str) -> Optional[tuple]:
    t = (text or "").lower().replace("kgs", "").replace("kg", "").replace(",", "").strip()
    if not t:
        return None
    if re.fullmatch(r"(?:min(?:imum)?|m)\.?", t):
        return ("MIN",)
    m = re.fullmatch(r"(?:\+|>=?|over|above)\s*(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*\+", t)
    if m:
        return ("RANGE", Fraction(m.group(1) or m.group(2)), None, False)
    m = re.fullmatch(r"(?:-|<=?|under|below|up to)\s*(\d+(?:\.\d+)?)", t)
    if m:
        return ("RANGE", Fraction(0), Fraction(m.group(1)), False)
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:-|to)\s*(\d+(?:\.\d+)?)", t)
    if m:
        return ("RANGE", Fraction(m.group(1)), Fraction(m.group(2)), True)
    return None


def _slab_matches(slab: tuple, weight: Fraction) -> bool:
    _, lo, hi, inclusive = slab
    if weight < lo:
        return False
    if hi is None:
        return True
    return weight <= hi if inclusive else weight < hi


# ------------------------------------------------------------------ dates
_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


_DATE_PATTERNS = (
    (re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b"), "ymd"),
    (re.compile(r"\b(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})\b"), "dmy"),                # day first, as in India
    (re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?[\s\-]+([a-z]{3})[a-z]*[\s,\-]+(\d{4})\b"), "d-mon-y"),
    (re.compile(r"\b([a-z]{3})[a-z]*\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b"), "mon-d-y"),
)


def find_dates(text: str) -> list[dt.date]:
    t = (text or "").lower()
    found: list[dt.date] = []
    for rx, kind in _DATE_PATTERNS:
        for m in rx.finditer(t):
            try:
                if kind == "ymd":
                    found.append(dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))))
                elif kind == "dmy":
                    found.append(dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1))))
                elif kind == "d-mon-y" and m.group(2) in _MONTHS:
                    found.append(dt.date(int(m.group(3)), _MONTHS[m.group(2)], int(m.group(1))))
                elif kind == "mon-d-y" and m.group(1) in _MONTHS:
                    found.append(dt.date(int(m.group(3)), _MONTHS[m.group(1)], int(m.group(2))))
            except ValueError:
                continue
    return sorted(set(found))


def parse_date(text: str) -> Optional[dt.date]:
    dates = find_dates(text)
    return dates[0] if dates else None


def validity_end(text: str) -> Optional[dt.date]:
    """The last day the rates are valid. 'Valid from 01/12/2026' alone has no end date (None)."""
    dates = find_dates(text)
    if not dates:
        return None
    t = (text or "").lower()
    has_end = re.search(r"\b(?:to|till|until|upto|up to|through|thru|expires?|expiry|ends?)\b|\d\s*-\s*\d", t)
    if len(dates) == 1 and re.search(r"\bfrom\b|\bw\.?e\.?f\b|\beffective\b|\bstarting\b", t) and not has_end:
        return None
    return max(dates)


# ------------------------------------------------------------------ the calculation of one scenario
def _section(r: Rate) -> str:
    return r.section if r.section in ("Origin", "Freight", "Destination", "Other") else "Other"


def _role_match(rate_lines: list[Rate], role: str) -> bool:
    kw = {"ORIGIN_TRANSPORT": ("pickup", "pick up", "pick-up", "transport", "trucking", "haulage", "inland", "cartage", "collection"),
          "ORIGIN_CLEARANCE": ("clearance", "export customs", "customs")}[role]
    return any(r.role == role or (_section(r) == "Origin" and any(k in r.description.lower() for k in kw))
               for r in rate_lines)


def _currency_of(r: Rate) -> Optional[str]:
    return currency_code(r.currency) or currency_code(r.rate)


def calculate_scenario(name: str, mode: Optional[str], how: list[str], questions: list[str],
                       rates: list[Rate], conflicted: set[int], facts: dict[str, Fact], fact_conflicts: set[str],
                       inp: CostInput, rules: dict) -> Scenario:
    sc = Scenario(name=name, mode=mode, mode_working=how, questions=questions)
    if mode is None:
        return sc
    q = compute_quantities(mode, facts, inp, sc.flags, rules, fact_conflicts)
    sc.quantity_working, sc.missing_facts = q.working, q.missing
    at_actuals_kw = tuple(rules["at_actuals_keywords"])
    cat = _category(mode)
    exw = mode.endswith("EXW")
    fob = mode.endswith("FOB")

    # slab groups
    by_desc: dict[str, list[Rate]] = {}
    for r in rates:
        by_desc.setdefault(_n(r.description), []).append(r)

    for group in by_desc.values():
        slabbed = [r for r in group if r.slab.strip()]
        selected: list[tuple[Rate, Optional[Fraction], str]] = []        # (rate, minimum from a Min slab, note)
        if slabbed:
            weight = q.chargeable_kg
            parsed = [(r, parse_slab(r.slab)) for r in group]
            minimum_from_slab: Optional[Fraction] = None
            for r, s in parsed:
                if s and s[0] == "MIN":
                    minimum_from_slab = _num(r.rate)
            candidates = [(r, s) for r, s in parsed if s and s[0] == "RANGE"]
            for r, s in parsed:
                if s is None and r.slab.strip():
                    sc.flags.append(Flag("MISSING", f"'{r.description}': I could not understand the weight slab '{r.slab}'."))
            if not candidates:
                for r, s in parsed:
                    if s and s[0] == "MIN":
                        continue
                    selected.append((r, None, ""))
            elif weight is None:
                ln = Line(ref=candidates[0][0].idx, section=_section(candidates[0][0]), description=group[0].description,
                          state="NOT_COMPUTED", note="the chargeable weight is not known, so the weight slab cannot be chosen",
                          source=candidates[0][0].source)
                sc.lines.append(ln)
                continue
            else:
                hits = [(r, s) for r, s in candidates if _slab_matches(s, weight)]
                if not hits:
                    r0 = candidates[0][0]
                    sc.lines.append(Line(ref=r0.idx, section=_section(r0), description=r0.description, state="NOT_COMPUTED",
                                         note=f"no weight slab in the email covers {_fx(weight, unit='kg')}", source=r0.source))
                    continue
                best = max(hits, key=lambda h: h[1][1])
                selected.append((best[0], minimum_from_slab,
                                 f"slab {best[0].slab} chosen for {_fx(weight, unit='kg')}"))
        else:
            selected = [(r, None, "") for r in group]

        for r, slab_min, slab_note in selected:
            sc.lines.append(_line(r, mode, q, slab_min, slab_note, conflicted, at_actuals_kw, facts))

    assumed_lines = [ln for ln in sc.lines if ln.currency_assumed]
    if assumed_lines:
        sc.flags.append(Flag("ASSUMPTION", f"No currency is written next to the amount of {len(assumed_lines)} charge(s), so "
                             f"{_DEFAULT_CUR.get()} (the default currency) is used for them. If another currency applies, tell me."))

    unit_lines = [ln for ln in sc.lines if ln.unit_assumed and ln.state == "CALCULATED"]
    if unit_lines:
        sc.flags.append(Flag("ASSUMPTION", f"No unit (per container, per shipment ...) is written for {len(unit_lines)} charge(s). "
                             "Because the shipment is a full container, they are taken as per container. If any is per shipment "
                             "or per BL, tell me."))

    # FOB has no origin lines
    for ln in sc.lines:
        if ln.section == "Origin" and fob and ln.state in ("CALCULATED", "AT_ACTUALS"):
            ln.state, ln.note = "EXCLUDED", "the shipment is FOB, so origin charges are not part of the cost"
            sc.flags.append(Flag("INFO", f"'{ln.description}' is an origin charge. The shipment is FOB, so it is not added."))

    # required origin charges and charges without a rate
    if exw:
        for entry in rules["origin_required"]:
            if not _role_match(rates, entry["role"]):
                sc.missing_charges.append(entry["label"])
            # a matching line that exists but cannot be calculated is reported on its own line (NOT_COMPUTED)
    for ln in sc.lines:
        if ln.state == "NOT_QUOTED":
            sc.missing_charges.append(f"{ln.description} (the email names this charge but gives no rate)")
    # typical charges the email does not mention
    typical = rules["typical"].get(cat, {})
    all_text = [(_n(r.description)) for r in rates]
    for section_name, items in typical.items():
        if section_name == "Destination" and not any(_section(r) == "Destination" for r in rates):
            continue
        for item in items:
            if not any(any(k in d for k in item["keywords"]) for d in all_text):
                sc.not_quoted.append(item["label"])
    if not any(_section(r) == "Destination" for r in rates):
        sc.flags.append(Flag("INFO", "The email gives no destination charges, so none are included."))

    _totals(sc, inp, facts, rules)
    sc.state = _status(sc)
    return sc


def _line(r: Rate, mode: str, q: Quantities, slab_min: Optional[Fraction], slab_note: str, conflicted: set[int],
          at_actuals_kw: tuple, facts: dict[str, Fact]) -> Line:
    ln = Line(ref=r.idx, section=_section(r), description=r.description, basis=r.basis, slab=r.slab,
              source=r.source, taxable=(r.taxable.strip().lower() == "yes"), rate_text=f"{r.rate} {r.currency}".strip())
    desc_l = r.description.lower()
    if r.idx in conflicted:
        ln.state, ln.note = "NOT_COMPUTED", "the email gives different rates for this charge"
        return ln
    if not r.verified:
        ln.state = "NOT_COMPUTED"
        ln.note = r.unverified_reason or "the rate could not be found as written in the email, so it was not used"
        return ln
    actuals = (r.at_actuals.strip().lower() == "yes"
               or any(k in desc_l for k in ("detention", "demurrage", "storage", "warehousing")))
    if not r.rate.strip():
        if actuals or any(k in desc_l for k in at_actuals_kw):
            ln.state, ln.note = "AT_ACTUALS", "at actuals (the email gives no rate)"
            if any(k in desc_l for k in ("duty", "igst")):
                ln.note = "at actuals, as assessed by Customs"
        else:
            ln.state = "NOT_QUOTED"
        return ln
    if actuals:
        ln.state, ln.note = "AT_ACTUALS", ("at actuals, not added to the total (depends on the actual days or usage); "
                                            f"the email quotes {r.rate} {r.currency} {r.basis}".replace("  ", " "))
        return ln
    assumed_cur = _currency_of(r) is None and bool(_DEFAULT_CUR.get())
    rate_v = _num(r.rate, _currency_of(r) or _DEFAULT_CUR.get() or None)
    if rate_v is None:
        parsed = parse_number(r.rate)
        ln.state = "NOT_COMPUTED"
        ln.note = (f"the rate '{r.rate}' can be read in two ways (a thousands comma or a decimal comma); "
                   "please write it without a comma" if parsed is not None and parsed.ambiguous
                   else f"the rate '{r.rate}' could not be read as one exact number")
        return ln
    cur = _currency_of(r) or (_DEFAULT_CUR.get() or None)
    if cur is None:
        ln.state, ln.note = "NOT_COMPUTED", "the email does not state the currency of this rate"
        return ln
    ln.currency_assumed = assumed_cur
    ln.rate, ln.currency = rate_v, cur
    parsed_rate = parse_number(r.rate)
    if parsed_rate is not None and parsed_rate.ambiguous:
        ln.note = (f"the comma in '{r.rate}' was read as a thousands separator because "
                   + ("the currency is INR" if cur == "INR" else "the email writes decimals with a point"))
    kind, size = basis_kind(r.basis, r.rate)
    if kind == "UNKNOWN" and not (r.basis or "").strip() and _category(mode) == "SEA-FCL" and q.containers:
        # Owner rule 2026-12-08: a rate sheet for a full container that gives no unit is read as per container.
        kind, size, ln.unit_assumed = "CONTAINER", "", True
    if kind == "PERCENT":
        key = "INSURED_VALUE" if "insur" in desc_l else "ASSESSABLE_VALUE"
        if key not in facts:
            ln.state = "NOT_COMPUTED"
            ln.note = f"a percentage rate needs the {_label(key).lower()}, which the email does not give"
            return ln
        base = parse_number(facts[key].value)
        if base is None or base.ambiguous:
            ln.state, ln.note = "NOT_COMPUTED", f"the {_label(key).lower()} could not be read exactly"
            return ln
        bcur = base.currency or cur
        ln.qty, ln.qty_label, ln.currency = base.value, _label(key).lower(), bcur
        ln.total = base.value * rate_v / 100
        ln.working = f"{rate_v}% x {_fx(base.value, bcur)} ({_label(key).lower()} as written: {facts[key].value}) = {_fx(ln.total, bcur)}"
        ln.note = "calculated on the stated value only"
        return ln
    qty, label, problem = _qty_for(kind, size, mode, q)
    if qty is None:
        ln.state, ln.note = "NOT_COMPUTED", problem
        return ln
    ln.qty, ln.qty_label = qty, label
    product = qty * rate_v
    mins: list[Fraction] = []
    if slab_min is not None:
        mins.append(slab_min)
    if r.minimum.strip():
        mv = _num(r.minimum)
        mcur = currency_code(r.minimum)
        if mv is None or (mcur and mcur != cur):
            ln.state, ln.note = "NOT_COMPUTED", f"the minimum '{r.minimum}' could not be read in the same currency"
            return ln
        mins.append(mv)
    ln.minimum = max(mins) if mins else None
    ln.total = max(product, ln.minimum) if ln.minimum is not None else product
    ln.minimum_applied = ln.minimum is not None and ln.minimum > product
    work = f"{_fx(qty)} {label} x {_fx(rate_v, cur)} = {_fx(product, cur)}"
    if ln.minimum is not None:
        work += (f"; the minimum {_fx(ln.minimum, cur)} is higher, so {_fx(ln.total, cur)} applies" if ln.minimum_applied
                 else f"; the minimum {_fx(ln.minimum, cur)} is lower, so it does not apply")
    if slab_note:
        work += f" ({slab_note})"
    if ln.unit_assumed:
        work += " (no unit is written for this charge; it is taken as per container because the shipment is a full container)"
    ln.working = work
    return ln


def _totals(sc: Scenario, inp: CostInput, facts: dict[str, Fact], rules: dict) -> None:
    totals: dict[str, Fraction] = {}
    for ln in sc.included:
        totals[ln.currency] = totals.get(ln.currency, Fraction(0)) + ln.total
    sc.totals = totals
    if len(totals) > 1:
        sc.flags.append(Flag("CURRENCY", "The charges are in more than one currency (" + ", ".join(sorted(totals)) +
                             "). Each currency is totalled separately."))
    # exchange rates: only if the email states one
    latest: dict[tuple, Exch] = {}
    for e in sorted(inp.exchanges, key=lambda e: e.message):
        latest[(currency_code(e.from_currency) or e.from_currency.upper(), currency_code(e.to_currency) or e.to_currency.upper())] = e
    targets = {k[1] for k in latest}
    if latest and len(targets) == 1 and len(totals) > 1:
        target = next(iter(targets))
        grand = totals.get(target, Fraction(0))
        ok = True
        for (src, _), e in latest.items():
            if src not in totals:
                continue
            rate = _num(e.rate)
            if rate is None:
                ok = False
                sc.flags.append(Flag("MISSING", f"The exchange rate '{e.rate}' could not be read exactly, so {src} is not converted."))
                continue
            conv = totals[src] * rate
            sc.converted.append(f"{_fx(totals[src], src)} x {_fx(rate)} (exchange rate in the email, {e.source}) = {_fx(conv, target)}")
            grand += conv
        covered = all(c == target or any(k[0] == c for k in latest) for c in totals)
        if ok and covered:
            sc.grand_total = (target, grand)
        elif not covered:
            sc.flags.append(Flag("CURRENCY", "The email gives no exchange rate for every currency, so the totals are not combined."))
    elif len(totals) > 1 and not latest:
        sc.flags.append(Flag("CURRENCY", "No exchange rate is stated in the email, so the currencies are not combined."))
    # GST
    gst_fact = facts.get("GST_RATE")
    if gst_fact is None:
        if totals:
            sc.gst_note = "GST: as applicable. The email gives no GST rate, so no GST is added."
    else:
        pct = _num(gst_fact.value)
        if pct is None:
            sc.gst_note = f"GST: the rate '{gst_fact.value}' could not be read exactly, so no GST is added."
        else:
            taxable = [ln for ln in sc.included if ln.taxable]
            untaxed = [ln for ln in sc.included if not ln.taxable]
            for cur in sorted({ln.currency for ln in taxable}):
                base = sum((ln.total for ln in taxable if ln.currency == cur), Fraction(0))
                amount = base * pct / 100
                sc.gst.append(GstResult(cur, base, pct, amount,
                                        f"{_fx(pct)}% of {_fx(base, cur)} (the charges the email says GST applies to) = {_fx(amount, cur)}"))
            if untaxed:
                sc.gst_note = ("GST is not added to: " + ", ".join(ln.description for ln in untaxed)
                               + ". The email does not say GST applies to them.")
                sc.flags.append(Flag("TAX", "The email gives a GST rate but does not say which charges it applies to for: "
                                     + ", ".join(ln.description for ln in untaxed) + ". GST was not added to those."))
    # validity
    today = inp.today
    seen: set = set()
    for r_text, where in ([(f.value, f.source) for f in [facts.get("VALIDITY")] if f] +
                          [(r.validity, r.source) for r in inp.rates if r.validity.strip() and r.verified]):
        key = tuple(find_dates(r_text)) or _n(r_text)
        if key in seen:
            continue
        seen.add(key)
        sc.validity_text.append(r_text)
        end = validity_end(r_text)
        if end is not None and today is not None and end < today:
            sc.flags.append(Flag("EXPIRED", f"The rates were valid only until {end:%d-%b-%Y} ({r_text!r}, {where}), "
                                 "which has passed. Please confirm the rates are still valid."))
        elif end is None:
            sc.flags.append(Flag("INFO", f"Validity is written as '{r_text}'. It gives no end date I can check, "
                                 "so I did not check it."))


def _status(sc: Scenario) -> str:
    computed = bool(sc.included)
    incomplete = bool(sc.missing_facts or sc.missing_charges or sc.questions
                      or any(ln.state in ("NOT_COMPUTED", "NOT_QUOTED") for ln in sc.lines)
                      or any(f.kind in ("CONFLICT",) for f in sc.flags))
    if not computed:
        return "CANNOT"
    return "PARTIAL" if incomplete else "FULL"


# ------------------------------------------------------------------ the whole calculation
def calculate(inp: CostInput) -> CostResult:
    token = _STYLE.set(decimal_style(inp.corpus))
    cur_token = _DEFAULT_CUR.set((inp.default_currency or "").upper())
    try:
        return _calculate(inp)
    finally:
        _STYLE.reset(token)
        _DEFAULT_CUR.reset(cur_token)


def _calculate(inp: CostInput) -> CostResult:
    rules = load_cost_rules()
    flags: list[Flag] = []
    for note in inp.notes:
        if note.strip():
            flags.append(Flag("INFO", f"Unclear in the email: {note.strip()}"))
    for f in inp.facts:
        if not f.verified and f.value.strip():
            flags.append(Flag("UNVERIFIED", f"I could not find '{f.value}' ({_label(f.name)}) written in the email, so I did not use it."))
    facts, fact_conflicts = resolve_facts([f for f in inp.facts if f.verified], flags)
    kept, conflicted = resolve_rates(inp.rates, flags)
    for r in kept:
        if not r.verified:
            flags.append(Flag("UNVERIFIED", f"'{r.description}': {r.unverified_reason or 'the rate could not be found as written in the email'}. It was not used."))

    options: dict[str, str] = {}
    for r in kept:
        if r.option.strip():
            options.setdefault(_n(r.option), r.option.strip())
    has_containers = bool(inp.containers) or "CONTAINER_TYPE" in facts
    has_volume = any(k in facts for k in ("VOLUME", "PACKAGES")) or bool(inp.dims)
    scenarios: list[Scenario] = []
    keys = list(options.items()) or [("", "")]
    for key, label in keys:
        subset = [r for r in kept if _n(r.option) in ("", key)]
        mode, how, questions = detect_mode(label, facts, inp.corpus, has_containers, has_volume, inp.type_hint)
        scenarios.append(calculate_scenario(label, mode, how, questions, subset, conflicted, facts, fact_conflicts, inp, rules))
    if not kept:
        flags.append(Flag("MISSING", "I found no rates in the email, its attachments or earlier messages in this thread."))
    states = {s.state for s in scenarios}
    status = "FULL" if states == {"FULL"} else ("CANNOT" if states == {"CANNOT"} else "PARTIAL")
    sources = sorted({r.source.split(":")[0] for r in kept if r.source and r.verified})
    return CostResult(scenarios, facts, flags, status, sources)


# ------------------------------------------------------------------ independent verification
def _frac_parts(v: Fraction) -> tuple[int, int]:
    return v.numerator, v.denominator


def verify(result: CostResult) -> list[str]:
    """A second calculation written differently (integers and cross-multiplication, no Fraction arithmetic on the
    line values). Returns a list of problems; an empty list means everything agrees."""
    problems: list[str] = []
    for sc in result.scenarios:
        if sc.mode is None:
            continue
        seen: set[tuple] = set()
        sums: dict[str, list[tuple[int, int]]] = {}
        for ln in sc.included:
            if ln.description and (_n(ln.description), ln.slab.strip().lower(), ln.currency) in seen:
                problems.append(f"{sc.name or sc.mode}: '{ln.description}' is counted twice")
            seen.add((_n(ln.description), ln.slab.strip().lower(), ln.currency))
            if not ln.source:
                problems.append(f"'{ln.description}' has no source in the email")
            if ln.qty is not None and ln.rate is not None:
                qn, qd = _frac_parts(ln.qty)
                rn, rd = _frac_parts(ln.rate)
                tn, td = _frac_parts(ln.total)
                if "%" in ln.working:                     # percentage line: total = value x rate / 100
                    if tn * qd * rd * 100 != qn * rn * td:
                        problems.append(f"'{ln.description}': the line total is not the value times the percentage")
                else:
                    pn, pd = qn * rn, qd * rd
                    mn, md = _frac_parts(ln.minimum) if ln.minimum is not None else (0, 1)
                    en, ed = (pn, pd) if (ln.minimum is None or pn * md >= mn * pd) else (mn, md)
                    if en * td != tn * ed:
                        problems.append(f"'{ln.description}': the line total is not the larger of quantity x rate and the minimum")
            sums.setdefault(ln.currency, []).append(_frac_parts(ln.total))
            if sc.mode.endswith("FOB") and ln.section == "Origin":
                problems.append(f"'{ln.description}' is an origin charge inside an FOB total")
        for cur, parts in sums.items():
            denom = math.lcm(*(d for _, d in parts))
            total_num = sum(n * (denom // d) for n, d in parts)
            tn, td = _frac_parts(sc.totals.get(cur, Fraction(0)))
            if total_num * td != tn * denom:
                problems.append(f"{sc.name or sc.mode}: the {cur} total does not equal the sum of its lines")
        if set(sums) != set(sc.totals):
            problems.append(f"{sc.name or sc.mode}: the currencies in the total do not match the lines")
        for g in sc.gst:
            base = [_frac_parts(ln.total) for ln in sc.included if ln.taxable and ln.currency == g.currency]
            denom = math.lcm(*(d for _, d in base)) if base else 1
            bn = sum(n * (denom // d) for n, d in base)
            pn, pd = _frac_parts(g.rate_percent)
            an, ad = _frac_parts(g.amount)
            if an * denom * pd * 100 != bn * pn * ad:
                problems.append(f"{sc.name or sc.mode}: the GST amount in {g.currency} does not equal the rate times the taxable charges")
    return problems
