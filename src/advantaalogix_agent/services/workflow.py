"""One polling cycle (Phase 2: poll, ingest, label, tell senders about duplicates and failures).

Classification and routing to the use cases arrive in Phase 3 onwards; until then an accepted
email stays PARSED. Errors never crash the loop: log, mark FAILED with a reason, tell the sender
if known and allowed, carry on.
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ..agents.classifier import classify_email
from ..core.llm import LLMClient
from ..core.logger import get_logger
from ..core.settings import Settings
from ..documents.reader import read_document
from ..gmail import gateway as labels
from ..gmail.monitor import collect_new_ids, save_state
from ..gmail.parser import parse_email
from ..gmail.sender import send_reply
from ..models.enums import EmailStatus, UseCase
from ..gmail.types import SendResult
from ..schemas.classification import DocType, Intent
from ..models.status import transition
from ..models.tables import Attachment, Document, EmailRecord
from .audit import write_audit
from .cases import link_references, new_case, register_document
from .cost_flow import run_cost
from .sales_flow import run_sales
from .track_flow import run_track
from .clearance_flow import run_clearance
from .service_flow import run_service
from .browser import make_fetcher
from .doc_verify import extract_all, references_from, verify_case
from .live_checks import add_sections, live_sections
from .omni import run_all
from .ingest import IngestResult, ingest_message
from .reminders import run_scheduler
from ..documents.vision import upgrade_scans
from .checkpoints import qualifies, reply_for_documents
from .draft_check import draft_section
from .rules import load_rules
from .short_reply import build_short_reply
from .replies import (SIGNATURE, assumed_note, assumed_note_short,case_conflict_text, clarification_text, duplicate_text, failure_text, hold_text,
                      no_attachments_text)

log = get_logger("advantaalogix.workflow")


@dataclass
class CycleOutcome:
    gmail_id: str
    outcome: str                      # new | ignored | duplicate | failed
    reason: str = ""
    reference: Optional[str] = None
    reply: Optional[str] = None       # SENT | DRAFT_PREPARED | BLOCKED | DRY_RUN | None


def _label(gateway, gmail_id: str, name: str) -> None:
    try:
        gateway.apply_label(gmail_id, name)
    except Exception as exc:  # a label failure must never stop processing
        log.warning("label failed for %s: %s", gmail_id, type(exc).__name__)


def _handle_duplicate(session, gateway, settings, result: IngestResult) -> Optional[str]:
    rec, parsed, original = result.record, result.parsed, result.duplicate_of
    sent = send_reply(
        session, gateway, settings, to_address=rec.sender, original_subject=rec.subject or "",
        body_text=duplicate_text(original.received_at or original.created_at, original.reference),
        thread_id=rec.thread_id, in_reply_to=parsed.message_id if parsed else None,
        references=parsed.references if parsed else None, kind="duplicate_notice", email_id=rec.id)
    return sent.outcome


def _documents_route(session: Session, gateway, settings: Settings, llm: LLMClient, result: IngestResult,
                     decision, rows, docs, note: str = "", short_note: str = "", also_cost: bool = False) -> CycleOutcome:
    """Use case 2: read every document with Claude, group into a case, check, and reply to the sender.
    `note` / `short_note` go at the top of the reply (used when the request was not a single clear one).
    also_cost: the email asks for a cost calculation as well; it is calculated and added to this same reply
    (a second reply in the thread would be blocked, and the sender asked for both)."""
    rec, parsed = result.record, result.parsed
    rec.use_case = UseCase.DOCUMENTS
    transition(session, rec, EmailStatus.CLASSIFIED, actor="agent",
               reason=f"DOCUMENTS {decision.confidence:.2f} route=MODULE")

    def reply(body_text, body_html=None, kind="verification_report"):
        return send_reply(session, gateway, settings, to_address=rec.sender, original_subject=rec.subject or "",
                          body_text=body_text, body_html=body_html, thread_id=rec.thread_id,
                          in_reply_to=parsed.message_id, references=parsed.references, kind=kind, email_id=rec.id)

    if not rows:
        sent = reply(no_attachments_text([(a.filename, a.skipped_reason) for a in result.attachments if a.skipped_reason]),
                     kind="no_attachments_notice")
        transition(session, rec, EmailStatus.PROCESSED, actor="agent", reason="no documents attached; sender told")
        return CycleOutcome(rec.gmail_id, "new", "no documents attached", rec.reference, sent.outcome)

    hints = {i: t.value for i, t in decision.doc_types.items()}
    data = extract_all(session, llm, settings, docs, hints)
    match = link_references(session, references_from(data, decision.references))
    if match.conflict:
        from ..models.tables import ShipmentCase
        refs = [session.get(ShipmentCase, i).reference_code for i in match.conflict_case_ids]
        sent = reply(case_conflict_text(refs), kind="case_conflict_notice")
        transition(session, rec, EmailStatus.PROCESSED, actor="agent", reason=f"references point at cases {refs}")
        return CycleOutcome(rec.gmail_id, "new", f"references point at several cases {refs}", rec.reference, sent.outcome)
    case = match.case or new_case(session)
    rec.case_id = case.id
    for row, doc, d in zip(rows, docs, data):
        register_document(session, case, doc_type=d.doc_type, sha256=doc.sha256, attachment_id=row.id, doc_key=d.doc_key)
    skipped = [(a.filename, a.skipped_reason) for a in result.attachments if a.skipped_reason]
    outcome = verify_case(session, llm, settings, case, extra_unreadable=skipped,
                          only_sha256={doc.sha256 for doc in docs} if settings.verification_scope == "email" else None)
    sections = live_sections(session, settings, llm, make_fetcher(settings), data, case.id,
                             skip_hsn=settings.checkpoints_enabled and qualifies(data))
    sections = draft_section(data, docs, parsed.subject, parsed.body_text) + sections
    cost_block = _deferred_cost(session, settings, llm, result, decision, docs) if also_cost else ""
    checkpoint = reply_for_documents(session, settings, llm, outcome, data, docs, parsed, case.id)
    if checkpoint is not None:
        text, body_html = checkpoint, None
        if note:
            text, body_html = _with_note(text, body_html, note)
    elif settings.verification_reply_style == "short":
        text = build_short_reply(session, settings, llm, outcome, load_rules(), parsed.sender_name, sections,
                                 new_files=[a.filename for a in result.attachments if not a.skipped_reason])
        body_html = None
        if short_note:                                        # the short note goes right after the greeting
            greeting, _, rest = text.partition("\n\n")
            text = f"{greeting}\n\n{short_note}\n\n{rest}"
    else:
        text, body_html = add_sections(outcome.text, outcome.html, sections)
        if note:
            text, body_html = _with_note(text, body_html, note)
    if cost_block:
        text, body_html = add_sections(text, body_html, [cost_block])
    sent = reply(text, body_html)
    transition(session, rec, EmailStatus.PROCESSED, actor="agent",
               reason=f"verification round {outcome.round_no} for {case.reference_code}; report {sent.outcome}")
    return CycleOutcome(rec.gmail_id, "new",
                        f"{case.reference_code} round {outcome.round_no}: {len(outcome.verification.errors)} error(s)",
                        rec.reference, sent.outcome)


def _deferred_cost(session: Session, settings: Settings, llm: LLMClient, result: IngestResult, decision, docs) -> str:
    """The cost calculation as a section of the verification reply. Never sends its own email and never changes the
    email's status. If it cannot be completed the section says so; the verification reply is still sent."""
    captured: list[str] = []

    def capture(body_text, kind):
        captured.append(body_text)
        return SendResult("DEFERRED", None, "included in the combined reply")

    try:
        run_cost(session, settings, llm, result, decision, docs, capture, defer=True)
    except Exception as exc:                               # the document check must still be delivered
        log.warning("combined reply: the cost calculation failed (%s)", type(exc).__name__)
        return ("COST CALCULATION\n\nI could not complete the cost calculation because something went wrong. "
                "Nothing was estimated.")
    if not captured:
        return ""
    head, sep, _ = captured[0].rpartition(SIGNATURE)
    return "COST CALCULATION\n\n" + (head if sep else captured[0]).strip()


