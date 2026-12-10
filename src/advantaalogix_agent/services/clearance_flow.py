"""Use case: import clearance. The sender sends the product documents (commercial invoice, technical write-up,
product catalogue) so the team can get the import clearance documents (the "CCR"). The agent gathers them across the
thread, says plainly what is received and what is missing (asking for a detailed technical write-up when there is no
catalogue), and answers with the documents normally required for the goods. Reply to the sender only.
Nothing is checked against official sites here and nothing is invented: see agents/info_answer.py."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..agents.info_answer import answer_information
from ..agents.service_extractor import ServiceInfo
from ..core.exceptions import ClaudeOutputInvalid, ClaudeRefused, LLMError, TransientError
from ..core.llm import LLMClient
from ..core.settings import Settings
from ..documents.reader import read_document
from ..documents.types import DocumentText
from ..models.enums import EmailStatus, UseCase
from ..models.status import transition
from ..models.tables import Attachment, Document, EmailRecord
from ..schemas.classification import DocType
from .audit import write_audit
from .doc_verify import extract_all
from .replies import SIGNATURE
from .service_flow import answer_block
from .web_research import findings_text, research_required_documents, save_research

NAMES = {"COMMERCIAL_INVOICE": "commercial invoice", "TECHNICAL_WRITEUP": "detailed technical write-up",
         "CATALOGUE": "product catalogue"}
MAX_GOODS = 5


@dataclass
class ClearanceOutcome:
    reply_outcome: Optional[str]
    summary: str


def received_documents(session: Session, rec: EmailRecord, decision, docs: list[DocumentText]) -> dict[str, list[str]]:
    """Document type -> file names, from this email and earlier emails of the same thread."""
    got: dict[str, list[str]] = {}
    for index, doc in enumerate(docs, start=1):
        t = decision.doc_types.get(index)
        if t is not None and t.value in NAMES:
            got.setdefault(t.value, []).append(doc.filename)
    if rec.thread_id:
        rows = session.execute(
            select(Document.doc_type, Attachment.filename)
            .join(Attachment, Attachment.id == Document.attachment_id)
            .join(EmailRecord, EmailRecord.id == Attachment.email_id)
            .where(EmailRecord.thread_id == rec.thread_id, EmailRecord.id != rec.id, Document.doc_type.in_(list(NAMES)))
        ).all()
        for doc_type, filename in rows:
            if filename not in got.setdefault(doc_type, []):
                got[doc_type].append(filename)
    return {k: v for k, v in got.items() if v}


def missing_documents(got: dict[str, list[str]]) -> list[tuple[str, str]]:
    """(what is missing, the plain request). A detailed technical write-up stands in for a missing catalogue."""
    out = []
    if "COMMERCIAL_INVOICE" not in got:
        out.append(("commercial invoice", "Please send the commercial invoice."))
    if "TECHNICAL_WRITEUP" not in got and "CATALOGUE" not in got:
        out.append(("product catalogue or detailed technical write-up",
                    "Please send the product catalogue. If there is no catalogue, please send detailed technical write-ups "
                    "of the product instead."))
    return out


def _goods(session: Session, settings: Settings, llm: LLMClient, rec: EmailRecord, decision, docs: list[DocumentText]) -> list[str]:
    """Item descriptions copied from the commercial invoice(s) (this email and the thread)."""
    invoices = [d for i, d in enumerate(docs, start=1) if decision.doc_types.get(i) is DocType.COMMERCIAL_INVOICE]
    if not invoices and rec.thread_id:
        paths = session.execute(
            select(Attachment.path, Attachment.filename).join(Document, Document.attachment_id == Attachment.id)
            .join(EmailRecord, EmailRecord.id == Attachment.email_id)
            .where(EmailRecord.thread_id == rec.thread_id, Document.doc_type == DocType.COMMERCIAL_INVOICE.value)).all()
        invoices = [read_document(Path(p), settings, f) for p, f in paths if p]
    goods: list[str] = []
    for data in extract_all(session, llm, settings, invoices):
        for row in data.line_items:
            text = " ".join(str(row.get("description") or "").split())[:120]
            if text and text not in goods:
                goods.append(text)
    return goods[:MAX_GOODS]


def clearance_text(got, missing, goods, answer, question, research=None, research_on=False) -> str:
    out = []
    if missing:
        out.append("NOT READY YET: I still need " + " and ".join(m for m, _ in missing) + ".")
    else:
        out.append("READY: the documents needed to ask for the import clearance requirements have been received.")
    out += ["", "DOCUMENTS RECEIVED"]
    for key, label in NAMES.items():
        out.append(f"- {label[0].upper() + label[1:]}: " + ("; ".join(got[key]) if key in got else "not received"))
    if missing:
        out += ["", "WHAT TO SEND"] + [f"- {ask}" for _, ask in missing]
    if goods:
        out += ["", "GOODS (copied from the commercial invoice)"] + [f"- {g}" for g in goods]
    out.append("")
    out += answer_block(ServiceInfo(category="Import", information_request=question), answer, research, research_on)
    out += ["I have not decided any classification, duty or approval. Nothing was sent to the customer or to anyone else.", "", SIGNATURE]
    return "\n".join(out) + "\n"


def run_clearance(session: Session, settings: Settings, llm: LLMClient, result, decision, docs: list[DocumentText],
                  reply_fn, defer: bool = False) -> ClearanceOutcome:
    rec: EmailRecord = result.record
    if not defer:
        rec.use_case = UseCase.CLEARANCE
        transition(session, rec, EmailStatus.CLASSIFIED, actor="agent", reason=f"CLEARANCE {decision.confidence:.2f} route=MODULE")
    got = received_documents(session, rec, decision, docs)
    missing = missing_documents(got)
    goods: list[str] = []
    try:
        goods = _goods(session, settings, llm, rec, decision, docs)
    except (ClaudeRefused, ClaudeOutputInvalid, TransientError, LLMError):
        goods = []
    question = ("Which documents are required for import clearance of " + "; ".join(goods) + "?") if goods else \
               "Which documents are required for import clearance of the goods in this email?"
    answer = None
    research = research_required_documents(session, settings, llm, "; ".join(goods)) if goods else None
    save_research(session, rec.thread_id or rec.reference or "", research)
    if goods:
        try:
            answer = answer_information(llm, session, settings, result.parsed.subject, question, findings_text(research))
        except (ClaudeRefused, ClaudeOutputInvalid, TransientError, LLMError):
            answer = None
    write_audit(session, actor="agent", object_type="EmailRecord", object_id=rec.id, action="clearance_request",
                detail=f"received={sorted(got)}; missing={[m for m, _ in missing]}; goods={len(goods)}; answered={answer is not None}")
    sent = reply_fn(clearance_text(got, missing, goods, answer, question, research, settings.web_research_enabled), "clearance_report")
    state = "NOT_READY" if missing else "READY"
    if not defer:
        transition(session, rec, EmailStatus.PROCESSED, actor="agent", reason=f"clearance {state}; reply {sent.outcome}")
    return ClearanceOutcome(sent.outcome, f"import clearance: {state}")
