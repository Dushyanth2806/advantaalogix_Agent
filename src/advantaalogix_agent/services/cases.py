"""Shipment cases: group documents by shared references, and keep document versions.

Grouping: a document belongs to the case that already holds any one of its identifiers (HAWB, MAWB, BL,
booking, PO, invoice number, container numbers). No matching case: a new case. Identifiers that point at
TWO different cases are a conflict: nothing is merged and a person must decide.

Versions: the same file again is not a new version. A re-sent document with the same type and the same own
number (for example invoice number) is the next version; the earlier one is kept (version history).
"""
from __future__ import annotations

import re
import unicodedata
import uuid
from dataclasses import dataclass, field
from typing import Iterable, Optional, Union

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models.base import utc_now
from ..models.tables import Attachment, CaseReference, Document, ShipmentCase
from .audit import write_audit

MIN_LINK_CHARS = 5          # shorter values (like "16") are too weak to link two documents
_KIND_COLUMNS = {"HAWB": "hawb", "MAWB": "mawb", "BL": "bl", "BOOKING": "booking", "PO": "po",
                 "INVOICE": "invoice_no"}


def norm_ref(value: str) -> str:
    """Capitals, letters and digits only: '074-0572 0783' and '07405720783' are the same reference."""
    return re.sub(r"[^0-9A-Z]", "", unicodedata.normalize("NFKC", value or "").upper())


RefInput = Union[str, tuple[str, str]]


@dataclass
class CaseMatch:
    case: Optional[ShipmentCase]
    created: bool = False
    conflict_case_ids: list[int] = field(default_factory=list)   # more than one case holds these references
    added: list[str] = field(default_factory=list)               # references newly attached
    ignored: list[str] = field(default_factory=list)             # too short to link

    @property
    def conflict(self) -> bool:
        return bool(self.conflict_case_ids)


def _clean(refs: Iterable[RefInput]) -> tuple[list[tuple[str, str, str]], list[str]]:
    usable, ignored, seen = [], [], set()
    for item in refs:
        kind, value = ("REF", item) if isinstance(item, str) else (item[0].upper(), item[1])
        norm = norm_ref(value)
        if len(norm) < MIN_LINK_CHARS:
            if value and value.strip():
                ignored.append(value.strip())
            continue
        if norm not in seen:
            seen.add(norm)
            usable.append((kind, value.strip(), norm))
    return usable, ignored


def new_case(session: Session, mode: Optional[str] = None, responsible_user: Optional[str] = None,
             actor: str = "agent") -> ShipmentCase:
    case = ShipmentCase(reference_code=f"tmp-{uuid.uuid4().hex}", mode=mode, responsible_user=responsible_user)
    session.add(case)
    session.flush()
    case.reference_code = f"SC-{case.id:06d}"
    write_audit(session, actor=actor, object_type="ShipmentCase", object_id=case.id, action="created")
    return case


def _attach(session: Session, case: ShipmentCase, usable: list[tuple[str, str, str]]) -> list[str]:
    have = set(session.scalars(select(CaseReference.value_norm).where(CaseReference.case_id == case.id)))
    added = []
    for kind, value, norm in usable:
        if norm in have:
            continue
        session.add(CaseReference(case_id=case.id, kind=kind, value=value, value_norm=norm))
        column = _KIND_COLUMNS.get(kind)
        if column and not getattr(case, column):
            setattr(case, column, value)
        added.append(value)
    session.flush()
    return added


def link_references(session: Session, refs: Iterable[RefInput], mode: Optional[str] = None,
                    responsible_user: Optional[str] = None) -> CaseMatch:
    usable, ignored = _clean(refs)
    if not usable:
        return CaseMatch(None, ignored=ignored)
    norms = [n for _, _, n in usable]
    case_ids = sorted(set(session.scalars(select(CaseReference.case_id).where(CaseReference.value_norm.in_(norms)))))
    if len(case_ids) > 1:
        write_audit(session, actor="agent", object_type="ShipmentCase", object_id=None, action="reference_conflict",
                    detail=f"references point at cases {case_ids}; nothing merged")
        return CaseMatch(None, conflict_case_ids=case_ids, ignored=ignored)
    if case_ids:
        case = session.get(ShipmentCase, case_ids[0])
        created = False
    else:
        case = new_case(session, mode, responsible_user)
        created = True
    return CaseMatch(case, created, added=_attach(session, case, usable), ignored=ignored)


def find_case(session: Session, value: str) -> Optional[ShipmentCase]:
    norm = norm_ref(value)
    if len(norm) < MIN_LINK_CHARS:
        return None
    case_id = session.scalars(select(CaseReference.case_id).where(CaseReference.value_norm == norm)).first()
    return session.get(ShipmentCase, case_id) if case_id else None


# ---------------- documents and versions ----------------
@dataclass
class DocRegistration:
    document: Document
    version_no: int
    duplicate_file: bool = False        # the very same file was already in the case
    superseded: Optional[Document] = None


def register_document(session: Session, case: ShipmentCase, *, doc_type: Optional[str], sha256: str,
                      attachment_id: Optional[int] = None, doc_key: Optional[str] = None) -> DocRegistration:
    same_file = session.scalars(select(Document).where(Document.case_id == case.id,
                                                       Document.sha256 == sha256)).first()
    if same_file is not None:
        return DocRegistration(same_file, same_file.version_no, duplicate_file=True)
    key = norm_ref(doc_key) if doc_key else None
    previous = None
    if key and doc_type:
        previous = session.scalars(select(Document).where(
            Document.case_id == case.id, Document.doc_type == doc_type, Document.doc_key == key)
            .order_by(Document.version_no.desc())).first()
    doc = Document(case_id=case.id, attachment_id=attachment_id, doc_type=doc_type, doc_key=key,
                   sha256=sha256, version_no=(previous.version_no + 1) if previous else 1,
                   supersedes_id=previous.id if previous else None)
    session.add(doc)
    session.flush()
    if previous is not None:
        case.version_no = (case.version_no or 1) + 1
        write_audit(session, actor="agent", object_type="ShipmentCase", object_id=case.id,
                    action="document_version", detail=f"{doc_type} {key}: version {doc.version_no} "
                    f"replaces version {previous.version_no}; case round {case.version_no}")
    return DocRegistration(doc, doc.version_no, superseded=previous)


@dataclass
class HistoryItem:
    doc_type: Optional[str]
    doc_key: Optional[str]
    version_no: int
    filename: Optional[str]
    sha256: str
    received_at: object
    current: bool                       # the latest version of its document


def version_history(session: Session, case: ShipmentCase) -> list[HistoryItem]:
    rows = session.execute(
        select(Document, Attachment.filename).outerjoin(Attachment, Attachment.id == Document.attachment_id)
        .where(Document.case_id == case.id).order_by(Document.id)).all()
    latest: dict[tuple, int] = {}
    for doc, _ in rows:
        k = (doc.doc_type, doc.doc_key)
        latest[k] = max(latest.get(k, 0), doc.version_no)
    items = [HistoryItem(d.doc_type, d.doc_key, d.version_no, name, d.sha256, d.received_at,
                         d.version_no == latest[(d.doc_type, d.doc_key)] or d.doc_key is None)
             for d, name in rows]
    return sorted(items, key=lambda i: (str(i.doc_type), str(i.doc_key), i.version_no))