def _with_note(text: str, body_html: Optional[str], note: str) -> tuple[str, Optional[str]]:
    new_html = body_html
    if body_html:
        block = "<pre style=\"font-family:Arial,sans-serif;font-size:14px;white-space:pre-wrap\">" + html.escape(note) + "</pre>"
        new_html = re.sub(r"(<body[^>]*>)", lambda m: m.group(1) + block, body_html, count=1)
    return note.rstrip() + "\n\n" + text, new_html


# Document types that a verification can say something about. Other types (bank statements, rate quotations,
# booking records, unknown) are not shipping-document sets, so they are never verified by assumption.
_NOT_VERIFIABLE = {DocType.OTHER, DocType.CATALOGUE, DocType.PRICE_LIST, DocType.BANK_STATEMENT, DocType.RATE_QUOTATION, DocType.BOOKING_DETAILS}


def _found_lines(decision, rows) -> list[str]:
    """Plain lines on what was recognised: attachments with their type, and the numbers that appear in the source."""
    lines = []
    for index, row in enumerate(rows, start=1):
        doc_type = decision.doc_types.get(index)
        label = doc_type.value.replace("_", " ").lower() if doc_type and doc_type is not DocType.OTHER else "type not recognised"
        lines.append(f"{row.filename}: {label}")
    if decision.references:
        lines.append("Numbers found: " + ", ".join(decision.references))
    if decision.summary:
        lines.append("Your email seems to say: " + decision.summary)
    return lines


