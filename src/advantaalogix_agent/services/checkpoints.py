"""Checkpoint 1: DOCUMENT VERIFICATION (air: MAWB, HAWB; sea: MBL, HBL; both against the commercial invoice and the
packing list). Use cases inside it: Mandatory Verification Rules, Shipment Date Validation, HSN Code Verification.

Python only and deterministic. Values are the ones the documents state, copied exactly; nothing is derived, corrected
or invented. A value that is not configured or not on a document is reported as such (REVIEW REQUIRED), never guessed.
The reply never names who must correct what and never explains why a weight differs.

Settings of the checkpoint (names, shipment types, the fixed MAWB Car No., which fields are which date) live in
config/checkpoints.json."""
from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Optional

from ..core.identifiers import check_hsn
from .checks_common import usable
from .checks_other import freight_said
from .checks_pairs import _normal_reason, relation
from .docdata import DocData, DocField
from .exact import format_exact
from .normalize import name_relation, parse_date, parse_weight_kg
from ..gmail.html_render import BOLD_OFF, BOLD_ON
from .replies import SIGNATURE
from .rules import Rules, load_rules

PASS, FAIL, REVIEW, NA = "PASS", "FAIL", "REVIEW REQUIRED", "NOT APPLICABLE"
STATUS_TEXT = {PASS: "PASS - Verified successfully", FAIL: "FAIL - Discrepancy detected",
               REVIEW: "REVIEW REQUIRED - Information missing or requires manual confirmation", NA: "NOT APPLICABLE"}
VERIFIED, FAILED, PENDING = "VERIFIED", "VERIFICATION FAILED", "PENDING REVIEW"
OVERALL_TEXT = {VERIFIED: "VERIFIED - All mandatory checks passed.",
                FAILED: "VERIFICATION FAILED - One or more discrepancies detected.",
                PENDING: "PENDING REVIEW - Required information is missing or cannot be verified."}
CONFIG_PATH = Path(__file__).resolve().parents[3] / "config" / "checkpoints.json"
BASE_TYPES = ("COMMERCIAL_INVOICE", "PACKING_LIST")
AIR_TYPES, SEA_TYPES = ("MAWB", "HAWB"), ("BILL_OF_LADING_MASTER", "BILL_OF_LADING_HOUSE")
# kinds of difference that are only a different way of writing the same thing
_WRITTEN_DIFFERENTLY = {"FORMAT_ONLY", "ROUNDED", "SHORTENED", "UNPARSED"}


@dataclass
class Issue:
    document: str
    field: str
    value_a: str
    value_b: str
    explanation: str
    status: str = REVIEW


@dataclass
class Item:
    rule_id: str
    title: str
    status: str
    document_values: list[str] = field(default_factory=list)
    expected: str = ""
    discrepancy: str = ""
    issues: list[Issue] = field(default_factory=list)
    verified: list[str] = field(default_factory=list)      # what was checked and found right, shown when everything is verified
    document: str = ""                                      # the document this result is about (for the document-wise list)
    facts: list[str] = field(default_factory=list)         # what the document shows (freight, HSN, ports ...): listed whatever the result


@dataclass
class UseCase:
    id: str
    name: str
    items: list[Item] = field(default_factory=list)


@dataclass
class CheckpointResult:
    shipment_type: Optional[str]                 # "AIR", "SEA" or None when it cannot be told
    type_note: str
    info: list[str]
    use_cases: list[UseCase]
    drafts: dict[str, str] = field(default_factory=dict)
    doc_titles: dict[str, str] = field(default_factory=dict)       # file name -> 'COMMERCIAL INVOICE - file.xlsx' (in document order)

    @property
    def items(self) -> list[Item]:
        return [i for u in self.use_cases for i in u.items]

    @property
    def overall(self) -> str:
        statuses = [i.status for i in self.items]
        return FAILED if FAIL in statuses else PENDING if REVIEW in statuses else VERIFIED

    @property
    def issues(self) -> list[Issue]:
        return [x for i in self.items for x in i.issues if x.status in (FAIL, REVIEW)]


@lru_cache(maxsize=2)
def load_config(path: Optional[str] = None) -> dict:
    return json.loads(Path(path or CONFIG_PATH).read_text(encoding="utf-8"))


# ---------------------------------------------------------------- helpers
def detect_shipment_type(docs: list[DocData]) -> tuple[Optional[str], str]:
    types = {d.doc_type for d in docs}
    air, sea = bool(types & set(AIR_TYPES)), bool(types & set(SEA_TYPES))
    if air and not sea:
        return "AIR", "an air waybill is among the documents"
    if sea and not air:
        return "SEA", "a bill of lading is among the documents"
    if air and sea:
        return None, "both an air waybill and a bill of lading came, so the shipment type cannot be told"
    return None, "no air waybill or bill of lading came, so the shipment type cannot be told"


def qualifies(docs: list[DocData]) -> bool:
    """The checkpoint is used for a set of shipping documents: an invoice, a packing list or a transport document."""
    return any(d.doc_type in BASE_TYPES + AIR_TYPES + SEA_TYPES for d in docs)


def _name(d: DocData, cfg: dict) -> str:
    base = cfg["transport_labels"].get(d.doc_type) or {"COMMERCIAL_INVOICE": "commercial invoice", "PACKING_LIST": "packing list"}.get(d.doc_type, d.doc_type.lower())
    return f"{base} {d.doc_key}" if d.doc_key else f"{base} ({d.filename})"


_IMAGE_USED: list[str] = []      # values used since the last result that Claude read from a page image


def _get(d: DocData, names: list[str]) -> Optional[DocField]:
    for n in names:
        found = usable(d, n)
        if found:
            if found[0].from_image:
                _IMAGE_USED.append(f"{d.filename}: {found[0].name.replace('_', ' ').lower()}")
            return found[0]
    return None


def _why_absent(d: DocData, what: str) -> str:
    if d.vision_pages:
        return f"the {what} could not be read from this scan or photo, even from its image (page(s) {', '.join(map(str, d.vision_pages))})"
    if d.scan_confidence is not None:
        return f"the {what} could not be read from this scan or photo (read with {d.scan_confidence:.0f}% confidence)"
    return f"the {what} is not stated on this document"


def _worst(statuses: list[str]) -> str:
    return FAIL if FAIL in statuses else REVIEW if REVIEW in statuses else PASS


