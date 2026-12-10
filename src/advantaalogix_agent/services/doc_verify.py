"""Use case 2, end to end: read and extract each document, group them into a case, keep versions, run the checks,
save the findings, and build the reply for the sender.

Claude only reads and copies (agents/extractor.py). Everything else here is Python: grouping, versions, checks,
exact arithmetic, the diff between rounds, the report and the status changes.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..agents.extractor import EXTRACT_PROMPT_VERSION, extract_document
from ..core.llm import LLMClient
from ..core.settings import Settings
from ..documents.reader import read_document
from ..documents.types import DocumentText
from ..models.enums import CaseStatus
from ..models.status import allowed_next, transition
from ..models.tables import (Attachment, ComparisonResult, Document, ExtractedField, ExtractionCache,
                             ShipmentCase)
from .audit import write_audit
from .cases import RefInput, link_references, new_case, norm_ref, register_document, version_history
from .docdata import DocData
from .findings import Diff, Finding, diff_findings, finding_from_dict, finding_to_dict
from .report import Report, build_report, render_html, render_text
from .rules import load_rules
from .verification import Verification, run_checks

_REF_FIELDS = {"HAWB_NO": "HAWB", "MAWB_NO": "MAWB", "BL_NO": "BL", "BOOKING_NO": "BOOKING", "PO_NO": "PO",
               "INVOICE_NO": "INVOICE"}


def extract_all(session: Session, llm: LLMClient, settings: Settings, docs: list[DocumentText],
                hints: Optional[dict[int, str]] = None) -> list[DocData]:
    return [extract_document(llm, session, settings, d, (hints or {}).get(i)) for i, d in enumerate(docs, start=1)]


def references_from(data: list[DocData], classified: list[str]) -> list[RefInput]:
    refs: list[RefInput] = [("REF", r) for r in classified]
    for d in data:
        for f in d.fields:
            if f.name in _REF_FIELDS and not f.uncertain:
                refs.append((_REF_FIELDS[f.name], f.value))
        refs += [("CONTAINER", c["number"]) for c in d.containers if c.get("number")]
    return refs


def _cached(session: Session, sha256: str) -> Optional[DocData]:
    row = session.scalars(select(ExtractionCache).where(
        ExtractionCache.sha256 == sha256, ExtractionCache.prompt_version == EXTRACT_PROMPT_VERSION)).first()
    return DocData.from_json(row.payload) if row else None


def save_fields(session: Session, document: Document, data: DocData) -> None:
    """Every extracted value is stored with document, page, field name, the line copied from the document."""
    for old in session.scalars(select(ExtractedField).where(ExtractedField.document_id == document.id)):
        session.delete(old)
    for f in data.fields:
        session.add(ExtractedField(document_id=document.id, page=f.page, field_name=f.name, value=f.value,
                                   snippet=f.snippet, confidence=_dec(f.confidence), guard_passed=not f.uncertain))
    session.flush()


def _dec(x):
    from decimal import Decimal
    return Decimal(str(x))


def current_documents(session: Session, case: ShipmentCase) -> list[tuple[Document, Attachment]]:
    """The latest version of each document in the case. Documents with no number of their own are all kept."""
    rows = session.execute(select(Document, Attachment).join(Attachment, Attachment.id == Document.attachment_id)
                           .where(Document.case_id == case.id).order_by(Document.id)).all()
    latest: dict[tuple, tuple[Document, Attachment]] = {}
    keyless: list[tuple[Document, Attachment]] = []
    for doc, att in rows:
        if doc.doc_key:
            k = (doc.doc_type, doc.doc_key)
            if k not in latest or doc.version_no >= latest[k][0].version_no:
                latest[k] = (doc, att)
        else:
            keyless.append((doc, att))
    return sorted(list(latest.values()) + keyless, key=lambda x: x[0].id)


def _data_for(session: Session, llm: LLMClient, settings: Settings, doc: Document, att: Attachment) -> DocData:
    data = _cached(session, doc.sha256)
    if data is None:                                    # not seen before (or not cached because it was unreadable)
        text = read_document(Path(att.path), settings, att.filename) if att.path else DocumentText(att.filename)
        data = extract_document(llm, session, settings, text, doc.doc_type)
    data.filename, data.version_no, data.sha256 = att.filename, doc.version_no, doc.sha256
    return data


def _previous_findings(session: Session, case: ShipmentCase) -> tuple[int, list[Finding]]:
    last = session.scalar(select(func.max(ComparisonResult.version_no)).where(ComparisonResult.case_id == case.id))
    if not last:
        return 0, []
    rows = session.scalars(select(ComparisonResult).where(ComparisonResult.case_id == case.id,
                                                          ComparisonResult.version_no == last)).all()
    return last, [finding_from_dict(json.loads(r.payload)) for r in rows if r.payload]


def _save_findings(session: Session, case: ShipmentCase, round_no: int, findings: list[Finding]) -> None:
    for f in findings:
        o = f.observations
        session.add(ComparisonResult(
            case_id=case.id, version_no=round_no, field_group=f.group[:32], field_name=f.check[:128],
            doc_a=o[0].filename if o else None, doc_b=o[1].filename if len(o) > 1 else None,
            value_a=o[0].value if o else None, value_b=o[1].value if len(o) > 1 else None,
            rating=f.rating, severity=f.severity, reason=f.why or f.normal_reason or None,
            working="\n".join(f.working) or None, finding_key=f.key[:300], title=f.title[:500],
            payload=json.dumps(finding_to_dict(f), ensure_ascii=False)))
    session.flush()


def _begin_round(session: Session, case: ShipmentCase) -> None:
    status = case.status
    if status in (CaseStatus.CORRECTION_REQUESTED, CaseStatus.DISCREPANCIES_FOUND, CaseStatus.VERIFIED):
        transition(session, case, CaseStatus.RESUBMITTED, actor="agent", reason="documents received again")
        status = CaseStatus.RESUBMITTED
    if CaseStatus.VERIFICATION_RUNNING in allowed_next(case):
        transition(session, case, CaseStatus.VERIFICATION_RUNNING, actor="agent", reason="checking started")


def _end_round(session: Session, case: ShipmentCase, v: Verification, round_no: int) -> None:
    if case.status is not CaseStatus.VERIFICATION_RUNNING:
        return
    if v.errors:
        transition(session, case, CaseStatus.DISCREPANCIES_FOUND, actor="agent",
                   reason=f"round {round_no}: {len(v.errors)} error(s)")
        transition(session, case, CaseStatus.CORRECTION_REQUESTED, actor="agent", reason="report sent to the sender")
    else:
        transition(session, case, CaseStatus.VERIFIED, actor="agent", reason=f"round {round_no}: no errors")


@dataclass
class VerificationOutcome:
    report: Report
    text: str
    html: str
    verification: Verification
    diff: Optional[Diff]
    round_no: int


def verify_case(session: Session, llm: LLMClient, settings: Settings, case: ShipmentCase,
                extra_unreadable: Optional[list[tuple[str, str]]] = None,
                only_sha256: Optional[set[str]] = None) -> VerificationOutcome:
    """only_sha256: check (and show) only documents with this content, that is the ones in the current email; earlier
    documents of the case are left out unless the same file with the same content is in the email again."""
    rows = current_documents(session, case)
    all_rows = rows
    if only_sha256 is not None:
        rows = [(doc, att) for doc, att in rows if doc.sha256 in only_sha256]
    data = [_data_for(session, llm, settings, doc, att) for doc, att in rows]
    shipment_data = None
    if only_sha256 is not None and len(all_rows) > len(rows):          # readings of earlier files come from the cache
        shipment_data = [_data_for(session, llm, settings, doc, att) for doc, att in all_rows]
    for (doc, _), d in zip(rows, data):                   # the document's own type and number come from its content
        doc.doc_type = d.doc_type
        save_fields(session, doc, d)
    previous_round, previous = _previous_findings(session, case)
    round_no = previous_round + 1
    _begin_round(session, case)
    result = run_checks(data, settings, shipment_docs=shipment_data)
    result.unreadable += list(extra_unreadable or [])
    diff = diff_findings(previous, result.findings) if previous_round and only_sha256 is None else None   # a smaller set of documents would look like "fixed"
    _save_findings(session, case, round_no, result.findings)
    case.version_no = round_no
    history = [h for h in version_history(session, case) if only_sha256 is None or h.sha256 in only_sha256]
    report = build_report(result, load_rules(), case.reference_code, round_no, history, diff, scoped=only_sha256 is not None)
    _end_round(session, case, result, round_no)
    write_audit(session, actor="agent", object_type="ShipmentCase", object_id=case.id, action="verified",
                detail=f"round {round_no}: {len(result.errors)} error(s), {len(result.confirmations)} to confirm, "
                       f"{len(result.needed)} document(s) needed")
    return VerificationOutcome(report, render_text(report), render_html(report), result, diff, round_no)
