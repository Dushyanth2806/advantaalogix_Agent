"""Use case 4: a forwarded customer email. The agent summarises it, matches customer and booking in its records,
records a service request and sends the employee (the sender) a summary with a suggested reply.
The agent NEVER mails the customer (owner decision 2026-12-05); the employee sends the reply themselves."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .browser import make_fetcher
from .hsn_list import describe_codes, hsn_answer_lines, hsn_in_material
from ..agents.info_answer import CAVEAT, InfoResult, answer_information
from ..agents.service_extractor import ServiceInfo, extract_service
from ..core.exceptions import ClaudeOutputInvalid, ClaudeRefused, LLMError, TransientError
from ..core.llm import LLMClient
from ..core.settings import Settings
from ..documents.types import DocumentText
from ..models.enums import EmailStatus, ServiceRequestStatus, UseCase
from ..models.status import transition
from ..models.tables import Booking, Customer, EmailRecord, ServiceRequest
from .audit import write_audit
from .customers import find_customer, suggest_similar
from .reminders import schedule_reminders
from .replies import SIGNATURE
from .web_research import (ResearchResult, basis_line, findings_text, load_sources, research_required_documents,
                           save_research, sources_lines)


@dataclass
class ServiceOutcome:
    reply_outcome: Optional[str]
    summary: str
    reference: Optional[str]


def _bookings(session: Session, refs: list[str]) -> list[Booking]:
    wanted = {r.strip().lower() for r in refs if r.strip()}
    if not wanted:
        return []
    return list(session.scalars(select(Booking).where(func.lower(Booking.reference).in_(wanted))))


def answer_block(info: ServiceInfo, answer: Optional[InfoResult], research: Optional[ResearchResult] = None,
                 research_on: bool = False) -> list[str]:
    """The answer to a question asking us for information (for example required documents). Specific, structured,
    no questions back to the sender, and no links (they are given only if the sender asks for the sources)."""
    if not info.information_request:
        return []
    out = ["ANSWER TO YOUR QUESTION", f"Question: {info.information_request}", ""]
    if answer is None or not answer.usable:
        return out + ["I could not write a reliable answer to this question, so I have not guessed. "
                      "Please ask the customs broker or the documents team.", ""]
    if answer.topic:
        out += [f"Topic: {answer.topic}", ""]
    if answer.checklist:
        out.append("DOCUMENT CHECKLIST")
        out += [f"{i}. {name}: {status}" for i, (name, status) in enumerate(answer.checklist, start=1)]
        out.append("")
    if answer.sections:
        out.append("IMPORTANT REGULATORY REQUIREMENTS")
        for heading, points in answer.sections:
            out.append(f"{heading}:")
            out += [f"- {p}" for p in points]
            out.append("")
    if answer.details_needed:
        out.append("PRODUCT DETAILS NEEDED TO CONFIRM THE EXACT REQUIREMENTS")
        out += [f"- {p}" for p in answer.details_needed]
        out.append("")
    if answer.from_supplier:
        out.append("DOCUMENTS TO OBTAIN FROM THE SUPPLIER")
        out += [f"{i}. {p}" for i, p in enumerate(answer.from_supplier, start=1)]
        out.append("")
    if answer.recommendation:
        out += ["RECOMMENDATION", answer.recommendation, ""]
    if answer.unclear:
        out += ["I did not understand these words in your question, so I did not use them: " + "; ".join(answer.unclear)
                + ". Please tell me what they mean.", ""]
    if answer.dropped:
        out += [f"{answer.dropped} point(s) were left out because they contained numbers I cannot verify.", ""]
    return out + [basis_line(research, research_on), CAVEAT, ""]


def service_text(info: ServiceInfo, sr_ref: str, status: str, is_new: bool, customer_line: str, booking_lines: list[str],
                 unmatched: list[str], sender_note: str = "", answer: Optional[InfoResult] = None,
                 research: Optional[ResearchResult] = None, research_on: bool = False,
                 hsn_lines: Optional[list[str]] = None) -> str:
    if hsn_lines:
        return "\n".join(hsn_lines + ["Nothing was sent to anyone else.", "", SIGNATURE]) + "\n"
    if info.information_request:
        return "\n".join(answer_block(info, answer, research, research_on) + ["Nothing was sent to anyone else.", "", SIGNATURE]) + "\n"
    out = [f"I have noted this customer request ({sr_ref}). Category: {info.category}.",
           "This is a summary for you. Nothing was sent to the customer or to anyone else.", ""]
    if not is_new:
        out += ["This continues an open request in the same thread, so the earlier record was updated.", ""]
    if info.needs_person:
        out += [f"A person must handle this one: {info.needs_person}.", ""]
    out += [f"Customer: {customer_line}"]
    if info.customer_email:
        out.append(f"Customer email address (from the text): {info.customer_email}")
    out.append("")
    if booking_lines or info.references:
        out.append("References in the email:")
        out += [f"- {line}" for line in booking_lines]
        out += [f"- {r}: no booking with this reference in my records" for r in unmatched]
        out.append("")
    if info.summary:
        out += ["What the customer wants:", info.summary, ""]
    if info.asks:
        out.append("The customer's own words:")
        out += [f"{i}. {text} - \"{quote}\"" for i, (text, quote) in enumerate(info.asks, start=1)]
        out.append("")
    if info.deadlines:
        out += ["Deadlines the customer mentions: " + "; ".join(info.deadlines), ""]
    if info.suggested_reply:
        out += ["Suggested reply (please check it and send it yourself; I have not sent it):", "-----",
                info.suggested_reply, "-----", ""]
    else:
        out += [f"No suggested reply: {info.reply_withheld}.", ""]
    if info.notes:
        out += ["Please note:"] + [f"- {n}" for n in info.notes] + [""]
    out += [f"Status: {status}. Assigned to: you (the sender of this email).",
            "I have not checked any shipment status, tracking or payment for this reply. Nothing in it is verified "
            "beyond the customer's own words and my records.", "", SIGNATURE]
    return "\n".join(out) + "\n"


def service_unreadable_text() -> str:
    return ("I could not summarise this customer email reliably, so I have not recorded anything.\n\n"
            "Nothing was sent to the customer or to anyone else. Please handle it yourself or send it again.\n\n"
            f"{SIGNATURE}\n")


def run_service(session: Session, settings: Settings, llm: LLMClient, result, decision, docs: list[DocumentText],
                reply_fn, defer: bool = False) -> ServiceOutcome:
    rec: EmailRecord = result.record
    parsed = result.parsed
    if not defer:
        rec.use_case = UseCase.SERVICE
        transition(session, rec, EmailStatus.CLASSIFIED, actor="agent", reason=f"SERVICE {decision.confidence:.2f} route=MODULE")

    def finish(reason: str) -> None:
        if not defer:
            transition(session, rec, EmailStatus.PROCESSED, actor="agent", reason=reason)
    try:
        info = extract_service(llm, session, settings, parsed.subject, parsed.body_text, docs)
    except (ClaudeRefused, ClaudeOutputInvalid):
        sent = reply_fn(service_unreadable_text(), "service_unreadable_notice")
        finish("customer email could not be read; sender told")
        return ServiceOutcome(sent.outcome, "the customer email could not be read reliably", None)

    if info.asks_for_sources:
        notes = load_sources(session, rec.thread_id or "")
        text = "\n".join(sources_lines(notes) + ["", "Nothing was sent to anyone else.", "", SIGNATURE]) + "\n"
        sent = reply_fn(text, "service_sources")
        finish(f"sources shown; reply {sent.outcome}")
        return ServiceOutcome(sent.outcome, "the sender asked for the sources", None)

    customer: Optional[Customer] = None
    customer_line = "Not found in the email"
    if info.customer_name:
        found = find_customer(session, info.customer_name)
        if found:
            customer = found[0]
            customer_line = f"{info.customer_name} (matched to {customer.name} in my records, by {found[1]})"
        else:
            similar = suggest_similar(session, info.customer_name)
            customer_line = f"{info.customer_name} (not in my records)"
            if similar:
                customer_line += ". Similar names in my records, for you to check: " + ", ".join(c.name for c in similar[:3])
    bookings = _bookings(session, info.references)
    booking_lines = [f"{b.reference}: booking found" + (f", state {b.state}" if b.state else ", no state recorded")
                     for b in bookings]
    unmatched = [r for r in info.references if r.lower() not in {b.reference.lower() for b in bookings}]

    sr = None
    if rec.thread_id:
        sr = session.scalars(select(ServiceRequest).where(
            ServiceRequest.thread_id == rec.thread_id, ServiceRequest.status != ServiceRequestStatus.RESOLVED)).first()
    is_new = sr is None
    if sr is None:
        sr = ServiceRequest(category=info.category, customer_id=customer.id if customer else None,
                            booking_id=bookings[0].id if bookings else None, summary=(info.summary or None),
                            thread_id=rec.thread_id, assigned_to=rec.sender)
        session.add(sr)
        session.flush()
        schedule_reminders(session, settings, kind="SERVICE_PENDING", ref_type="ServiceRequest", ref_id=sr.id,
                           to_address=rec.sender or "")
    else:
        sr.summary = info.summary or sr.summary
        sr.category = info.category
        if customer and not sr.customer_id:
            sr.customer_id = customer.id
        if bookings and not sr.booking_id:
            sr.booking_id = bookings[0].id
        if sr.status is ServiceRequestStatus.WAITING_FOR_CUSTOMER:
            transition(session, sr, ServiceRequestStatus.IN_PROGRESS, actor="agent",
                       reason=f"the thread continued in {rec.reference}")
    sr_ref = f"SR-{sr.id:06d}"
    write_audit(session, actor="agent", object_type="ServiceRequest", object_id=sr.id,
                action="recorded" if is_new else "updated",
                detail=f"category={info.category}; customer_matched={customer is not None}; bookings={len(bookings)}; "
                       f"reply_withheld={bool(info.reply_withheld)}")
    answer = None
    research = None
    hsn_lines: list[str] = []
    if info.asks_about_hsn:                      # the codes are in the sender's own material: list them, no checklist
        files = [(a.path, a.filename) for a in result.attachments if a.path]
        entries = hsn_in_material(files, docs, f"{parsed.subject}\n{parsed.body_text}")
        skipped = [(a.filename, a.skipped_reason) for a in result.attachments if a.skipped_reason]
        official = describe_codes(session, settings, llm, make_fetcher(settings), entries)
        hsn_lines = hsn_answer_lines(entries, [n for _, n in files], skipped, info.information_request, official,
                                     settings.icegate_max_codes)
    elif info.information_request:
        research = research_required_documents(session, settings, llm, info.information_request)
        save_research(session, rec.thread_id or rec.reference or "", research)
        try:
            answer = answer_information(llm, session, settings, parsed.subject, info.information_request,
                                        findings_text(research))
        except (ClaudeRefused, ClaudeOutputInvalid, TransientError, LLMError):
            answer = None
    text = service_text(info, sr_ref, sr.status.value, is_new, customer_line, booking_lines, unmatched, answer=answer,
                        research=research, research_on=settings.web_research_enabled, hsn_lines=hsn_lines)
    sent = reply_fn(text, "service_summary")
    finish(f"service request {sr_ref}; reply {sent.outcome}")
    return ServiceOutcome(sent.outcome, f"service request {sr_ref} ({info.category})", sr_ref)