def _item(rule_id: str, title: str, issues: list[Issue], values: list[str], expected: str,
          empty_status: str = PASS, verified: Optional[list[str]] = None, facts: Optional[list[str]] = None) -> Item:
    status = _worst([i.status for i in issues]) if issues else empty_status
    if _IMAGE_USED:                  # a value read only from a page image is never a plain PASS or FAIL
        used = ", ".join(dict.fromkeys(_IMAGE_USED))
        _IMAGE_USED.clear()
        if status in (PASS, FAIL):
            files = ", ".join(dict.fromkeys(u.split(": ")[0] for u in used.split(", ")))
            outcome = "found no difference" if status == PASS else "found a difference"
            issues = issues + [Issue(files, "Values read from an image", "-", "-",
                                     f"the check {outcome} on values that Claude read from a page image ({used}) and that the scan "
                                     "reader did not also see; please confirm them against the original")]
            status = REVIEW
    disc = "; ".join(f"{i.field}: {i.explanation}" for i in issues if i.status in (FAIL, REVIEW))
    return Item(rule_id, title, status, values, expected, disc, issues, list(verified or []), facts=list(facts or []))


# ---------------------------------------------------------------- rule 1: MAWB Car No.
def _car_entry(cfg: dict, consignee: str) -> Optional[dict]:
    for e in cfg.get("fixed_values", {}).get("MAWB_CAR_NO_BY_CONSIGNEE", []):
        if name_relation(consignee, e["party"]).kind in ("IDENTICAL", "FORMAT_ONLY", "SHORTENED"):
            return e
    return None


def _same_car(a: str, b: str) -> bool:
    return re.sub(r"[\s\-]+", "", a).upper() == re.sub(r"[\s\-]+", "", b).upper()


def rule_car_no(docs: list[DocData], shipment: Optional[str], cfg: dict) -> Item:
    """The Car No. on a master air waybill is fixed per party: the consignee named on that waybill (config
    fixed_values.MAWB_CAR_NO_BY_CONSIGNEE). A consignee with no entry is 'not configured'; nothing is guessed."""
    title = "Rule 1 - MAWB Car No. is the fixed value for its consignee"
    if shipment == "SEA":
        return Item("CAR_NO", title, NA, [], "", "Applies to air shipments only.")
    masters = [d for d in docs if d.doc_type == "MAWB"]
    if not masters:
        return Item("CAR_NO", title, NA, [], "the fixed Car No. of the consignee", "No master air waybill came with this email.")   # nothing to check, nothing said
    issues: list[Issue] = []
    values: list[str] = []
    expected: list[str] = []
    for d in masters:
        car, cons = _get(d, ["CAR_NO"]), _get(d, ["CONSIGNEE"])
        values.append(f"{_name(d, cfg)}: Car No. {car.value if car else 'not read'}; consignee {cons.value if cons else 'not read'}")
        if cons is None:
            issues.append(Issue(d.filename, "MAWB Car No.", car.value if car else "not read", "-",
                                f"{_why_absent(d, 'consignee')}, so I cannot tell whose fixed Car No. applies"))
            continue
        entry = _car_entry(cfg, cons.value)
        if entry is None:
            issues.append(Issue(d.filename, "MAWB Car No.", car.value if car else "not read", "not configured",
                                f"no fixed Car No. is configured for the consignee '{cons.value}', so it cannot be verified. "
                                "Please add it to config/checkpoints.json (fixed_values.MAWB_CAR_NO_BY_CONSIGNEE)"))
            continue
        expected.append(f"{entry['car_no']} (for {entry['party']})")
        if car is None:
            issues.append(Issue(d.filename, "MAWB Car No.", "not read", entry["car_no"], _why_absent(d, "Car No.")))
        elif not _same_car(car.value, entry["car_no"]):
            issues.append(Issue(d.filename, "MAWB Car No.", car.value, entry["car_no"],
                                f"the Car No. is not the fixed value for {entry['party']}", FAIL))
    proof = [f"MAWB Car No. {x} is the fixed value for its consignee" for x in dict.fromkeys(e.split(" (for ")[0] + " (" + e.split(" (for ")[1] if " (for " in e else e for e in expected)]
    return _item("CAR_NO", title, issues, values, "; ".join(dict.fromkeys(expected)) or "the fixed Car No. of the consignee", verified=proof)


# ---------------------------------------------------------------- rule 2: gross weight above net weight, per invoice
def rule_net_gross(docs: list[DocData], cfg: dict) -> Item:
    """Gross weight must be higher than net weight on every invoice and packing list that states both. A document that
    states no weights (an invoice usually does not) is not checked and nothing is said about it (owner 2026-12-09)."""
    title = "Rule 2 - gross weight is higher than net weight (each invoice and packing list)"
    issues, values = [], []
    for d in (x for x in docs if x.doc_type in ("COMMERCIAL_INVOICE", "PACKING_LIST")):
        g, n = _get(d, ["GROSS_WEIGHT"]), _get(d, ["NET_WEIGHT"])
        if g is None or n is None:
            continue
        values.append(f"{_name(d, cfg)}: gross {g.value}; net {n.value}")
        qg, qn = parse_weight_kg(g.value), parse_weight_kg(n.value)
        if qg is None or qn is None:
            issues.append(Issue(d.filename, "Gross and net weight", g.value, n.value, "a weight could not be read as a number"))
        elif qg.value <= qn.value:
            word = "equal to" if qg.value == qn.value else "lower than"
            issues.append(Issue(d.filename, "Gross weight", g.value, n.value,
                                f"the gross weight is {word} the net weight; the gross weight must be higher", FAIL))
    if not values:
        return Item("NET_GROSS", title, NA, [], "gross weight higher than net weight", "No document states both weights.")
    return _item("NET_GROSS", title, issues, values, "gross weight higher than net weight",
                 verified=[f"Gross weight is higher than net weight on {v}" for v in values])


