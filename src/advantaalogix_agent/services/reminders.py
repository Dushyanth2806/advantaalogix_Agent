"""Reminders and the scheduler step (step 9 of the main loop).

A reminder says, in a few plain lines: what is pending, since when, who it is waiting for, and the one action
needed. It is sent only while the item is still pending (a case that was fixed, an opportunity that was won...
needs no reminder). Sending goes through the single send function, as a NEW message (not a reply). A reminder
that cannot be sent is retried, and after REMINDER_MAX_ATTEMPTS it is given up on and the reason is kept.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.logger import get_logger
from ..core.settings import Settings
from ..gmail.sender import send_reply
from ..models.base import utc_now
from ..models.enums import (CaseStatus, CorrectionStatus, OpportunityStatus, QuotationStatus,
                            ServiceRequestStatus)
from ..models.tables import (CorrectionRequest, Opportunity, Quotation, ReminderJob, ServiceRequest,
                             ShipmentCase)
from .audit import write_audit
from .replies import SIGNATURE

log = get_logger("advantaalogix.reminders")

# ref_type -> (model, statuses in which the item still needs attention)
PENDING = {
    "ShipmentCase": (ShipmentCase, {CaseStatus.OPEN, CaseStatus.VERIFICATION_RUNNING, CaseStatus.DISCREPANCIES_FOUND,
                                    CaseStatus.CORRECTION_REQUESTED, CaseStatus.RESUBMITTED, CaseStatus.VERIFIED}),
    "Quotation": (Quotation, {QuotationStatus.DRAFT, QuotationStatus.AWAITING_MISSING_INFO,
                              QuotationStatus.AWAITING_UPDATED_RATES}),
    "Opportunity": (Opportunity, {OpportunityStatus.NEW, OpportunityStatus.FOLLOW_UP}),
    "ServiceRequest": (ServiceRequest, {ServiceRequestStatus.OPEN, ServiceRequestStatus.IN_PROGRESS,
                                        ServiceRequestStatus.WAITING_FOR_CUSTOMER}),
    "CorrectionRequest": (CorrectionRequest, {CorrectionStatus.OPEN, CorrectionStatus.SENT, CorrectionStatus.STILL_OPEN}),
}

# kind -> (what is pending, the one action). {ref} is the item's reference.
TEMPLATES = {
    "CASE_CORRECTION": ("Shipment case {ref} is waiting for corrected documents",
                        "Send the corrected files as a reply to the verification report email."),
    "MISSING_INFO": ("The cost calculation {ref} is waiting for missing information",
                     "Reply to the email that listed the missing items, with those items."),
    "FOLLOW_UP": ("The sales enquiry {ref} has not been followed up",
                  "Contact the customer and pass the handover summary to the booking team."),
    "SERVICE_PENDING": ("The customer request {ref} is still open",
                        "Reply to the customer, or update the request."),
}


def reference_for(ref_type: str, obj) -> str:
    if ref_type in ("ShipmentCase", "Quotation"):
        return obj.reference_code
    if ref_type == "Opportunity":
        return obj.code or f"OP-{obj.id:06d}"
    if ref_type == "ServiceRequest":
        return f"SR-{obj.id:06d}"
    return f"{ref_type} {obj.id}"


def _load(session: Session, job: ReminderJob):
    entry = PENDING.get(job.ref_type)
    return (session.get(entry[0], job.ref_id), entry[1]) if entry else (None, set())


def is_pending(session: Session, job: ReminderJob) -> bool:
    obj, pending_states = _load(session, job)
    return obj is not None and obj.status in pending_states


def schedule_reminders(session: Session, settings: Settings, *, kind: str, ref_type: str, ref_id: int,
                       to_address: str, start: Optional[dt.datetime] = None,
                       days: Optional[list[int]] = None) -> list[ReminderJob]:
    """One reminder per configured day (REMINDER_DAYS) after `start`."""
    start = start or utc_now()
    jobs = []
    for day in (days if days is not None else settings.reminder_days):
        job = ReminderJob(kind=kind, ref_type=ref_type, ref_id=ref_id, due_at=start + dt.timedelta(days=day),
                          to_address=(to_address or "").strip().lower(), created_at=start)
        session.add(job)
        jobs.append(job)
    session.flush()
    return jobs


def cancel_reminders(session: Session, ref_type: str, ref_id: int, reason: str = "no longer needed") -> int:
    jobs = session.scalars(select(ReminderJob).where(ReminderJob.ref_type == ref_type, ReminderJob.ref_id == ref_id,
                                                     ReminderJob.outcome.is_(None))).all()
    for job in jobs:
        job.outcome, job.last_error = "NOT_NEEDED", reason
    return len(jobs)


def reminder_text(session: Session, job: ReminderJob, now: dt.datetime) -> tuple[str, str]:
    obj, _ = _load(session, job)
    ref = reference_for(job.ref_type, obj)
    what, action = TEMPLATES.get(job.kind, ("{ref} is still open", "Please deal with it, or reply to say it is finished."))
    since = job.created_at.strftime("%d-%b-%Y")
    who = getattr(obj, "responsible_user", None) or getattr(obj, "assigned_to", None) or job.to_address
    subject = f"Reminder: {what.format(ref=ref)}"
    body = (f"{what.format(ref=ref)} (since {since}).\n\n"
            f"Waiting for: {who}.\n"
            f"What to do: {action}\n"
            f"Reference: {ref}\n\n{SIGNATURE}\n")
    return subject, body


@dataclass
class ReminderRun:
    sent: int = 0
    not_needed: int = 0
    failed: int = 0
    gave_up: int = 0


def run_due_reminders(session: Session, gateway, settings: Settings, now: Optional[dt.datetime] = None) -> ReminderRun:
    now = now or utc_now()
    run = ReminderRun()
    due = session.scalars(select(ReminderJob).where(ReminderJob.outcome.is_(None), ReminderJob.due_at <= now)
                          .order_by(ReminderJob.due_at)).all()
    for job in due:
        if not is_pending(session, job):
            job.outcome, job.last_error = "NOT_NEEDED", "the item is no longer pending"
            run.not_needed += 1
            continue
        subject, body = reminder_text(session, job, now)
        job.attempts = (job.attempts or 0) + 1
        result = send_reply(session, gateway, settings, to_address=job.to_address or "", original_subject=subject,
                            body_text=body, thread_id=None, kind="reminder", as_reply=False)
        if result.outcome in ("SENT", "DRAFT_PREPARED", "DRY_RUN"):
            job.outcome, job.sent_at, job.last_error = "SENT", now, None
            run.sent += 1
            write_audit(session, actor="scheduler", object_type="ReminderJob", object_id=job.id, action="reminder_sent",
                        detail=f"{job.kind} for {job.ref_type} {job.ref_id}: {result.outcome}")
        else:
            job.last_error = result.reason[:500]
            run.failed += 1
            if job.attempts >= settings.reminder_max_attempts:
                job.outcome = "GAVE_UP"
                run.gave_up += 1
                write_audit(session, actor="scheduler", object_type="ReminderJob", object_id=job.id,
                            action="reminder_gave_up", detail=job.last_error)
    session.flush()
    return run


def run_scheduler(session_factory, gateway, settings: Settings, now: Optional[dt.datetime] = None) -> dict[str, int]:
    """Step 9 of the loop. Each step is separate so one failing step never stops the others or the loop."""
    summary: dict[str, int] = {}
    session = session_factory()
    try:
        run = run_due_reminders(session, gateway, settings, now)
        session.commit()
        summary.update(reminders_sent=run.sent, reminders_not_needed=run.not_needed,
                       reminders_failed=run.failed, reminders_gave_up=run.gave_up)
    except Exception as exc:
        session.rollback()
        log.error("reminder step failed: %s", type(exc).__name__)
        summary["reminder_step_failed"] = 1
    finally:
        session.close()
    return summary
