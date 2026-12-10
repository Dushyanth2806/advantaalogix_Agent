"""Run every check on the current documents of a case. Pure: documents in, findings out. No Claude, no database."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from ..core.settings import Settings
from . import checks_other as other
from .checks_arith import run_arithmetic
from .checks_common import Ctx
from .checks_pairs import compare_concepts
from .docdata import DocData
from .findings import Finding, sort_key
from .rules import Rules, load_rules


@dataclass
class Verification:
    docs: list[DocData]
    findings: list[Finding] = field(default_factory=list)
    needed: list[other.Needed] = field(default_factory=list)
    unreadable: list[tuple[str, str]] = field(default_factory=list)      # (file, plain-English problem)
    unable: list[tuple[str, str]] = field(default_factory=list)          # (file, value that could not be verified)
    mode: Optional[str] = None
    set_aside: list[DocData] = field(default_factory=list)   # documents of other use cases (rates, bookings): not compared

    @property
    def errors(self) -> list[Finding]:
        return [f for f in self.findings if f.is_error]

    @property
    def blocking_or_important(self) -> list[Finding]:
        return [f for f in self.errors if f.severity.value in ("BLOCKING", "IMPORTANT")]

    @property
    def confirmations(self) -> list[Finding]:
        return [f for f in self.findings if f.is_normal or f.is_open_question]


def run_checks(docs: list[DocData], settings: Settings, rules: Optional[Rules] = None,
               shipment_docs: Optional[list[DocData]] = None) -> Verification:
    """shipment_docs: every document the shipment already has. It is used only to decide which documents are still
    needed (so a document sent in an earlier email is not asked for again); its data is never shown or compared."""
    rules = rules or load_rules()
    set_aside = [d for d in docs if d.doc_type in rules.not_verified_types]
    docs = [d for d in docs if d.doc_type not in rules.not_verified_types]
    ctx = Ctx(docs, rules, settings)
    found: list[Finding] = []
    for fn in (compare_concepts, run_arithmetic, other.check_sequence, other.check_payment, other.check_duplicates,
               other.check_identifiers, other.check_missing, other.check_swapped_references, other.check_fob, other.check_freight_terms, other.check_spelling):
        found += fn(ctx)
    swapped = {f.key.split("|")[2] for f in found if f.check == "SWAPPED"}              # documents with a mislabelled number
    found = [f for f in found if not (f.key.startswith(("PAIR|hawb_no|", "PAIR|bl_no|")) and
                                      swapped & set(f.key.split("|")[2:]))]
    unique: dict[str, Finding] = {}
    for f in found:
        unique.setdefault(f.key, f)
    result = Verification(docs=docs, findings=sorted(unique.values(), key=sort_key), set_aside=set_aside)
    known = Ctx([d for d in shipment_docs if d.doc_type not in rules.not_verified_types], rules, settings) if shipment_docs is not None else ctx
    result.needed, result.mode = other.needed_documents(known)
    for d in docs:
        result.unreadable += [(d.filename, u) for u in d.unreadable]
        result.unable += [(d.filename, u) for u in d.dropped]
    return result