# ---------------------------------------------------------------- rule 4: invoice gross weight = packing list gross weight
def rule_invoice_pl_gross(docs: list[DocData], cfg: dict) -> Item:
    """The invoice's total gross weight equals the packing list's. An invoice that states no weight is not checked
    (the weights are on the packing list only) and nothing is said about it."""
    title = "Rule 4 - invoice and packing list state the same gross weight"
    invoices = [d for d in docs if d.doc_type == "COMMERCIAL_INVOICE" and _get(d, ["GROSS_WEIGHT"]) is not None]
    lists = [d for d in docs if d.doc_type == "PACKING_LIST"]
    if not invoices or not lists:
        return Item("INVOICE_PL_GROSS", title, NA, [], "the same total gross weight on both", "The invoice states no gross weight, so there is nothing to compare.")
    issues, values = [], []
    for inv in invoices:
        gi = _get(inv, ["GROSS_WEIGHT"])
        for pl in lists:
            gp = _get(pl, ["GROSS_WEIGHT"])
            values.append(f"{_name(inv, cfg)}: {gi.value}; {_name(pl, cfg)}: {gp.value if gp else 'not stated'}")
            if gp is None:
                issues.append(Issue(pl.filename, "Gross weight", "-", gi.value, f"{_why_absent(pl, 'total gross weight')}; the invoice states {gi.value}"))
                continue
            rel = relation("WEIGHT", gi, gp)
            if rel.kind == "EQUAL":
                continue
            qi, qp = parse_weight_kg(gi.value), parse_weight_kg(gp.value)
            diff = ""
            if qi is not None and qp is not None:
                diff = f" Difference: {format_exact(qi.value - qp.value, unit='kg')} (invoice minus packing list)."
            if rel.kind == "ROUNDED":
                issues.append(Issue(f"{inv.filename} / {pl.filename}", "Gross weight", gi.value, gp.value,
                                    "the values differ only in the number of decimals shown; please confirm." + diff))
            else:
                issues.append(Issue(f"{inv.filename} / {pl.filename}", "Gross weight", gi.value, gp.value,
                                    "the gross weights are not the same." + diff, FAIL if rel.kind != "UNPARSED" else REVIEW))
    return _item("INVOICE_PL_GROSS", title, issues, values, "the same total gross weight on both",
                 verified=[f"Gross weight {_get(i, ['GROSS_WEIGHT']).value} on the invoice is the same on the packing list" for i in invoices])


# ---------------------------------------------------------------- rule 5: the cargo description is the same on invoice and packing list
def _words(text: str) -> str:
    return " ".join("".join(c if c.isalnum() else " " for c in (text or "").upper()).split())


def _cargo(d: DocData) -> tuple[Optional[DocField], list[DocField]]:
    """The goods description written once for the whole document, and the description of each line."""
    lines = []
    for r in d.line_items:
        text = (r.get("description") or "").strip()
        if text:
            lines.append(DocField("GOODS_DESCRIPTION", text, int(r.get("page") or 1), r.get("snippet") or text))
    return _get(d, ["GOODS_DESCRIPTION"]), lines


# ---------------------------------------------------------------- rule 3: transport document against invoice and packing list
# (label, own fields, kind, concept for the usual-difference table, base fields, how a difference counts)
_ROWS = [
    ("Shipper", ["SHIPPER"], "NAME", "exporter_name", ["SELLER", "SHIPPER"], "strict"),
    ("Consignee", ["CONSIGNEE"], "NAME", "importer_name", ["BUYER", "CONSIGNEE"], "strict"),
    ("Number of packages", ["PACKAGES"], "COUNT", "packages", ["PACKAGES"], "strict"),
    ("Gross weight", ["GROSS_WEIGHT"], "WEIGHT", "gross_weight", ["GROSS_WEIGHT"], "strict"),
    ("Loading port / airport", ["PORT_OF_LOADING", "AIRPORT_DEPARTURE"], "TEXT", "port_of_loading", ["PORT_OF_LOADING", "AIRPORT_DEPARTURE"], "confirm"),
    ("Discharge port / airport", ["PORT_OF_DISCHARGE", "AIRPORT_DESTINATION"], "TEXT", "port_of_discharge", ["PORT_OF_DISCHARGE", "AIRPORT_DESTINATION"], "confirm"),
]
_REQUIRED = {"Shipper", "Consignee", "Number of packages", "Gross weight"}


def _row_status(kind: str, rel_kind: str, how: str) -> Optional[str]:
    if rel_kind == "EQUAL":
        return None
    if how == "confirm" or rel_kind in _WRITTEN_DIFFERENTLY:
        return REVIEW
    return FAIL


def _transport_issues(t: DocData, base: list[DocData], rules: Rules, cfg: dict, docs: list[DocData]) -> list[Issue]:
    issues: list[Issue] = []
    for label, own_names, kind, concept, base_names, how in _ROWS:
        if label in ("Number of packages", "Gross weight"):
            continue                                              # the Bill of Lading / Air Waybill use case checks these against the packing list
        mine = _get(t, own_names)
        theirs = [(b, _get(b, base_names)) for b in base]
        theirs = [(b, f) for b, f in theirs if f is not None]
        if mine is None:
            if label in _REQUIRED and theirs:
                issues.append(Issue(t.filename, label, "-", "; ".join(f"{_name(b, cfg)}: {f.value}" for b, f in theirs),
                                    f"{_why_absent(t, label.lower())}, so it could not be compared"))
            continue
        if not theirs:
            if label in _REQUIRED:
                issues.append(Issue(t.filename, label, mine.value, "-",
                                    f"neither the commercial invoice nor the packing list states the {label.lower()}, so it could not be compared"))
            continue
        for b, f in theirs:
            rel = relation(kind, mine, f)
            status = _row_status(kind, rel.kind, how)
            if status is None:
                continue
            why = "the values are written differently; please confirm they mean the same"
            if kind == "WEIGHT":
                qa, qb = parse_weight_kg(mine.value), parse_weight_kg(f.value)
                if qa is not None and qb is not None:
                    why += f". Difference: {format_exact(qa.value - qb.value, unit='kg')} (transport document minus {rules.label(b.doc_type)})"
            normal = _normal_reason(rules, concept, t.doc_type, b.doc_type)
            if normal:
                status, why = REVIEW, f"usually normal: {normal}; please confirm"
            elif status == FAIL:
                why = "the values are not the same"
                if kind == "WEIGHT":
                    qa, qb = parse_weight_kg(mine.value), parse_weight_kg(f.value)
                    if qa is not None and qb is not None:
                        why += f". Difference: {format_exact(qa.value - qb.value, unit='kg')} (transport document minus {rules.label(b.doc_type)})"
            issues.append(Issue(f"{t.filename} / {b.filename}", label, mine.value, f.value, why, status))
    # notify party (only where the document has one); "same as consignee" needs no comparison
    notify = _get(t, ["NOTIFY_PARTY"])
    if notify is not None and "SAME AS CONSIGNEE" not in notify.value.upper():
        for b in base:
            f = _get(b, ["BUYER", "CONSIGNEE"])
            if f is not None and relation("NAME", notify, f).kind != "EQUAL":
                issues.append(Issue(f"{t.filename} / {b.filename}", "Notify party", notify.value, f.value,
                                    "the notify party is not the consignee named on the invoice or packing list; please confirm it is intended"))
    # references
    own_no = {"MAWB": "MAWB_NO", "HAWB": "HAWB_NO"}.get(t.doc_type, "BL_NO")
    if _get(t, [own_no]) is None:
        issues.append(Issue(t.filename, "Document number", "-", "-", _why_absent(t, "document number")))
    if t.doc_type == "HAWB":
        ref_master = _get(t, ["MAWB_NO"])
        for m in (d for d in docs if d.doc_type == "MAWB"):
            mn = _get(m, ["MAWB_NO"])
            if ref_master is not None and mn is not None and relation("ID", ref_master, mn).kind != "EQUAL":
                issues.append(Issue(f"{t.filename} / {m.filename}", "Master air waybill number", ref_master.value, mn.value,
                                    "the master number quoted on the house waybill is not the master waybill's number", FAIL))
    inv_no = {d.doc_key or (_get(d, ["INVOICE_NO"]).value if _get(d, ["INVOICE_NO"]) else None) for d in base if d.doc_type == "COMMERCIAL_INVOICE"} - {None}
    quoted = _get(t, ["INVOICE_NO"]) if t.doc_type in SEA_TYPES else None        # owner 2026-12-10: never compared with an air waybill
    if quoted is not None and inv_no and not any(relation("ID", quoted, DocField("INVOICE_NO", n, 1, "")).kind == "EQUAL" for n in inv_no):
        issues.append(Issue(t.filename, "Invoice number", quoted.value, "; ".join(sorted(inv_no)),
                            "the invoice number quoted on the transport document is not the invoice's number", FAIL))
    # owner rule: master documents say freight prepaid, house documents say freight collect
    want = rules.freight_by_document.get(t.doc_type)
    ft = _get(t, ["FREIGHT_TERMS"])
    if want and ft is not None:
        said = freight_said(ft.value)
        if said is None:
            issues.append(Issue(t.filename, "Freight terms", ft.value, want, "it does not clearly say prepaid or collect"))
        elif said != want:
            issues.append(Issue(t.filename, "Freight terms", ft.value, f"freight {want.lower()}",
                                f"this kind of document should say freight {want.lower()}", FAIL))
    elif want and ft is None:
        issues.append(Issue(t.filename, "Freight terms", "-", f"freight {want.lower()}", _why_absent(t, "freight terms")))
    return issues