def _cost_route(session: Session, gateway, settings: Settings, llm: LLMClient, result: IngestResult,
                decision, docs) -> CycleOutcome:
    """Use case 1: calculate the shipment cost from the thread and reply to the sender."""
    rec, parsed = result.record, result.parsed

    def reply(body_text, kind):
        return send_reply(session, gateway, settings, to_address=rec.sender, original_subject=rec.subject or "",
                          body_text=body_text, thread_id=rec.thread_id, in_reply_to=parsed.message_id,
                          references=parsed.references, kind=kind, email_id=rec.id)

    outcome = run_cost(session, settings, llm, result, decision, docs, reply)
    return CycleOutcome(rec.gmail_id, "new", outcome.summary, rec.reference, outcome.reply_outcome)


def _service_route(session: Session, gateway, settings: Settings, llm: LLMClient, result: IngestResult,
                   decision, docs) -> CycleOutcome:
    """Use case 4: summarise a forwarded customer email for the employee who sent it."""
    rec, parsed = result.record, result.parsed

    def reply(body_text, kind):
        return send_reply(session, gateway, settings, to_address=rec.sender, original_subject=rec.subject or "",
                          body_text=body_text, thread_id=rec.thread_id, in_reply_to=parsed.message_id,
                          references=parsed.references, kind=kind, email_id=rec.id)

    outcome = run_service(session, settings, llm, result, decision, docs, reply)
    return CycleOutcome(rec.gmail_id, "new", outcome.summary, rec.reference, outcome.reply_outcome)


def _sales_route(session: Session, gateway, settings: Settings, llm: LLMClient, result: IngestResult,
                 decision, docs) -> CycleOutcome:
    """Use case 3: record a sales enquiry and send the employee the handover summary."""
    rec, parsed = result.record, result.parsed

    def reply(body_text, kind):
        return send_reply(session, gateway, settings, to_address=rec.sender, original_subject=rec.subject or "",
                          body_text=body_text, thread_id=rec.thread_id, in_reply_to=parsed.message_id,
                          references=parsed.references, kind=kind, email_id=rec.id)

    outcome = run_sales(session, settings, llm, result, decision, docs, reply)
    return CycleOutcome(rec.gmail_id, "new", outcome.summary, rec.reference, outcome.reply_outcome)


def _track_route(session: Session, gateway, settings: Settings, llm: LLMClient, result: IngestResult,
                 decision, docs) -> CycleOutcome:
    rec, parsed = result.record, result.parsed

    def reply(body_text, kind):
        return send_reply(session, gateway, settings, to_address=rec.sender, original_subject=rec.subject or "",
                          body_text=body_text, thread_id=rec.thread_id, in_reply_to=parsed.message_id,
                          references=parsed.references, kind=kind, email_id=rec.id)

    outcome = run_track(session, settings, llm, make_fetcher(settings), result, decision, docs, reply)
    return CycleOutcome(rec.gmail_id, "new", outcome.summary, rec.reference, outcome.reply_outcome)


def _clearance_route(session: Session, gateway, settings: Settings, llm: LLMClient, result: IngestResult,
                     decision, docs) -> CycleOutcome:
    rec, parsed = result.record, result.parsed

    def reply(body_text, kind):
        return send_reply(session, gateway, settings, to_address=rec.sender, original_subject=rec.subject or "",
                          body_text=body_text, thread_id=rec.thread_id, in_reply_to=parsed.message_id,
                          references=parsed.references, kind=kind, email_id=rec.id)

    outcome = run_clearance(session, settings, llm, result, decision, docs, reply)
    return CycleOutcome(rec.gmail_id, "new", outcome.summary, rec.reference, outcome.reply_outcome)


def _thread_hint(session: Session, rec) -> str:
    """What earlier stored messages of this thread were classified as (our own records)."""
    if not rec.thread_id:
        return ""
    found = session.scalars(select(EmailRecord.use_case).where(
        EmailRecord.thread_id == rec.thread_id, EmailRecord.id < rec.id, EmailRecord.use_case.is_not(None))).all()
    return ", ".join(sorted({u.value for u in found}))


