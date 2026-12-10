"""A finding: one thing the person must know, with where it is, both values and what to do."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from ..models.enums import Rating, Severity

SEVERITY_ORDER = {Severity.BLOCKING: 0, Severity.IMPORTANT: 1, Severity.MINOR: 2}
NORMAL_LABEL = "Usually normal - please confirm"

FIELD_PHRASES = {
    "TRANSPORT_DOC_NO": "bill of lading or air waybill number", "VESSEL_OR_FLIGHT": "vessel or flight details",
    "GSTIN": "GSTIN", "IEC": "Importer Exporter Code", "PAN": "PAN", "PO_NO": "purchase order number",
    "PO_DATE": "purchase order date", "PO_TOTAL": "purchase order total", "INVOICE_NO": "invoice number",
    "INVOICE_DATE": "invoice date", "INVOICE_TOTAL": "invoice total", "POLICY_NO": "policy number",
    "SUM_INSURED": "sum insured", "HAWB_NO": "house air waybill number", "MAWB_NO": "master air waybill number",
    "BL_NO": "bill of lading number", "FREIGHT_TERMS": "freight terms", "GROSS_WEIGHT": "gross weight",
    "PACKAGES": "number of packages", "PAYMENT_AMOUNT": "payment amount", "VALUE_DATE": "payment date",
    "EXECUTED_DATE": "date the waybill was executed", "INSURED": "insured party", "AWB_DATE": "air waybill date",
}


def field_phrase(name: str) -> str:
    """A field name in plain words: TRANSPORT_DOC_NO -> 'bill of lading or air waybill number'."""
    return FIELD_PHRASES.get(name, name.lower().replace("_", " "))


@dataclass
class Observation:
    filename: str
    doc_type: str
    page: int
    field: str
    value: str
    snippet: str = ""
    version_no: int = 1


@dataclass
class Finding:
    key: str                          # stable across versions of the documents (used to say fixed / still open / new)
    check: str                        # PAIR ARITHMETIC SEQUENCE PAYMENT DUPLICATE IDENTIFIER MISSING SWAPPED ...
    group: str                        # parties identifiers goods money dates routing
    title: str                        # one plain sentence: what is wrong
    rating: Rating
    severity: Severity
    observations: list[Observation] = field(default_factory=list)
    why: str = ""                     # why it matters, one line
    action: str = ""                  # what to do, and who
    working: list[str] = field(default_factory=list)       # arithmetic shown step by step
    differences: list[str] = field(default_factory=list)   # exact differing characters
    normal_reason: str = ""           # the usual reason, for "Usually normal - please confirm"
    fix_to: Optional[str] = None      # what the value should say, when another document shows it
    fix_source: Optional[str] = None  # the document that shows fix_to (the reference), in plain words
    corrects: Optional[str] = None    # who corrects it (the issuer of the document)
    insights: list[str] = field(default_factory=list)      # "what this tells us": short plain facts worked out by Python

    @property
    def is_normal(self) -> bool:
        return self.rating is Rating.USUALLY_NORMAL_PLEASE_CONFIRM

    @property
    def is_error(self) -> bool:
        return self.rating in (Rating.MISMATCH, Rating.MISSING, Rating.DUPLICATE_SUSPECTED)

    @property
    def is_open_question(self) -> bool:
        return self.rating is Rating.UNABLE_TO_DETERMINE


def sort_key(f: Finding):
    return (SEVERITY_ORDER[f.severity], f.group, f.title)


# ---------------- saving findings and comparing two rounds ----------------
def finding_to_dict(f: Finding) -> dict:
    from dataclasses import asdict
    d = asdict(f)
    d["rating"], d["severity"] = f.rating.value, f.severity.value
    return d


def finding_from_dict(d: dict) -> Finding:
    d = dict(d)
    d["rating"], d["severity"] = Rating(d["rating"]), Severity(d["severity"])
    d["observations"] = [Observation(**o) for o in d.get("observations", [])]
    return Finding(**d)


@dataclass
class Diff:
    """What changed between two rounds of checking, for errors only (the things someone must fix)."""
    fixed: list[Finding] = field(default_factory=list)        # from the earlier round, gone now
    still_open: list[Finding] = field(default_factory=list)   # current findings that were there before too
    new: list[Finding] = field(default_factory=list)          # current findings that were not there before
    earlier: dict[str, Finding] = field(default_factory=dict)  # the earlier version of each still-open finding

    @property
    def earlier_count(self) -> int:
        return len(self.fixed) + len(self.still_open)


def diff_findings(previous: list[Finding], current: list[Finding]) -> Diff:
    prev = {f.key: f for f in previous if f.is_error}
    now = {f.key: f for f in current if f.is_error}
    diff = Diff()
    diff.fixed = [f for k, f in prev.items() if k not in now]
    diff.still_open = [f for k, f in now.items() if k in prev]
    diff.new = [f for k, f in now.items() if k not in prev]
    diff.earlier = {k: prev[k] for k in now if k in prev}
    return diff