def rule_transport_match(docs: list[DocData], shipment: Optional[str], rules: Rules, cfg: dict) -> list[Item]:
    types = {"AIR": AIR_TYPES, "SEA": SEA_TYPES}.get(shipment or "", AIR_TYPES + SEA_TYPES)
    base = [d for d in docs if d.doc_type in BASE_TYPES]
    out: list[Item] = []
    present = [d for d in docs if d.doc_type in types]
    if not present:
        wanted = "an air waybill (MAWB / HAWB) or a bill of lading (MBL / HBL)"
        return [Item("TRANSPORT_MATCH", "Rule 3 - transport document matches the invoice and packing list", REVIEW, [],
                     "shipper, consignee, goods, packages, gross weight and references agree",
                     f"No transport document came with this email: {wanted}.",
                     [Issue("-", "Transport document", "-", "-", f"no transport document came with this email: {wanted}")])]
    if not base:
        return [Item("TRANSPORT_MATCH", "Rule 3 - transport document matches the invoice and packing list", REVIEW, [],
                     "shipper, consignee, goods, packages, gross weight and references agree",
                     "No commercial invoice or packing list came with this email.",
                     [Issue("-", "Commercial invoice / packing list", "-", "-", "neither came with this email, so nothing could be compared")])]
    for t in types:
        for d in (x for x in present if x.doc_type == t):
            out.append(_item("TRANSPORT_MATCH", f"Rule 3 - {cfg['transport_labels'][t]} matches the invoice and packing list",
                             _transport_issues(d, base, rules, cfg, docs), [f"checked: {_name(d, cfg)}"],
                             "shipper, consignee, notify party, packages, gross weight and references agree",
                             verified=[f"{_name(d, cfg)[0].upper() + _name(d, cfg)[1:]} matches the invoice and packing list (shipper, consignee, ports, references, freight terms)"]))
    return out


# ---------------------------------------------------------------- shipment dates
def _dates(docs: list[DocData], names: list[str]) -> list[tuple[DocData, DocField, Optional[dt.date]]]:
    out = []
    for d in docs:
        f = _get(d, names)
        if f is not None:
            p = parse_date(f.value)
            out.append((d, f, p.value if p else None))
    return out


