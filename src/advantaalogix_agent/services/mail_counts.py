"""How many mails each person has sent to the agent and received from it, so nobody has to scroll the mailbox to count.

Two sides for every person (owner request 2026-12-09):
- SENT TO THE AGENT: mails that person wrote to the agent mailbox, split by what happened to them.
- RECEIVED FROM THE AGENT: replies and reminders the agent sent to that person, split by kind.

Only addresses of allowed senders appear. Mails from anyone else are ignored without storing their address, so they
are shown only as one number. Nothing here reads or returns subjects, bodies or attachments: counts, references,
statuses and times only. Python counts; nothing is estimated."""
from __future__ import annotations

import datetime as dt
from dataclasses import asdict, dataclass, field
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models.base import utc_now
from ..models.enums import EmailStatus
from ..models.tables import EmailRecord, OutgoingMessage, ProcessingLog

PERIODS = ("all", "today", "7d", "30d")


def period_start(period: str, now: Optional[dt.datetime] = None) -> Optional[dt.datetime]:
    now = now or utc_now()
    if period == "today":
        return now.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "7d":
        return now - dt.timedelta(days=7)
    if period == "30d":
        return now - dt.timedelta(days=30)
    return None


@dataclass
class SentToAgent:
    total: int = 0
    processed: int = 0
    duplicate: int = 0
    failed: int = 0
    in_progress: int = 0                  # received, parsed or classified but not finished
    last_at: Optional[str] = None


@dataclass
class ReceivedFromAgent:
    total: int = 0                        # every message the agent handled for this person
    sent: int = 0                         # SENT: Gmail returned a message id
    draft_prepared: int = 0
    blocked: int = 0
    dry_run: int = 0
    by_kind: dict[str, int] = field(default_factory=dict)
    last_at: Optional[str] = None


@dataclass
class PersonCount:
    address: str
    sent_to_agent: SentToAgent = field(default_factory=SentToAgent)
    received_from_agent: ReceivedFromAgent = field(default_factory=ReceivedFromAgent)


def _iso(value: Optional[dt.datetime]) -> Optional[str]:
    return value.isoformat() if value else None


def counts_by_person(session: Session, period: str = "all", now: Optional[dt.datetime] = None) -> dict:
    """{period, people: [PersonCount as dict, most active first], totals}."""
    if period not in PERIODS:
        period = "all"
    since = period_start(period, now)
    people: dict[str, PersonCount] = {}

    def person(address: str) -> PersonCount:
        key = address.strip().lower()
        return people.setdefault(key, PersonCount(key))

    q = select(EmailRecord.sender, EmailRecord.status, func.count(), func.max(EmailRecord.created_at)).where(
        EmailRecord.sender.is_not(None)).group_by(EmailRecord.sender, EmailRecord.status)
    if since is not None:
        q = q.where(EmailRecord.created_at >= since)
    for sender, status, n, last in session.execute(q):
        p = person(sender).sent_to_agent
        p.total += n
        if status is EmailStatus.PROCESSED:
            p.processed += n
        elif status is EmailStatus.DUPLICATE:
            p.duplicate += n
        elif status is EmailStatus.FAILED:
            p.failed += n
        elif status is not EmailStatus.IGNORED:
            p.in_progress += n
        if last and (p.last_at is None or _iso(last) > p.last_at):
            p.last_at = _iso(last)

    q = select(OutgoingMessage.to_address, OutgoingMessage.outcome, OutgoingMessage.kind, func.count(),
               func.max(OutgoingMessage.created_at)).group_by(OutgoingMessage.to_address, OutgoingMessage.outcome, OutgoingMessage.kind)
    if since is not None:
        q = q.where(OutgoingMessage.created_at >= since)
    for to, outcome, kind, n, last in session.execute(q):
        r = person(to).received_from_agent
        r.total += n
        if outcome == "SENT":
            r.sent += n
        elif outcome == "DRAFT_PREPARED":
            r.draft_prepared += n
        elif outcome == "BLOCKED":
            r.blocked += n
        elif outcome == "DRY_RUN":
            r.dry_run += n
        r.by_kind[kind] = r.by_kind.get(kind, 0) + n
        if last and (r.last_at is None or _iso(last) > r.last_at):
            r.last_at = _iso(last)

    ignored_q = select(func.count()).select_from(EmailRecord).where(EmailRecord.status == EmailStatus.IGNORED)
    if since is not None:
        ignored_q = ignored_q.where(EmailRecord.created_at >= since)
    ordered = sorted(people.values(), key=lambda p: (-(p.sent_to_agent.total + p.received_from_agent.total), p.address))
    return {
        "period": period,
        "people": [asdict(p) for p in ordered],
        "totals": {
            "people": len(ordered),
            "mails_sent_to_agent": sum(p.sent_to_agent.total for p in ordered),
            "mails_received_from_agent": sum(p.received_from_agent.sent for p in ordered),
            "drafts_not_sent": sum(p.received_from_agent.draft_prepared for p in ordered),
            "ignored_from_unlisted_senders": session.scalar(ignored_q) or 0,
        },
    }


def person_detail(session: Session, address: str, period: str = "all", limit: int = 100,
                  now: Optional[dt.datetime] = None) -> dict:
    """Every counted mail of one person as references, statuses and times (newest first). No subject, no content."""
    address = (address or "").strip().lower()[:320]
    since = period_start(period if period in PERIODS else "all", now)
    items: list[dict] = []
    q = select(EmailRecord).where(func.lower(EmailRecord.sender) == address)
    if since is not None:
        q = q.where(EmailRecord.created_at >= since)
    for e in session.scalars(q):
        items.append({"direction": "to_agent", "reference": e.reference, "status": e.status.value, "at": _iso(e.created_at)})
    q = select(OutgoingMessage).where(func.lower(OutgoingMessage.to_address) == address)
    if since is not None:
        q = q.where(OutgoingMessage.created_at >= since)
    for m in session.scalars(q):
        items.append({"direction": "from_agent", "reference": f"OUT-{m.id:06d}", "status": m.outcome, "kind": m.kind,
                      "at": _iso(m.created_at)})
    items.sort(key=lambda i: i["at"] or "", reverse=True)
    summary = next((p for p in counts_by_person(session, period, now)["people"] if p["address"] == address), None)
    return {"address": address, "period": period if period in PERIODS else "all", "counts": summary,
            "items": items[:limit], "truncated": len(items) > limit}


def change_signature(session: Session) -> tuple:
    """Changes whenever a mail arrives, changes status or is answered, so the server can tell when to push counts."""
    return (session.scalar(select(func.max(ProcessingLog.id))) or 0, session.scalar(select(func.max(OutgoingMessage.id))) or 0,
            session.scalar(select(func.max(EmailRecord.id))) or 0)
