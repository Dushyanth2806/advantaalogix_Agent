"""The ONE place that writes audit rows (processing_log). Never pass document content in detail."""
from __future__ import annotations

from typing import Optional

from sqlalchemy.orm import Session

from ..core.logger import redact
from ..models.tables import ProcessingLog

MAX_DETAIL = 500


def write_audit(session: Session, *, actor: str, object_type: str, object_id: Optional[int],
                action: str, from_status: Optional[str] = None, to_status: Optional[str] = None,
                detail: Optional[str] = None) -> ProcessingLog:
    row = ProcessingLog(
        actor=actor, object_type=object_type, object_id=object_id, action=action,
        from_status=from_status, to_status=to_status,
        detail=redact(detail)[:MAX_DETAIL] if detail else None,
    )
    session.add(row)
    session.flush()
    return row