def shipment_dates(docs: list[DocData], shipment: Optional[str], cfg: dict) -> UseCase:
    uc = UseCase("SHIPMENT_DATES", "Shipment Date Validation")
    df = cfg["date_fields"]
    inv = _dates([d for d in docs if d.doc_type == "COMMERCIAL_INVOICE"], df["invoice_date"])
    shipd = _dates(docs, df["shipment_date"])
    bl = _dates([d for d in docs if d.doc_type in SEA_TYPES], df["bl_on_board_date"])
    awb = _dates([d for d in docs if d.doc_type in AIR_TYPES], df["awb_on_board_date"])
    awb_issue = _dates([d for d in docs if d.doc_type in AIR_TYPES], df["awb_date"])
    values = []
    for label, rows in (("Invoice date", inv), ("Shipment date", shipd), ("BL on board date", bl),
                        ("AWB on board date (flight date)", awb), ("AWB date", awb_issue)):
        values += [f"{label}: {re.sub(r'[T ]00:00:00(\.0+)?$', '', f.value)} ({_name(d, cfg)})" for d, f, _ in rows] or ([f"{label}: not stated"] if label != "AWB date" else [])
    issues: list[Issue] = []
    for rows in (shipd, bl, awb, awb_issue, inv):                      # a date that cannot be read as a date
        for d, f, p in rows:
            if p is None and any(ch.isdigit() for ch in f.value) and not re.search(r"(?i)\b(?:around|after|within|days?|weeks?)\b", f.value):
                issues.append(Issue(d.filename, "Date", f.value, "-", "the date could not be read as a date"))
    # each field is its own field: master and house must agree with each other, but equal dates are never flagged
    for label, rows, kinds in (("BL on board date", bl, SEA_TYPES), ("AWB on board date", awb, AIR_TYPES)):
        known = [(d, f, p) for d, f, p in rows if p is not None]
        for i, (d1, f1, p1) in enumerate(known):
            for d2, f2, p2 in known[i + 1:]:
                if p1 != p2 and d1.doc_type != d2.doc_type:
                    issues.append(Issue(f"{d1.filename} / {d2.filename}", label, f1.value, f2.value,
                                        "the master and house documents show different dates", FAIL))
    # the timeline: invoice first, then issue of the waybill, then the movement
    movement = [(d, f, p, "Shipment date") for d, f, p in shipd] + [(d, f, p, "BL on board date") for d, f, p in bl] \
        + [(d, f, p, "AWB on board date") for d, f, p in awb]
    for di, fi, pi in inv:
        for d, f, p, label in movement:
            if pi and p and pi > p:
                issues.append(Issue(f"{di.filename} / {d.filename}", f"Invoice date / {label}", fi.value, f.value,
                                    f"the invoice is dated after the {label.lower()}; please confirm"))
    for d, f, p in awb_issue:
        for d2, f2, p2 in awb:
            if d2 is d and p and p2 and p > p2:
                issues.append(Issue(d.filename, "AWB date / AWB on board date", f.value, f2.value,
                                    "the waybill is dated after the flight date; please confirm"))
    # the date that belongs to this kind of shipment must be there
    if shipment == "SEA" and any(d.doc_type in SEA_TYPES for d in docs):
        for d in (x for x in docs if x.doc_type in SEA_TYPES and not _get(x, df["bl_on_board_date"])):
            issues.append(Issue(d.filename, "BL on board date", "-", "-", _why_absent(d, "on board date")))
    if shipment == "AIR":
        for d in (x for x in docs if x.doc_type in AIR_TYPES and not _get(x, df["awb_on_board_date"])):
            issues.append(Issue(d.filename, "AWB on board date (flight date)", "-", "-", _why_absent(d, "flight date")))
    uc.items.append(_item("DATES", "Dates are consistent, each field checked on its own", issues, values,
                          "each date as stated; master and house agree; the invoice is not dated after the shipment",
                          empty_status=PASS if (inv or shipd or bl or awb) else REVIEW,
                          verified=["Dates are consistent: " + "; ".join(v for v in values if "not stated" not in v) + ". No master and house dates disagree and the invoice is not dated after the shipment"]))
    if not (inv or shipd or bl or awb):
        uc.items[-1].issues.append(Issue("-", "Dates", "-", "-", "no shipment date, on-board date, flight date or invoice date could be read"))
        uc.items[-1].discrepancy = "no date could be read"
    return uc


# ---------------------------------------------------------------- HSN codes
def _norm_text(s: str) -> str:
    return " ".join((s or "").upper().split())


def _supporting_hsn(row: dict, others: list[DocData], cfg: dict) -> Optional[tuple[str, str]]:
    part, desc = _norm_text(row.get("part_number", "")), _norm_text(row.get("description", ""))
    for d in others:
        for r in d.line_items:
            code = (r.get("hsn") or "").strip()
            if not code:
                continue
            if (part and _norm_text(r.get("part_number", "")) == part) or (not part and desc and _norm_text(r.get("description", "")) == desc):
                return _name(d, cfg), code
    return None


def hsn_verification(docs: list[DocData], cfg: dict, results: Optional[list] = None) -> UseCase:
    """HSN Code Verification (owner decision 2026-12-09): an invoice with no HSN codes is not checked and nothing is shown.
    An invoice that has codes has its codes and descriptions checked on ICEGATE (results come from services/hsn_check.py
    evaluate_hsn); only the codes that are wrong, or could not be checked, are listed. Nothing is ever assigned."""
    from .hsn_check import NOT_CONFIRMED
    uc = UseCase("HSN_CODES", "HSN Code Verification")
    for inv in (d for d in docs if d.doc_type == "COMMERCIAL_INVOICE"):
        with_code = [r for r in inv.line_items if (r.get("hsn") or "").strip()]
        doc_level = _get(inv, ["HSN_CODE"])
        if not with_code and doc_level is None:
            continue                                            # no HSN codes on this invoice: nothing to check, nothing to show
        issues: list[Issue] = []
        mine = [x for x in (results or []) if x.line.filename == inv.filename]
        wrong = [x for x in mine if x.result == "INVALID"]                      # not a valid HSN code at all: a mistake
        for x in wrong:
            where = f"line {x.line.line_no}" if x.line.line_no != "-" else "the invoice"
            issues.append(Issue(inv.filename, f"HSN code ({where})", f"{x.line.hsn} - {x.line.description or 'no description'}",
                                x.official or "-", f"the code is not a valid HSN code: {x.reason.rstrip('.')}", FAIL))
        # owner 2026-12-10: every code whose description does not fully match (partly or not) goes into ONE 'other category' line
        other = list(dict.fromkeys(x.line.hsn for x in mine if x.result in ("PARTIAL", "MISMATCH")))
        if other:                                     # owner 2026-12-09: one grouped line with the codes, not a long text per code
            issues.append(Issue(inv.filename, "HSN codes (other category)", ", ".join(other), "-",
                                (f"these {len(other)} HSN codes are" if len(other) > 1 else "this HSN code is")
                                + " in another category: the description does not fully match the code; please confirm with the customs broker", REVIEW))
        open_ = [x for x in mine if x.result == NOT_CONFIRMED]
        if results is None or open_:
            reasons = "; ".join(dict.fromkeys(x.reason for x in open_)) or "the check could not be completed"
            issues.append(Issue(inv.filename, "HSN codes", f"{len(open_) or 'the'} code(s) could not be checked", "-",
                                f"the codes and descriptions could not be checked on ICEGATE: {reasons}"))
        missing = sum(1 for r in inv.line_items if not (r.get("hsn") or "").strip()) if with_code else 0
        if missing:
            issues.append(Issue(inv.filename, "HSN code", f"{missing} of {len(inv.line_items)} product lines have no HSN code", "-",
                                "some lines have an HSN code and some do not; the missing ones were not assigned"))
        checked = len([x for x in mine if x.result in ("MATCH", "PARTIAL", "MISMATCH")])
        good = len([x for x in mine if x.result == "MATCH"])
        codes_ok = ", ".join(dict.fromkeys(x.line.hsn for x in mine if x.result == "MATCH"))
        proof = ([f"HSN code(s) {codes_ok} checked on ICEGATE: all {good} line(s) match their description"] if not issues and mine else [])
        values = (proof if proof else [f"{x.line.hsn} (line {x.line.line_no}): {x.reason}" for x in wrong])
        item = _item("HSN", f"HSN codes and descriptions - {_name(inv, cfg)}", issues, values,
                     "every HSN code valid and its description correct for that code", verified=proof)
        if issues:
            item.discrepancy = (f"{len(wrong)} wrong, {len(other)} other category, {len(open_)} not checked out of {len(mine)} code(s)"
                                if mine else item.discrepancy)
        uc.items.append(item)
    return uc


