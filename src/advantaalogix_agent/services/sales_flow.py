"""Use case 3: a forwarded sales enquiry. The agent copies the details, records an opportunity, lists what is
missing and sends the employee (the sender) a handover summary for the booking team and the questions to ask
the prospect. It never mails the prospect or the booking team (owner decision 2026-12-05) and has no WON/LOST
keywords (no email text acts as a command)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..agents.sales_extractor import SalesInfo, extract_sales, load_fields
from ..core.exceptions import ClaudeOutputInvalid, ClaudeRefused
from ..core.llm import LLMClient
from ..core.settings import Settings
from ..documents.types import DocumentText
from ..models.enums import EmailStatus, OpportunityStatus, UseCase
from ..models.status import transition
from ..models.tables import Customer, EmailRecord, Opportunity
from .audit import write_audit
from .customers import add_contact, find_customer, register_customer
from .reminders import schedule_reminders
from .replies import SIGNATURE


@dataclass
class SalesOutcome:
    reply_outcome: Optional[str]
    summary: str
    reference: Optional[str]


def _code(opp: Opportunity) -> str:
    return opp.code or f"OP-{opp.id:06d}"


def sales_text(info: SalesInfo, code: str, is_new: bool, customer_line: str, fields: list[dict],
               missing: list[dict], status: str) -> str:
    out = [f"I have noted this sales enquiry ({code}).",
           "This is a summary for you. Nothing was sent to the customer, the booking team or anyone else.", ""]
    if not is_new:
        out += ["This continues an open enquiry in the same thread, so the earlier record was updated.", ""]
    out += ["Handover summary for the booking team (please forward it yourself):", "-----",
            f"Enquiry reference: {code}", f"Customer: {customer_line}"]
    if info.contact_name:
        out.append(f"Contact name: {info.contact_name}")
    for f in fields:
        if f["key"] == "customer_name":
            continue
        out.append(f"{f['label']}: {info.values.get(f['key']) or 'Not found'}")
    if info.needs:
        out.append("Other requests: " + "; ".join(info.needs))
    if info.source_snippet:
        out.append(f"In the customer's words: \"{info.source_snippet}\"")
    out += ["-----", ""]
    if missing:
        out.append("Still missing before this can be handed over:")
        out += [f"- {m['label']}" for m in missing]
        out += ["", "Questions you can ask the customer (I have not sent them):",
                "Please could you tell us " + "; ".join(m["ask"] for m in missing) + "."]
    else:
        out.append("Nothing is missing: all the details I look for are in the email.")
    out.append("")
    if info.notes:
        out += ["Please note:"] + [f"- {n}" for n in info.notes] + [""]
    out += [f"Status: {status}. Assigned to: you (the sender of this email).",
            "I have not quoted any price. If the customer wants a cost, send me the rates and details as a cost request.",
            "", SIGNATURE]
    return "\n".join(out) + "\n"


def sales_unreadable_text() -> str:
    return ("I could not read this enquiry reliably, so I have not recorded anything.\n\n"
            f"Nothing was sent to anyone else. Please handle it yourself or send it again.\n\n{SIGNATURE}\n")


def run_sales(session: Session, settings: Settings, llm: LLMClient, result, decision, docs: list[DocumentText],
              reply_fn, defer: bool = False) -> SalesOutcome:
    rec: EmailRecord = result.record
    parsed = result.parsed
    if not defer:
        rec.use_case = UseCase.SALES
        transition(session, rec, EmailStatus.CLASSIFIED, actor="agent", reason=f"SALES {decision.confidence:.2f} route=MODULE")

    def finish(reason: str) -> None:
        if not defer:
            transition(session, rec, EmailStatus.PROCESSED, actor="agent", reason=reason)
    try:
        info = extract_sales(llm, session, settings, parsed.subject, parsed.body_text, docs)
    except (ClaudeRefused, ClaudeOutputInvalid):
        sent = reply_fn(sales_unreadable_text(), "sales_unreadable_notice")
        finish("sales enquiry could not be read; sender told")
        return SalesOutcome(sent.outcome, "the enquiry could not be read reliably", None)

    if not info.is_enquiry and defer:
        return SalesOutcome(None, "not a sales enquiry", None)          # run-all mode: nothing to show
    if not info.is_enquiry:
        sent = reply_fn("I did not record a sales enquiry because I could not see anyone asking about shipping something "
                        f"in this email. Nothing was sent to anyone else.\n\n{SIGNATURE}\n", "sales_not_enquiry_notice")
        finish("not a sales enquiry; sender told")
        return SalesOutcome(sent.outcome, "not a sales enquiry", None)
    fields = load_fields()
    customer: Optional[Customer] = None
    customer_line = "Not found"
    name = info.values.get("customer_name", "")
    if name:
        found = find_customer(session, name)
        if found:
            customer, how = found
            customer_line = f"{name} (existing customer {customer.name}, matched by {how})"
        else:
            customer = register_customer(session, name).customer
            customer_line = f"{name} (new prospect, added to my records)"
        email = info.values.get("contact_email", "")
        if email or info.contact_name:
            add_contact(session, customer, info.contact_name, email)

    opp = None
    if rec.thread_id:
        opp = session.scalars(select(Opportunity).where(
            Opportunity.thread_id == rec.thread_id,
            Opportunity.status.in_([OpportunityStatus.NEW, OpportunityStatus.FOLLOW_UP]))).first()
    is_new = opp is None
    needs_text = "; ".join(info.needs) or None
    if opp is None:
        opp = Opportunity(customer_id=customer.id if customer else None, origin=info.values.get("origin"),
                          destination=info.values.get("destination"), goods=info.values.get("goods"), needs=needs_text,
                          source_snippet=info.source_snippet or None, owner_user=rec.sender, thread_id=rec.thread_id)
        session.add(opp)
        session.flush()
        opp.code = f"OP-{opp.id:06d}"
        schedule_reminders(session, settings, kind="FOLLOW_UP", ref_type="Opportunity", ref_id=opp.id,
                           to_address=rec.sender or "")
    else:
        # a later message only fills gaps and adds details; nothing already recorded is silently replaced
        for attr, key in (("origin", "origin"), ("destination", "destination"), ("goods", "goods")):
            new = info.values.get(key)
            if new and not getattr(opp, attr):
                setattr(opp, attr, new)
        if needs_text and not opp.needs:
            opp.needs = needs_text
        if customer and not opp.customer_id:
            opp.customer_id = customer.id
        # the summary shows what is recorded, merged with what this message adds
        for key, attr in (("origin", opp.origin), ("destination", opp.destination), ("goods", opp.goods)):
            if attr and key not in info.values:
                info.values[key] = attr
    missing = [f for f in fields if not info.values.get(f["key"])]
    code = _code(opp)
    write_audit(session, actor="agent", object_type="Opportunity", object_id=opp.id,
                action="recorded" if is_new else "updated",
                detail=f"customer_matched={customer is not None}; missing={[m['key'] for m in missing]}")
    text = sales_text(info, code, is_new, customer_line, fields, missing, opp.status.value)
    sent = reply_fn(text, "sales_handover")
    finish(f"sales enquiry {code}; reply {sent.outcome}")
    return SalesOutcome(sent.outcome, f"sales enquiry {code}", code)
