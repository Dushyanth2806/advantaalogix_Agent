"""Deterministic routing: Claude suggests, Python decides.

Rules (thresholds are settings):
- confidence below the minimum, UNCLEAR, no intent, or Claude says it needs a person -> HUMAN
- a second, different intent at or above the second-intent threshold ("several requests") -> HUMAN
- FUNDS -> HOLD (use case 5 is switched off)
- otherwise MODULE for the intent
Identifiers and the customer name are kept only if they literally appear in the source text.
Document types are kept per attachment; a low-confidence type becomes OTHER.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from ..core.settings import Settings
from ..documents.types import Page
from ..models.enums import UseCase
from ..schemas.classification import DocType, EmailClassification, Intent
from .guard import check_value

_INTENT_TO_USE_CASE = {
    Intent.COST: UseCase.COST, Intent.DOCUMENTS: UseCase.DOCUMENTS, Intent.SALES: UseCase.SALES,
    Intent.SERVICE: UseCase.SERVICE, Intent.TRACKING: UseCase.TRACKING, Intent.CLEARANCE: UseCase.CLEARANCE, Intent.FUNDS: UseCase.FUNDS, Intent.UNCLEAR: UseCase.UNKNOWN,
}
DOC_TYPE_MIN_CONFIDENCE = 0.6
# Owner rule (2026-12-07): an email that asks for "required documents" is a customer service request.
_REQUIRED_DOCS = re.compile(r"\brequired\s+documents?\b|\bdocuments?\s+(?:required|needed)\b|\bdocuments?\s+for\s+(?:import|export)\b", re.I)

_CLEARANCE_WORDS = re.compile(r"\bCCR\b|\b(?:import|customs)\s+clearance\b", re.I)


@dataclass
class Decision:
    route: str                                   # MODULE | HUMAN | HOLD
    use_case: UseCase
    confidence: float
    reasons: list[str] = field(default_factory=list)       # plain English
    references: list[str] = field(default_factory=list)    # kept after the guard
    dropped_references: list[str] = field(default_factory=list)
    customer_name: Optional[str] = None
    doc_types: dict[int, DocType] = field(default_factory=dict)   # attachment index (1-based) -> type
    summary: str = ""
    claude_reason: str = ""                      # Claude's own words: audit log only, never put in a reply
    asked: list[Intent] = field(default_factory=list)   # every request the email seems to make (the main one first)
    scores: dict = field(default_factory=dict)          # every request the email hints at -> confidence (priority order for run-all)


def _clamp(x: float) -> float:
    try:
        return max(0.0, min(1.0, float(x)))
    except (TypeError, ValueError):
        return 0.0


def _intent_label(intent: Intent) -> str:
    return {Intent.COST: "a cost calculation", Intent.DOCUMENTS: "document verification",
            Intent.SALES: "a sales enquiry", Intent.SERVICE: "a customer service request", Intent.TRACKING: "a shipment tracking request", Intent.CLEARANCE: "an import clearance request",
            Intent.FUNDS: "a funds request", Intent.UNCLEAR: "something unclear"}[intent]


def human_decision(reason: str) -> Decision:
    return Decision("HUMAN", UseCase.UNKNOWN, 0.0, [reason])


def decide(result: EmailClassification, settings: Settings, source_pages: list[Page],
           attachment_count: int) -> Decision:
    scores: dict[Intent, float] = {}
    for item in result.intents:
        scores[item.intent] = max(scores.get(item.intent, 0.0), _clamp(item.confidence))

    email_text = " ".join(p.text for p in source_pages if p.document == "email")
    if _REQUIRED_DOCS.search(email_text):
        scores[Intent.SERVICE] = max(scores.get(Intent.SERVICE, 0.0), 0.95)
        scores.pop(Intent.UNCLEAR, None)
        if attachment_count == 0:
            scores.pop(Intent.DOCUMENTS, None)

    # identifiers and customer name must literally appear in the source
    kept, dropped = [], []
    refs = list(dict.fromkeys(r.strip() for r in result.shipment_references if r and r.strip()))
    for doc in result.documents:
        refs += [r.strip() for r in doc.references if r and r.strip()]
    for ref in dict.fromkeys(refs):
        (kept if check_value(ref, source_pages).ok else dropped).append(ref)
    customer = result.customer_name.strip() if result.customer_name and result.customer_name.strip() else None
    if customer and not check_value(customer, source_pages).ok:
        customer = None

    doc_types: dict[int, DocType] = {}
    for doc in result.documents:
        if 1 <= doc.attachment_index <= attachment_count and doc.attachment_index not in doc_types:
            confident = _clamp(doc.confidence) >= DOC_TYPE_MIN_CONFIDENCE
            doc_types[doc.attachment_index] = doc.doc_type if confident else DocType.OTHER

    if (_CLEARANCE_WORDS.search(email_text) and
            any(t in (DocType.COMMERCIAL_INVOICE, DocType.TECHNICAL_WRITEUP, DocType.CATALOGUE) for t in doc_types.values())):
        scores[Intent.CLEARANCE] = max(scores.get(Intent.CLEARANCE, 0.0), 0.95)
        for other in (Intent.UNCLEAR, Intent.SERVICE, Intent.DOCUMENTS):
            scores.pop(other, None)

    # A question about required documents can look like both a customer service request and an import clearance
    # request. That is ONE request: with invoice / write-up / catalogue attached it is clearance, otherwise service.
    if Intent.CLEARANCE in scores:
        has_clearance_docs = any(t in (DocType.COMMERCIAL_INVOICE, DocType.TECHNICAL_WRITEUP, DocType.CATALOGUE)
                                 for t in doc_types.values())
        merged = max(scores.get(Intent.CLEARANCE, 0.0), scores.get(Intent.SERVICE, 0.0))
        scores.pop(Intent.CLEARANCE, None)
        scores.pop(Intent.SERVICE, None)
        scores[Intent.CLEARANCE if has_clearance_docs else Intent.SERVICE] = merged

    common = dict(scores={i: c for i, c in scores.items() if i is not Intent.UNCLEAR},
                  references=kept, dropped_references=dropped, customer_name=customer,
                  doc_types=doc_types, summary=result.summary.strip(),
                  claude_reason=" ".join((result.human_reason or "").split())[:300])
    if not scores:
        return Decision("HUMAN", UseCase.UNKNOWN, 0.0, ["I could not work out what the email asks for"], **common)

    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    primary, confidence = ranked[0]
    reasons: list[str] = []
    if primary is Intent.UNCLEAR:
        reasons.append("I could not work out what the email asks for")
    elif confidence < (settings.classification_info_min_confidence if primary in (Intent.SERVICE, Intent.CLEARANCE)
                       else settings.classification_min_confidence):
        reasons.append(f"I am not sure enough what the email asks for (it may be {_intent_label(primary)})")
    others = [i for i, c in ranked[1:] if i not in (Intent.UNCLEAR, primary)
              and c >= settings.classification_second_intent_confidence]
    if others:
        names = " and ".join(_intent_label(i) for i in [primary, *others])
        reasons.append(f"the email seems to ask for more than one thing ({names})")
    if result.needs_human and not reasons and primary not in (Intent.SERVICE, Intent.CLEARANCE):
        reasons.append("the request needs a person to look at it")   # fixed wording; Claude's reason is audit-only

    asked = [i for i in [primary, *others] if i is not Intent.UNCLEAR]
    if reasons:
        return Decision("HUMAN", _INTENT_TO_USE_CASE.get(primary, UseCase.UNKNOWN), confidence, reasons, asked=asked, **common)
    if primary is Intent.FUNDS:
        return Decision("HOLD", UseCase.FUNDS, confidence,
                        ["funds requests are not switched on yet"], **common)
    return Decision("MODULE", _INTENT_TO_USE_CASE[primary], confidence, [], **common)