# ---------------------------------------------------------------- the checkpoint
def run_document_verification(docs: list[DocData], rules: Optional[Rules] = None, cfg: Optional[dict] = None,
                              drafts: Optional[dict[str, str]] = None, extra: Optional[list[Item]] = None,
                              case_line: str = "", hsn_results: Optional[list] = None) -> CheckpointResult:
    rules, cfg = rules or load_rules(), cfg or load_config()
    _IMAGE_USED.clear()
    shipment, note = detect_shipment_type(docs)
    mandatory = UseCase("MANDATORY_RULES", "Mandatory Verification Rules")
    mandatory.items = [rule_car_no(docs, shipment, cfg)]
    _IMAGE_USED.clear()
    mandatory.items.append(rule_net_gross(docs, cfg))
    _IMAGE_USED.clear()
    mandatory.items += rule_transport_match(docs, shipment, rules, cfg)
    _IMAGE_USED.clear()
    mandatory.items.append(rule_invoice_pl_gross(docs, cfg))
    _IMAGE_USED.clear()
    mandatory.items += [x for x in (extra or []) if x is not None]
    from .checkpoint_documents import air_waybill, bill_of_lading, invoice_document, packing_list
    cases = [mandatory]
    for build in (invoice_document, packing_list, bill_of_lading, air_waybill):
        _IMAGE_USED.clear()
        try:
            cases.append(build(docs, cfg))
        except Exception as exc:         # one use case failing must not lose the whole report: say so and carry on with the others
            from ..core.logger import get_logger
            get_logger("advantaalogix.checkpoints").warning("use case %s failed (%s)", build.__name__, type(exc).__name__)
            name = build.__name__.replace("_", " ").title()
            cases.append(UseCase(build.__name__.upper(), name, [_item(
                build.__name__.upper(), name, [Issue("-", name, "-", "-",
                                                     f"this check could not be completed because of an internal error ({type(exc).__name__}); nothing was estimated")],
                [], "the check completes")]))
    _IMAGE_USED.clear()
    cases.append(shipment_dates(docs, shipment, cfg))
    _IMAGE_USED.clear()
    cases.append(hsn_verification(docs, cfg, hsn_results))
    _IMAGE_USED.clear()
    info = _shipment_info(docs, shipment, note, cfg) + ([case_line] if case_line else [])
    _IMAGE_USED.clear()
    for d in docs:
        info += [f"{n[len('READING NOTE: '):]} ({d.filename})" for n in d.notes if n.startswith("READING NOTE: ")]
        if d.vision_pages:
            info.append(f"Read from the page image by Claude (poor scan): {d.filename}, page(s) {', '.join(map(str, d.vision_pages))}")
    order = {t: i for i, t in enumerate(rules.doc_order)}
    titles = {d.filename: f"{rules.label(d.doc_type).upper()} - {d.filename}"
              for d in sorted(docs, key=lambda x: order.get(x.doc_type, 99))}
    return CheckpointResult(shipment, note, info, cases, drafts or {}, titles)


def _numbers(docs: list[DocData], types: tuple[str, ...], names: list[str]) -> list[str]:
    out = []
    for d in docs:
        if d.doc_type in types:
            f = _get(d, names)
            if f is not None:
                out.append(f.value)
    return out


def _shipment_info(docs: list[DocData], shipment: Optional[str], note: str, cfg: dict) -> list[str]:
    df = cfg["date_fields"]
    lines = [f"Shipment type: {'Air' if shipment == 'AIR' else 'Sea' if shipment == 'SEA' else 'Could not be told'} ({note})"]
    if shipment != "SEA":
        lines.append("MAWB number: " + (", ".join(_numbers(docs, ("MAWB",), ["MAWB_NO"])) or "not found"))
        lines.append("HAWB number: " + (", ".join(_numbers(docs, ("HAWB",), ["HAWB_NO"])) or "not found"))
    if shipment != "AIR":
        lines.append("MBL number: " + (", ".join(_numbers(docs, ("BILL_OF_LADING_MASTER",), ["BL_NO"])) or "not found"))
        lines.append("HBL number: " + (", ".join(_numbers(docs, ("BILL_OF_LADING_HOUSE",), ["BL_NO"])) or "not found"))
    inv = _numbers(docs, ("COMMERCIAL_INVOICE",), ["INVOICE_NO"])
    lines.append("Invoice number: " + (", ".join(inv) or "not stated on the invoice"))
    pl = [d.doc_key or (_get(d, ["INVOICE_NO"]).value if _get(d, ["INVOICE_NO"]) else d.filename) for d in docs if d.doc_type == "PACKING_LIST"]
    lines.append("Packing list reference: " + (", ".join(pl) or "no packing list"))
    for label, key, types in (("Invoice date", "invoice_date", ("COMMERCIAL_INVOICE",)), ("Shipment date", "shipment_date", None),
                              ("BL on board date", "bl_on_board_date", SEA_TYPES), ("AWB on board date (flight date)", "awb_on_board_date", AIR_TYPES)):
        vals = [f.value for d in docs if types is None or d.doc_type in types for f in [_get(d, df[key])] if f is not None]
        lines.append(f"{label}: " + (", ".join(dict.fromkeys(vals)) or "not stated"))
    return lines


# ---------------------------------------------------------------- the report and the email
def issue_values(x: Issue) -> list[str]:
    """What each document says, named by the document (never 'first' and 'second')."""
    if " / " in x.document:
        a, b = x.document.split(" / ", 1)
        return [f"{a} says: {x.value_a}", f"{b} says: {x.value_b}"]
    out = []
    if x.value_a != "-":
        out.append(f"{x.document} says: {x.value_a}")
    if x.value_b != "-":
        out.append(f"Expected or other value: {x.value_b}")
    return out


