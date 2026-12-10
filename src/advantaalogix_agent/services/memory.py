"""Memory for one shipment, and "ask once" for one thread (owner request 2026-12-08).

- Terms (EXW/FOB), transport (air/sea) and load type (FCL/LCL) that the sender wrote, or that the shipment's documents
  show, are kept against the shipment's reference numbers (BL, air waybill, invoice number ...). A later email carrying
  the same number starts with them, and the reply says where they came from. Another shipment never sees them.
- A question put to the sender is recorded for the thread; later replies in that thread do not repeat it."""
from __future__ import annotations

from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models.base import utc_now
from ..models.tables import AskedQuestion, ShipmentMemory
from .cases import MIN_LINK_CHARS, norm_ref

NAMES = ("TERMS", "TRANSPORT", "LOAD_TYPE")
# the fact name used by the cost engine for each remembered name
ENGINE_FACT = {"TERMS": "INCOTERM", "TRANSPORT": "TRANSPORT", "LOAD_TYPE": "LOAD_TYPE"}


def _norms(refs: list[str]) -> list[str]:
    out = []
    for r in refs:
        n = norm_ref(r)
        if len(n) >= MIN_LINK_CHARS and n not in out:
            out.append(n)
    return out


def remember(session: Session, refs: list[str], name: str, value: str, source: str, thread_id: Optional[str]) -> None:
    for n in _norms(refs):
        row = session.scalars(select(ShipmentMemory).where(ShipmentMemory.ref_norm == n, ShipmentMemory.name == name)).first()
        if row is None:
            session.add(ShipmentMemory(ref_norm=n, name=name, value=value, source=source[:300], thread_id=thread_id))
        elif row.value != value:
            row.value, row.source, row.thread_id, row.updated_at = value, source[:300], thread_id, utc_now()
    session.flush()


def recall(session: Session, refs: list[str]) -> dict[str, tuple[str, str]]:
    """{name: (value, where it came from)} for the shipment these references belong to. The newest note wins."""
    out: dict[str, tuple[str, str, object]] = {}
    for n in _norms(refs):
        for row in session.scalars(select(ShipmentMemory).where(ShipmentMemory.ref_norm == n)):
            if row.name not in out or row.updated_at > out[row.name][2]:
                out[row.name] = (row.value, row.source or "an earlier email", row.updated_at)
    return {k: (v[0], v[1]) for k, v in out.items()}


def asked_before(session: Session, thread_id: Optional[str], key: str) -> bool:
    if not thread_id:
        return False
    return session.scalars(select(AskedQuestion.id).where(AskedQuestion.thread_id == thread_id, AskedQuestion.key == key)).first() is not None


def mark_asked(session: Session, thread_id: Optional[str], key: str) -> None:
    if thread_id and not asked_before(session, thread_id, key):
        session.add(AskedQuestion(thread_id=thread_id, key=key))
        session.flush()
