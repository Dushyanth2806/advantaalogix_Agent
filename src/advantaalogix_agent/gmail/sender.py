"""THE single place that sends mail.

Every outgoing message passes through send_reply(). It re-checks, in code and at the last moment:
- exactly one recipient, valid, not the agent's own mailbox (no Cc, no Bcc ever);
- employee recipients are on the allowlist; customer recipients only when the customer rule is not
  disabled AND a recorded, APPROVED quotation approval is given;
- the per-thread limit: never twice in the same thread to the same person within
  THREAD_REPLY_LIMIT_HOURS, unless that person wrote again in the thread after our last message.
It reports SENT only when Gmail returned a message id; otherwise DRAFT_PREPARED (or BLOCKED / DRY_RUN).
"""
from __future__ import annotations

import datetime as dt
import re
from enum import Enum
from typing import Optional

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from ..core.logger import get_logger
from ..core.settings import ApprovalKind, CustomerRecipientRule, Settings
from ..models.base import utc_now
from ..models.enums import ApprovalStatus, EmailStatus
from .html_render import strip_markers, text_to_html
from ..models.tables import Approval, EmailRecord, OutgoingMessage
from ..services.audit import write_audit
from .mime_builder import build_reply
from .types import SendResult

log = get_logger("advantaalogix.sender")
_ADDRESS = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+$")


class RecipientKind(str, Enum):
    EMPLOYEE = "EMPLOYEE"
    CUSTOMER = "CUSTOMER"


def _record(session: Session, result: SendResult, *, to: str, subject: str, kind: str,
            thread_id: Optional[str], email_id: Optional[int], approval_id: Optional[int]) -> SendResult:
    session.add(OutgoingMessage(thread_id=thread_id, to_address=to, subject=subject[:998], kind=kind,
                                outcome=result.outcome, gmail_message_id=result.gmail_message_id,
                                reason=result.reason[:500], email_id=email_id, approval_id=approval_id))
    write_audit(session, actor="agent", object_type="OutgoingMessage", object_id=None, action="send",
                to_status=result.outcome, detail=f"{kind} to thread {thread_id}: {result.reason}")
    session.flush()
    return result


def _blocked(session, reason, **kw) -> SendResult:
    log.warning("send blocked: %s", reason)
    return _record(session, SendResult("BLOCKED", None, reason), **kw)


def _thread_limit_reason(session: Session, settings: Settings, thread_id: Optional[str],
                         to: str) -> Optional[str]:
    if not thread_id or settings.thread_reply_limit_hours <= 0:
        return None
    since = utc_now() - dt.timedelta(hours=settings.thread_reply_limit_hours)
    last = session.scalars(
        select(OutgoingMessage)
        .where(OutgoingMessage.thread_id == thread_id, OutgoingMessage.to_address == to,
               OutgoingMessage.outcome.in_(("SENT", "DRY_RUN")), OutgoingMessage.created_at > since)
        .order_by(desc(OutgoingMessage.created_at)).limit(1)).first()
    if last is None:
        return None
    newer = session.scalars(
        select(EmailRecord.id)
        .where(EmailRecord.thread_id == thread_id, EmailRecord.sender == to,
               EmailRecord.status.notin_((EmailStatus.IGNORED, EmailStatus.DUPLICATE)),
               EmailRecord.created_at >= last.created_at).limit(1)).first()
    if newer is not None:
        return None  # the person wrote again after our last message: answering that is allowed
    return (f"already replied in this thread within {settings.thread_reply_limit_hours} hours "
            "and nothing new was received")


def send_reply(session: Session, gateway, settings: Settings, *, to_address: str,
               original_subject: str, body_text: str, thread_id: Optional[str],
               body_html: Optional[str] = None, in_reply_to: Optional[str] = None,
               references: Optional[list[str]] = None, kind: str = "reply",
               email_id: Optional[int] = None,
               recipient_kind: RecipientKind = RecipientKind.EMPLOYEE,
               approval_id: Optional[int] = None, as_reply: bool = True) -> SendResult:
    to = (to_address or "").strip().lower()
    ctx = dict(to=to, subject=original_subject or "", kind=kind, thread_id=thread_id,
               email_id=email_id, approval_id=approval_id)

    if not _ADDRESS.match(to):
        return _blocked(session, "recipient is not a single valid address", **ctx)
    if to == settings.agent_mailbox.strip().lower():
        return _blocked(session, "recipient is the agent's own mailbox", **ctx)

    if recipient_kind is RecipientKind.EMPLOYEE:
        if not settings.is_sender_allowed(to):
            return _blocked(session, "recipient is not on the allowlist", **ctx)
    else:
        if settings.customer_recipient_rule is CustomerRecipientRule.DISABLED:
            return _blocked(session, "sending to customers is disabled in config", **ctx)
        approval = session.get(Approval, approval_id) if approval_id else None
        if (approval is None or approval.status is not ApprovalStatus.APPROVED
                or approval.kind != ApprovalKind.QUOTATION.value):
            return _blocked(session, "no recorded approval for this customer message", **ctx)

    limit = _thread_limit_reason(session, settings, thread_id, to)
    if limit:
        return _blocked(session, limit, **ctx)

    if not body_html:
        body_html = text_to_html(body_text)
    body_text = strip_markers(body_text)                  # the bold marks only mean something in the HTML version
    try:
        mime = build_reply(from_address=settings.agent_mailbox, to_address=to,
                           original_subject=original_subject, body_text=body_text, body_html=body_html,
                           in_reply_to=in_reply_to, references=references, as_reply=as_reply)
    except ValueError as exc:
        return _blocked(session, str(exc), **ctx)

    try:
        message_id = gateway.send(mime, thread_id)
    except Exception as exc:  # network / API failure: never crash the loop
        return _blocked(session, f"send failed: {type(exc).__name__}", **ctx)
    if getattr(gateway, "is_dry_run", False):
        return _record(session, SendResult("DRY_RUN", None, "dry run: nothing was sent"), **ctx)
    if message_id:
        return _record(session, SendResult("SENT", message_id, "Gmail returned a message id"), **ctx)

    try:
        draft_id = gateway.create_draft(mime, thread_id)
    except Exception as exc:
        return _blocked(session, f"send and draft failed: {type(exc).__name__}", **ctx)
    if draft_id:
        return _record(session, SendResult("DRAFT_PREPARED", draft_id,
                                           "sending not permitted; draft prepared"), **ctx)
    return _blocked(session, "neither sent nor drafted", **ctx)