def render_report(r: CheckpointResult, show_mandatory: bool = False, show_details: bool = False) -> list[str]:
    """Nothing, unless show_details is set (owner decision 2026-12-09: the email shows only what is wrong or missing, in
    the final summary). Everything is still checked and recorded. With details: shipment information, the use-case results
    (the Mandatory Verification Rules only when show_mandatory), what needs attention, the overall status."""
    if not show_details:
        return []
    out = ["A. SHIPMENT INFORMATION"] + [f"- {x}" for x in r.info]
    for name, how in r.drafts.items():
        out.append(f"- Treated as a draft: {name} ({how})")
    shown = [uc for uc in r.use_cases if uc.items and (show_mandatory or uc.id != "MANDATORY_RULES")]
    if shown:
        out += ["", "B. VERIFICATION RESULTS"]
        for uc in shown:
            out += ["", uc.name.upper()]
            for it in uc.items:
                out += [f"{it.title}", f"  Result: {STATUS_TEXT[it.status]}"]
                if it.document_values:
                    out += [f"  Document values: {v}" for v in it.document_values]
                if it.expected:
                    out.append(f"  Expected: {it.expected}")
                if it.discrepancy and it.status != PASS:
                    out.append(f"  Discrepancy: {it.discrepancy}")
    out += ["", "C. WHAT NEEDS ATTENTION"]
    bad = [(it, x) for it in r.items for x in it.issues if x.status in (FAIL, REVIEW)]
    if not bad:
        out.append("Nothing. Every check passed.")
    for n, (it, x) in enumerate(bad, 1):
        out += [f"{n}. {x.document} - {BOLD_ON}{x.field}{BOLD_OFF} [{x.status}]"] + [f"   {v}" for v in issue_values(x)]             + [f"   {BOLD_ON}{x.explanation}{BOLD_OFF}"]
    out += ["", "D. OVERALL VERIFICATION STATUS", OVERALL_TEXT[r.overall]]
    return out


_DOCUMENT_USE_CASES = ("INVOICE_DOCUMENT", "PACKING_LIST_CHECKS", "BILL_OF_LADING_CHECKS", "AIR_WAYBILL_CHECKS")


def verified_lines(r: CheckpointResult, title: str = "WHAT I VERIFIED") -> list[str]:
    """What was checked and found right. The document use cases are listed document by document (the invoice, the packing
    list, each bill of lading or air waybill); the other checks follow under their own heading."""
    out: list[str] = []
    for uc in r.use_cases:
        groups: dict[str, list[str]] = {}
        for it in uc.items:
            lines: list[str] = []
            if it.verified:                                              # a check that passed is listed even when another check of the same item failed
                lines = [f"- {x}" for x in it.verified]
            if it.status == PASS:
                if not it.verified and not it.facts:
                    what = re.sub(r"^Rule \d+ - ", "", it.title)
                    lines = [f"- {what}: {v}" for v in it.document_values] or [f"- {what}"]
            lines += [f"- {x}" for x in it.facts]                       # what the document shows is listed whatever the result
            if not lines:
                continue
            key = it.document if uc.id in _DOCUMENT_USE_CASES and it.document else ""
            groups.setdefault(key, []).extend(lines)
        for doc, lines in groups.items():
            heading = uc.name.upper() + (f" - {doc}" if doc else "")
            out += [f"{BOLD_ON}{heading}{BOLD_OFF}"] + lines + [""]          # the document's name is bold too (HTML)
    return [title, ""] + out if out else []


ALL_CORRECT = "Everything is correct. There are no errors. No action is needed."


def _closing_line(n: int, x: Issue) -> str:
    """One numbered line, in full (nothing is cut). The field and the description of the error are bold in the HTML version."""
    vals = issue_values(x)
    where = "" if x.document == "-" else f"{x.document}. "
    middle = ("; ".join(vals) + ". ") if vals else where
    return f"{n}. {BOLD_ON}{x.field}:{BOLD_OFF} {middle}{BOLD_ON}{x.explanation.rstrip('.')}.{BOLD_OFF}"


def _group_by_document(r: CheckpointResult, issues: list[Issue]) -> list[tuple[str, list[Issue]]]:
    """The issues grouped by the document they are about (the first document named), in document order, then general ones."""
    groups: dict[str, list[Issue]] = {}
    for x in issues:
        first = x.document.split(" / ")[0] if x.document != "-" else ""
        groups.setdefault(r.doc_titles.get(first, first.upper() if first else "GENERAL"), []).append(x)
    ordered = [t for t in r.doc_titles.values() if t in groups] + [t for t in groups if t not in r.doc_titles.values() and t != "GENERAL"]
    return [(t, groups[t]) for t in ordered] + ([("GENERAL", groups["GENERAL"])] if "GENERAL" in groups else [])


def _numbered_by_document(r: CheckpointResult, issues: list[Issue]) -> list[str]:
    out, n = [], 0
    for title, items in _group_by_document(r, issues):
        out.append(f"{BOLD_ON}{title}{BOLD_OFF}")
        for x in items:
            n += 1
            out.append(_closing_line(n, x))
    return out


def render_closing(r: CheckpointResult) -> list[str]:
    """The last thing in the email, so the reader knows what to do next (owner request 2026-12-09). It says 'everything is
    correct' only when every check passed; otherwise it lists the mistakes and what could not be confirmed, document by
    document."""
    out = ["FINAL SUMMARY - WHAT TO DO NEXT"]
    if r.overall == VERIFIED:
        return out + [ALL_CORRECT]
    mistakes = [x for it in r.items for x in it.issues if x.status == FAIL]
    open_points = [x for it in r.items for x in it.issues if x.status == REVIEW]
    if mistakes:
        out += ["Not everything is correct. There are a few mistakes, given below:", "MISTAKES"]
        out += _numbered_by_document(r, mistakes)
    else:
        out.append("I found no mistakes, but I could not confirm everything.")
    if open_points:
        out.append("MISSING OR NOT CONFIRMED")
        out += _numbered_by_document(r, open_points)
    out.append("NEXT STEP")
    step = []
    if mistakes:
        step.append("Please correct the mistakes above, or explain the difference, and send the corrected documents as a reply to this email.")
    if open_points:
        step.append("Please send the missing information or confirm the open points above.")
    out.append(" ".join(step))
    return out