def _classify_and_route(session: Session, gateway, settings: Settings, llm: LLMClient,
                        result: IngestResult) -> CycleOutcome:
    """Read the attachments, classify, record the use case. Until the use-case modules exist (Phase 5+)
    only unclear or on-hold requests get a reply; classified requests wait at CLASSIFIED."""
    rec, parsed = result.record, result.parsed
    rows = session.scalars(select(Attachment).where(Attachment.email_id == rec.id)
                           .order_by(Attachment.id)).all()
    docs = [read_document(Path(a.path), settings, a.filename) for a in rows]
    upgrade_scans(session, settings, llm, rows, docs)         # poor scans are read again from their image (flag, off by default)
    for row, doc in zip(rows, docs):
        row.page_count = len(doc.pages) or None
    decision = classify_email(llm, session, settings, parsed, docs, _thread_hint(session, rec))
    if settings.run_all_modules and decision.route != "HOLD":
        return run_all(session, gateway, settings, llm, result, decision, rows, docs)
    if decision.route == "MODULE" and decision.use_case is UseCase.DOCUMENTS:
        return _documents_route(session, gateway, settings, llm, result, decision, rows, docs)
    # Owner rule 2026-12-08: never send the menu; document verification is the default. With no attachment the
    # documents route tells the sender that no document was attached.
    if decision.route == "HUMAN" and settings.assume_document_verification:
        write_audit(session, actor="agent", object_type="EmailRecord", object_id=rec.id, action="assumed_documents",
                    detail=f"request unclear ({'; '.join(decision.reasons)}); shipping documents attached; verifying")
        did_cost = Intent.COST in decision.asked
        return _documents_route(session, gateway, settings, llm, result, decision, rows, docs,
                                note=assumed_note(_found_lines(decision, rows), decision.reasons, did_cost),
                                short_note=assumed_note_short(decision.reasons, did_cost), also_cost=did_cost)
    # Group into a shipment case only when the request is clear (route MODULE) and identifiers were found.
    case, case_note = None, ""
    if decision.route == "MODULE":
        match = link_references(session, decision.references)
        case = match.case
        if match.conflict:
            case_note = f"; references point at several cases {match.conflict_case_ids}, not linked"
        elif case is not None:
            case_note = f"; case {case.reference_code}" + (" (new)" if match.created else "")
            rec.case_id = case.id
    for index, (row, doc) in enumerate(zip(rows, docs), start=1):
        doc_type = decision.doc_types.get(index)
        type_value = doc_type.value if doc_type else None
        if case is not None:
            register_document(session, case, doc_type=type_value, sha256=doc.sha256, attachment_id=row.id)
        else:
            session.add(Document(attachment_id=row.id, sha256=doc.sha256, doc_type=type_value))
    unreadable = [(p.document, p.page, p.problem) for d in docs for p in d.pages if not p.readable]
    unreadable += [(d.filename, 0, d.error) for d in docs if d.error]
    unreadable += [(a.filename, 0, a.skipped_reason) for a in result.attachments if a.skipped_reason]
    write_audit(session, actor="agent", object_type="EmailRecord", object_id=rec.id, action="classified",
                detail=(f"route={decision.route}; unreadable pages={[(n, pg) for n, pg, _ in unreadable]}; "
                        f"references kept={len(decision.references)} dropped={len(decision.dropped_references)}; "
                        f"claude_reason={decision.claude_reason!r}{case_note}"))
    if decision.route == "MODULE" and decision.use_case is UseCase.COST:
        return _cost_route(session, gateway, settings, llm, result, decision, docs)
    if decision.route == "MODULE" and decision.use_case is UseCase.SALES:
        return _sales_route(session, gateway, settings, llm, result, decision, docs)
    if decision.route == "MODULE" and decision.use_case is UseCase.SERVICE:
        return _service_route(session, gateway, settings, llm, result, decision, docs)
    if decision.route == "MODULE" and decision.use_case is UseCase.CLEARANCE:
        return _clearance_route(session, gateway, settings, llm, result, decision, docs)
    if decision.route == "MODULE" and decision.use_case is UseCase.TRACKING:
        return _track_route(session, gateway, settings, llm, result, decision, docs)
    rec.use_case = decision.use_case
    transition(session, rec, EmailStatus.CLASSIFIED, actor="agent",
               reason=f"{decision.use_case.value} {decision.confidence:.2f} route={decision.route}")
    if decision.route == "MODULE":
        return CycleOutcome(rec.gmail_id, "new", f"classified as {decision.use_case.value}", rec.reference)

    if decision.route == "HUMAN":
        body = clarification_text(decision.reasons, unreadable, _found_lines(decision, rows))
    else:
        body = hold_text(decision.reasons, unreadable)
    reply = send_reply(session, gateway, settings, to_address=rec.sender, original_subject=rec.subject or "",
                       body_text=body, thread_id=rec.thread_id, in_reply_to=parsed.message_id,
                       references=parsed.references, kind=f"{decision.route.lower()}_notice", email_id=rec.id)
    transition(session, rec, EmailStatus.PROCESSED, actor="agent",
               reason=f"needs a person ({decision.route}); sender told")
    return CycleOutcome(rec.gmail_id, "new", "; ".join(decision.reasons), rec.reference, reply.outcome)


