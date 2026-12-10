"""Ingest one message: sender checks, duplicate checks, save raw message and attachments.

Order matters (docs/AGENT_WORKFLOW.md section 1, step 2):
1. Already seen (same Gmail id)         -> skip silently.
2. Not allowed / failed SPF-DKIM-DMARC  -> IGNORED. Only the Gmail id, thread id and the pass/fail
   results are stored. No sender, subject, body or attachment is stored.
3. Duplicate (Message-ID or content fingerprint) -> DUPLICATE; the sender is told (by the workflow).
4. Otherwise: raw message and attachments saved under data/incoming/, status PARSED.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.security import check_sender, scan_untrusted
from ..core.settings import Settings
from ..gmail.attachments import SavedAttachment, safe_dir_name, save_attachments
from ..gmail.parser import parse_email
from ..gmail.types import ParsedEmail, RawMessage
from ..models.enums import EmailStatus
from ..models.status import transition
from ..models.tables import Attachment, EmailRecord
from .audit import write_audit

_SUBJECT_PREFIX = re.compile(r"^\s*((re|fwd?)\s*:\s*)+", re.IGNORECASE)


@dataclass
class IngestResult:
    outcome: str                      # new | already_seen | ignored | duplicate
    record: Optional[EmailRecord] = None
    parsed: Optional[ParsedEmail] = None
    reason: str = ""
    duplicate_of: Optional[EmailRecord] = None
    attachments: list[SavedAttachment] = field(default_factory=list)


def fingerprint(parsed: ParsedEmail, attachment_hashes: list[str]) -> str:
    """Same sender + subject + body + attachments = same request. Changing the quantity, adding a note
    or attaching a different file gives a different fingerprint, so a changed re-send is not a duplicate."""
    subject = _SUBJECT_PREFIX.sub("", parsed.subject).strip().lower()
    body = re.sub(r"\s+", " ", parsed.body_text).strip().lower()
    material = "\x1f".join([parsed.sender, subject, body, *sorted(attachment_hashes)])
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _hash_attachments(parsed: ParsedEmail) -> list[str]:
    return [hashlib.sha256(a.data).hexdigest() for a in parsed.attachments]


def ingest_message(session: Session, settings: Settings, raw: RawMessage) -> IngestResult:
    if session.scalars(select(EmailRecord.id).where(EmailRecord.gmail_id == raw.gmail_id)).first():
        return IngestResult("already_seen")

    parsed = parse_email(raw, settings.trusted_auth_server)

    allowed, reason = check_sender(settings, parsed.sender, parsed.auth)
    if not allowed:
        record = EmailRecord(gmail_id=raw.gmail_id, thread_id=raw.thread_id, received_at=parsed.date,
                             auth_result={k: parsed.auth.get(k, "none") for k in ("spf", "dkim", "dmarc")},
                             failure_reason=reason)
        session.add(record)
        transition(session, record, EmailStatus.IGNORED, actor="agent", reason=reason)
        return IngestResult("ignored", record, None, reason)  # parsed content is NOT returned

    hashes = _hash_attachments(parsed)
    print_ = fingerprint(parsed, hashes)
    original: Optional[EmailRecord] = None
    why = ""
    if parsed.message_id:
        original = session.scalars(select(EmailRecord).where(
            EmailRecord.message_id == parsed.message_id)).first()
        why = "same Message-ID"
    if original is None:
        original = session.scalars(select(EmailRecord).where(
            EmailRecord.fingerprint == print_,
            EmailRecord.status.notin_((EmailStatus.IGNORED, EmailStatus.DUPLICATE)))).first()
        why = "same content fingerprint"
    if original is not None:
        record = EmailRecord(gmail_id=raw.gmail_id, message_id=None, thread_id=raw.thread_id,
                             sender=parsed.sender, subject=parsed.subject, received_at=parsed.date,
                             fingerprint=print_, duplicate_of_id=original.id, failure_reason=why,
                             auth_result=dict(parsed.auth))
        session.add(record)
        transition(session, record, EmailStatus.DUPLICATE, actor="agent",
                   reason=f"{why}; original {original.reference}")
        return IngestResult("duplicate", record, parsed, why, duplicate_of=original)

    folder = settings.data_dir / "incoming" / safe_dir_name(raw.gmail_id)
    folder.mkdir(parents=True, exist_ok=True)
    raw_path = folder / "message.eml"
    raw_path.write_bytes(raw.raw)
    saved = save_attachments(settings, raw.gmail_id, parsed.attachments)

    flags = scan_untrusted(parsed.subject + "\n" + parsed.body_text)
    record = EmailRecord(gmail_id=raw.gmail_id, message_id=parsed.message_id, thread_id=raw.thread_id,
                         sender=parsed.sender, subject=parsed.subject, received_at=parsed.date,
                         fingerprint=print_, raw_path=str(raw_path),
                         auth_result={**parsed.auth, "injection_flags": flags})
    session.add(record)
    session.flush()
    for item in saved:
        if item.path is not None:
            session.add(Attachment(email_id=record.id, filename=item.filename, mime=item.mime,
                                   sha256=item.sha256, path=str(item.path)))
    skipped = [s.skipped_reason for s in saved if s.skipped_reason]
    if skipped or flags:
        write_audit(session, actor="agent", object_type="EmailRecord", object_id=record.id,
                    action="ingest_notes",
                    detail=f"skipped attachments: {skipped}; injection flags: {flags}")
    transition(session, record, EmailStatus.PARSED, actor="agent",
               reason=f"{len([s for s in saved if s.path])} attachment(s) saved")
    return IngestResult("new", record, parsed, "ok", attachments=saved)