def build_reply(r: CheckpointResult, first_name: str = "", summary: Optional[list[str]] = None, show_mandatory: bool = False, show_details: bool = False) -> str:
    """The email to the sender: verdict first; a confirmation only when every check passed."""
    fails = sum(1 for _, x in [(i, x) for i in r.items for x in i.issues] if x.status == FAIL)
    reviews = sum(1 for _, x in [(i, x) for i in r.items for x in i.issues] if x.status == REVIEW)
    head = [f"Hi {first_name}," if first_name else "Hello,", "", "Thank you for sending the documents.", ""]
    if r.overall == VERIFIED:
        head += ["Document verification result: " + OVERALL_TEXT[VERIFIED],
                 "This is a confirmation: every mandatory check passed."]
    elif r.overall == FAILED:
        head += ["Document verification result: " + OVERALL_TEXT[FAILED],
                 f"I found {fails} discrepanc{'y' if fails == 1 else 'ies'}" + (f" and {reviews} point{'s' if reviews != 1 else ''} to confirm" if reviews else "")
                 + ". The documents are not verified. Please send a clarification, or corrected documents, for the points listed below."]
    else:
        head += ["Document verification result: " + OVERALL_TEXT[PENDING],
                 f"{reviews} point{'s' if reviews != 1 else ''} could not be verified. The documents are not yet verified. "
                 "Please send the missing information or confirm the points listed below."]
    out = head + [""]
    if summary and show_details:
        out += summary + [""]
    shown = render_report(r, show_mandatory, show_details)
    # everything verified: the list comes before the summary; otherwise what DID pass is shown at the end, after what is wrong
    before = verified_lines(r) if r.overall == VERIFIED else []
    after = [] if r.overall == VERIFIED else verified_lines(r, "WHAT ELSE WAS VERIFIED (these checks passed)")
    out += shown + ([""] if shown else []) + before + render_closing(r) + ([""] + after if after else [])
    out += ["", "This is a documentary check only. Nothing was changed in any document.",
            "", SIGNATURE]
    return "\n".join(out).rstrip() + "\n"


def _arithmetic_detail(working: list[str]) -> str:
    """The calculated figure and the figure the document shows, picked by what each working line says (never by position)."""
    total = next((w[len("total "):] for w in working if w.startswith("total ")), None)
    if total is None:
        total = next((w.rsplit(" = ", 1)[-1] for w in working if " = " in w and " shows" not in w), None)
    shown = next((w for w in working if " shows " in w), None)
    if total and shown:
        return f" The calculated figure is {total}; {shown}."
    return ""


def general_errors_item(findings, rules: Rules) -> Optional[Item]:
    """Errors from the general checks (identifiers, totals, duplicates ...) that no checkpoint rule covers. Carried
    into the report so that moving to the checkpoint report loses no genuine discrepancy."""
    covered = {"SEQUENCE", "FREIGHTTERMS", "FOB", "MISSING"}
    own = set(BASE_TYPES + AIR_TYPES + SEA_TYPES)
    issues = []
    for f in findings:
        if f.check == "IDENTIFIER" and "HSN code" in f.title:
            continue                                  # reported once, with its digits, by the HSN use case and the document's own list
        if not f.is_error or f.severity.value == "MINOR" or f.check in covered or f.key.startswith("ARITH|total|"):
            continue          # (the invoice total is a rule of the Invoice Document use case)
        if f.check == "PAIR" and all(o.doc_type in own for o in f.observations):
            continue                                              # the mandatory rules compare these
        text = f.title.rstrip(".") + "."
        if f.check == "ARITHMETIC":
            text += _arithmetic_detail(f.working)
        issues.append(Issue("; ".join(dict.fromkeys(o.filename for o in f.observations)) or "-", f.check.title(), "-", "-", text, FAIL))
    if not issues:
        return None
    return _item("OTHER", "Other document checks (identifiers, totals, duplicates, other documents)", issues, [],
                 "no discrepancies")


def unreadable_item(v) -> Optional[Item]:
    """Files that could not be used and values that could not be read: they stop a document set from being VERIFIED."""
    issues = [Issue(name, "File", "-", "-", f"could not be used: {why}") for name, why in v.unreadable
              if "sheet is empty" not in why]                                  # an empty sheet in a workbook is not a problem
    by_file: dict[str, list[str]] = {}
    for name, why in v.unable:                                           # one line per file, not one per value
        by_file.setdefault(name, []).append(why)
    issues += [Issue(name, "Values that could not be verified", "-", "-", "; ".join(whys)) for name, whys in by_file.items()]
    return _item("UNREADABLE", "Files and values that could not be read", issues, [], "every file and value readable") if issues else None


def reply_for_documents(session, settings, llm, outcome, data: list[DocData], docs, parsed, case_id: Optional[int] = None,
                        rules: Optional[Rules] = None) -> Optional[str]:
    """The checkpoint reply for the documents of this email, or None when the checkpoint is off or the documents are not
    shipping documents (then the general report is used). Audit rows record each result without document values."""
    from .audit import write_audit
    from .doc_summary import summary_lines
    from .draft_check import draft_documents
    from .short_reply import _first_name
    rules = rules or load_rules()
    checked = outcome.verification.docs
    if not getattr(settings, "checkpoints_enabled", True) or not qualifies(checked):
        return None
    drafts = draft_documents(data, docs, parsed.subject, parsed.body_text, rules)
    hsn_results = None
    try:                                           # only invoices that have HSN codes are checked; a failure is reported, not hidden
        from .browser import make_fetcher
        from .hsn_check import evaluate_hsn, hsn_candidates
        if hsn_candidates(checked):
            hsn_results = evaluate_hsn(session, settings, llm, make_fetcher(settings), checked)
        else:
            hsn_results = []
    except Exception as exc:
        from ..core.logger import get_logger
        get_logger("advantaalogix.checkpoints").warning("HSN check failed (%s)", type(exc).__name__)
    result = run_document_verification(
        checked, rules, drafts=drafts, hsn_results=hsn_results,
        extra=[general_errors_item(outcome.verification.findings, rules), unreadable_item(outcome.verification)],
        case_line=f"Case reference: {outcome.report.case_ref}. Version {outcome.round_no}.")
    for uc in result.use_cases:
        for it in uc.items:
            write_audit(session, actor="agent", object_type="Checkpoint", object_id=case_id,
                        action=f"{uc.id}:{it.rule_id}", detail=f"status={it.status}; issues={[(x.field, x.status) for x in it.issues]}")
    write_audit(session, actor="agent", object_type="Checkpoint", object_id=case_id, action="DOCUMENT_VERIFICATION",
                detail=f"overall={result.overall}; shipment={result.shipment_type}")
    show_details = getattr(settings, "checkpoint_show_details", False)
    summary = summary_lines(session, settings, llm, checked, rules) if (settings.document_summary_enabled and show_details) else []     # shown only with details: no Claude call for lines nobody sees
    lead = list(summary) if summary else []
    if outcome.diff is not None and outcome.diff.fixed:
        lead += ([""] if lead else []) + ["FIXED SINCE THE LAST CHECK"] + [f"- {f.title.rstrip('.')}." for f in outcome.diff.fixed]
    return build_reply(result, _first_name(parsed.sender_name), lead or None, getattr(settings, "checkpoint_show_mandatory_results", False),
                       show_details)