def process_message(session: Session, gateway, settings: Settings, gmail_id: str,
                    llm: Optional[LLMClient] = None) -> CycleOutcome:
    raw = gateway.fetch_raw(gmail_id)
    result = ingest_message(session, settings, raw)
    if result.outcome == "already_seen":
        return CycleOutcome(gmail_id, "already_seen")
    rec = result.record
    if result.outcome == "ignored":
        _label(gateway, gmail_id, labels.LABEL_IGNORED)
        return CycleOutcome(gmail_id, "ignored", result.reason, rec.reference)  # no reply, ever
    if result.outcome == "duplicate":
        reply = _handle_duplicate(session, gateway, settings, result)
        _label(gateway, gmail_id, labels.LABEL_DUPLICATE)
        return CycleOutcome(gmail_id, "duplicate", result.reason, rec.reference, reply)
    if llm is None:
        return CycleOutcome(gmail_id, "new", "accepted; not classified (no Claude client)", rec.reference)
    from ..core.llm import email_scope
    with email_scope(rec.id):
        return _classify_and_route(session, gateway, settings, llm, result)


def _record_failure(session: Session, gateway, settings: Settings, gmail_id: str, exc: Exception) -> CycleOutcome:
    """Mark FAILED (no content in the reason) and tell the sender if they are known and allowed."""
    reason = f"{type(exc).__name__} while processing"
    log.error("processing failed for %s: %s", gmail_id, type(exc).__name__)
    rec = session.query(EmailRecord).filter_by(gmail_id=gmail_id).first()
    if rec is None:
        rec = EmailRecord(gmail_id=gmail_id)
        session.add(rec)
        session.flush()
    if rec.status in (EmailStatus.RECEIVED, EmailStatus.PARSED, EmailStatus.CLASSIFIED):
        rec.failure_reason = reason
        transition(session, rec, EmailStatus.FAILED, actor="agent", reason=reason)
    reply = None
    try:
        raw = gateway.fetch_raw(gmail_id)
        sender = parse_email(raw, settings.trusted_auth_server).sender
        if rec.sender is None and sender and settings.is_sender_allowed(sender):
            rec.sender = sender
        if rec.sender and settings.is_sender_allowed(rec.sender):
            reply = send_reply(session, gateway, settings, to_address=rec.sender,
                               original_subject=rec.subject or "", body_text=failure_text(rec.reference),
                               thread_id=rec.thread_id or raw.thread_id, kind="failure_notice",
                               email_id=rec.id).outcome
    except Exception as inner:  # never let the notice itself crash the loop
        log.error("failure notice not sent for %s: %s", gmail_id, type(inner).__name__)
    _label(gateway, gmail_id, labels.LABEL_FAILED)
    return CycleOutcome(gmail_id, "failed", reason, rec.reference, reply)


def run_cycle(session_factory: sessionmaker, gateway, settings: Settings,
              llm: Optional[LLMClient] = None) -> list[CycleOutcome]:
    outcomes: list[CycleOutcome] = []
    with session_factory() as session:
        ids, new_state = collect_new_ids(session, gateway)
    for gmail_id in ids:
        session = session_factory()
        try:
            outcomes.append(process_message(session, gateway, settings, gmail_id, llm))
            session.commit()
        except Exception as exc:
            session.rollback()
            try:
                outcomes.append(_record_failure(session, gateway, settings, gmail_id, exc))
                session.commit()
            except Exception as inner:
                session.rollback()
                log.error("could not record failure for %s: %s", gmail_id, type(inner).__name__)
        finally:
            session.close()
    with session_factory() as session:
        save_state(session, new_state)
        session.commit()
    run_scheduler(session_factory, gateway, settings)   # step 9: reminders; never raises
    return outcomes
