"""Use case 1 end to end: gather the thread, read the rates with Claude, calculate exactly, check with a second
calculation, store the quotation, reply to the sender. No approval step (owner decision 2026-12-05)."""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..agents.cost_extractor import ThreadMessage, extract_costs, strip_quotes
from ..core.exceptions import ClaudeOutputInvalid, ClaudeRefused
from ..core.llm import LLMClient
from ..core.logger import get_logger
from ..core.settings import Settings
from ..documents.reader import read_document
from ..documents.types import DocumentText
from ..gmail.parser import parse_email
from ..gmail.types import RawMessage
from ..models.enums import EmailStatus, QuotationStatus, UseCase
from ..models.status import transition
from ..models.tables import Attachment, EmailRecord, Quotation, QuotationLine, RateSource
from .audit import write_audit
from ..schemas.classification import Intent
from .cost_engine import CostResult, Fact, Flag, calculate, verify
from .memory import ENGINE_FACT, asked_before, mark_asked, recall, remember
from .cost_report import cost_check_failed_text, cost_text, cost_unreadable_text
from .exact import is_terminating
from .reminders import schedule_reminders
from .replies import SIGNATURE

log = get_logger("advantaalogix.cost")

_OPEN = (QuotationStatus.DRAFT, QuotationStatus.AWAITING_MISSING_INFO, QuotationStatus.AWAITING_UPDATED_RATES,
         QuotationStatus.CALCULATED)


@dataclass
class CostOutcome:
    reply_outcome: Optional[str]
    summary: str
    quotation_refs: list[str]
    suggest: list = field(default_factory=list)     # (key, detail) of what to write next time (services/suggest.py)
    nothing: bool = False                           # no rates were found and nothing was sent (run-all mode)


_QUESTION_KEYS = (("Is the shipment EXW", "TERMS"), ("The Incoterm in the email is not EXW", "TERMS"),
                  ("Is this shipment by air", "TRANSPORT"), ("Is it a full container", "LOAD_TYPE"))


def _question_key(question: str) -> Optional[str]:
    return next((k for prefix, k in _QUESTION_KEYS if question.startswith(prefix)), None)


def _remember_from(session: Session, calc: CostResult, refs: list[str], rec) -> None:
    """Keep what this calculation settled (terms, air/sea, full/shared container) for the shipment's reference numbers."""
    if not refs or not calc.scenarios:
        return
    parts = (calc.scenarios[0].mode or "").split("-")
    source = f"your email {rec.reference}" if rec.reference else "an earlier email"
    if parts and parts[0] in ("AIR", "SEA"):
        remember(session, refs, "TRANSPORT", parts[0].lower(), source, rec.thread_id)
    if len(parts) == 3 and parts[1] in ("FCL", "LCL"):
        remember(session, refs, "LOAD_TYPE", parts[1], source, rec.thread_id)
    if parts and parts[-1] in ("EXW", "FOB"):
        remember(session, refs, "TERMS", parts[-1], source, rec.thread_id)


def exact_text(value: Optional[Fraction]) -> Optional[str]:
    """Machine-readable exact value: a decimal when it ends, else 'numerator/denominator'. Never rounded."""
    if value is None:
        return None
    if value.denominator == 1:
        return str(value.numerator)
    if is_terminating(value):
        return format(Decimal(value.numerator) / Decimal(value.denominator), "f")
    return f"{value.numerator}/{value.denominator}"


def _decimal_or_none(value: Optional[Fraction]) -> Optional[Decimal]:
    if value is None or not is_terminating(value):
        return None
    return Decimal(value.numerator) / Decimal(value.denominator)


def gather_thread(session: Session, settings: Settings, rec: EmailRecord, parsed, current_docs: list[DocumentText]
                  ) -> list[ThreadMessage]:
    """Earlier stored messages of the same thread (allowlisted senders only; nothing else is ever stored) plus this one."""
    earlier: list[EmailRecord] = []
    if rec.thread_id:
        earlier = list(session.scalars(
            select(EmailRecord).where(
                EmailRecord.thread_id == rec.thread_id, EmailRecord.id != rec.id, EmailRecord.id < rec.id,
                EmailRecord.raw_path.is_not(None),
                EmailRecord.status.notin_([EmailStatus.IGNORED, EmailStatus.DUPLICATE, EmailStatus.FAILED]))
            .order_by(EmailRecord.id)))
    keep = max(settings.cost_thread_max_messages - 1, 0)
    earlier = earlier[-keep:] if keep else []
    messages: list[ThreadMessage] = []
    for e in earlier:
        try:
            body = parse_email(RawMessage(e.gmail_id, e.thread_id or "", Path(e.raw_path).read_bytes()),
                               settings.trusted_auth_server).body_text
        except OSError:
            log.warning("earlier message %s could not be read from disk", e.reference)
            continue
        rows = session.scalars(select(Attachment).where(Attachment.email_id == e.id).order_by(Attachment.id)).all()
        docs = [read_document(Path(a.path), settings, a.filename) for a in rows if a.path]
        when = (e.received_at or e.created_at).strftime("%d-%b-%Y")
        messages.append(ThreadMessage(len(messages) + 1, f"the earlier email of {when}", strip_quotes(body), docs, e.id))
    messages.append(ThreadMessage(len(messages) + 1, "this email", strip_quotes(parsed.body_text),
                                  list(current_docs), rec.id))
    return messages


def _persist(session: Session, rec: EmailRecord, result: CostResult, messages: list[ThreadMessage],
             inp_rates) -> list[Quotation]:
    email_ids = {m.number: m.email_id for m in messages}
    msg_of = {r.idx: r.message for r in inp_rates}
    out: list[Quotation] = []
    for sc in result.scenarios:
        q = Quotation(reference_code=f"tmp-{rec.id}-{len(out)}", case_id=rec.case_id, mode=sc.mode,
                      currency_totals={cur: exact_text(v) for cur, v in sc.totals.items()},
                      rate_validity="; ".join(sc.validity_text)[:200] or None, thread_id=rec.thread_id,
                      source_email_id=rec.id)
        session.add(q)
        session.flush()
        q.reference_code = f"QT-{q.id:06d}"
        for ln in sc.lines:
            flag = ln.state if ln.state != "CALCULATED" else None
            if ln.state == "CALCULATED" and ln.total is not None and not is_terminating(ln.total):
                flag = "EXACT_FRACTION:" + exact_text(ln.total)
            session.add(QuotationLine(
                quotation_id=q.id, section=ln.section, description=ln.description[:300], basis=(ln.basis or None),
                qty=_decimal_or_none(ln.qty), unit_rate=_decimal_or_none(ln.rate), currency=ln.currency,
                minimum=_decimal_or_none(ln.minimum), line_total=_decimal_or_none(ln.total),
                source_email_id=email_ids.get(msg_of.get(ln.ref)), source_location=(ln.source[:300] or None),
                flag=flag[:64] if flag else None))
        for src in sorted({ln.source for ln in sc.lines if ln.source}):
            session.add(RateSource(quotation_id=q.id, email_id=rec.id, location=src[:300],
                                   validity_text=("; ".join(sc.validity_text)[:300] or None)))
        totals = {c: exact_text(v) for c, v in sc.totals.items()}
        write_audit(session, actor="agent", object_type="Quotation", object_id=q.id, action="calculated",
                    detail=(f"mode={sc.mode}; status={sc.state}; totals={totals}; lines={len(sc.lines)}; "
                            f"missing={len(sc.missing_facts) + len(sc.missing_charges)}"))
        out.append(q)
    return out


def _supersede_older(session: Session, rec: EmailRecord, keep: list[Quotation]) -> None:
    if not rec.thread_id:
        return
    keep_ids = {q.id for q in keep}
    for old in session.scalars(select(Quotation).where(Quotation.thread_id == rec.thread_id,
                                                       Quotation.status.in_(_OPEN))):
        if old.id not in keep_ids:
            transition(session, old, QuotationStatus.SUPERSEDED, actor="agent",
                       reason=f"a newer calculation was made for the same thread from {rec.reference}")


def _table_section(session: Session, settings: Settings, llm: LLMClient, decision, docs) -> list[str]:
    """What the tables and totals in this email's documents confirm without any rate (calc_confirm, table_totals)."""
    from .calc_confirm import TABLE_TYPES, confirm_from_documents, confirm_lines
    from .doc_verify import extract_all
    from .table_totals import confirm_table_totals
    readable = [d for d in docs if d.readable]
    if not readable:
        return []
    items = confirm_table_totals(readable)                      # every total, from the table layout itself
    candidates = [d for i, d in enumerate(docs, start=1)
                  if (t := decision.doc_types.get(i)) is not None and t.value in TABLE_TYPES]
    tried = True
    if candidates:
        try:
            data = extract_all(session, llm, settings, candidates)
            items += confirm_from_documents(data, {d.filename: d.full_text() for d in candidates})
        except (ClaudeRefused, ClaudeOutputInvalid):
            tried = bool(items)
    return confirm_lines(items, tried=tried)


_AIR_DOCS = {"HAWB", "MAWB"}
_SEA_DOCS = {"BILL_OF_LADING_HOUSE", "BILL_OF_LADING_MASTER"}


def transport_hint(session: Session, rec, decision) -> str:
    """AIR or SEA from the types of the shipment's documents on file (this email and its thread): an air waybill means
    air, a bill of lading means sea. Only the TYPES are used, never their contents. Both or neither: ''."""
    kinds = {t.value for t in decision.doc_types.values()}
    if rec.thread_id:
        from sqlalchemy import select
        from ..models.tables import Attachment, Document, EmailRecord
        kinds |= set(session.scalars(
            select(Document.doc_type).join(Attachment, Attachment.id == Document.attachment_id)
            .join(EmailRecord, EmailRecord.id == Attachment.email_id).where(EmailRecord.thread_id == rec.thread_id)).all())
    air, sea = bool(kinds & _AIR_DOCS), bool(kinds & _SEA_DOCS)
    return "AIR" if air and not sea else ("SEA" if sea and not air else "")


def run_cost(session: Session, settings: Settings, llm: LLMClient, result, decision, docs, reply_fn,
             today: Optional[dt.date] = None, defer: bool = False) -> CostOutcome:
    """result is the IngestResult; reply_fn(body_text, kind) sends the reply to the sender and returns SendResult.
    defer=True: the email also asks for something else that owns the reply and the email's status. reply_fn then only
    receives the text (it must not send), and the email's use case and status are left to the caller."""
    rec, parsed = result.record, result.parsed

    def finish(reason: str) -> None:
        if not defer:
            transition(session, rec, EmailStatus.PROCESSED, actor="agent", reason=reason)

    if not defer:
        rec.use_case = UseCase.COST
        transition(session, rec, EmailStatus.CLASSIFIED, actor="agent",
                   reason=f"COST {decision.confidence:.2f} route=MODULE")
    messages = gather_thread(session, settings, rec, parsed, docs)
    today = today or dt.datetime.now(dt.timezone.utc).date()
    try:
        inp = extract_costs(llm, session, settings, messages, today)
    except (ClaudeRefused, ClaudeOutputInvalid):
        sent = reply_fn(cost_unreadable_text(), "cost_unreadable_notice")
        finish("cost request could not be read; sender told")
        return CostOutcome(sent.outcome, "the request could not be read reliably", [])
    asked_cost = decision.scores.get(Intent.COST, 0.0) >= settings.omni_min_confidence
    if defer and not inp.rates:
        # run-all mode: no rates in this thread. Say nothing, unless the email seems to ask for a cost.
        if not asked_cost:
            return CostOutcome(None, "no rates found", [], nothing=True)
        reply_fn("I found no rates in this email, its attachments or the earlier messages in this thread, so I calculated "
                 f"nothing.\n\n{SIGNATURE}\n", "cost_no_rates")
        return CostOutcome(None, "no rates found", [], suggest=[("RATES", "")], nothing=True)
    inp.type_hint = transport_hint(session, rec, decision)
    inp.default_currency = settings.default_currency
    refs = list(decision.references)
    used_memory: list[str] = []
    have = {f.name for f in inp.facts}
    for name, (value, where) in recall(session, refs).items():
        fact_name = ENGINE_FACT[name]
        if fact_name not in have:
            inp.facts.append(Fact(fact_name, value, 1, 1, f"an earlier email on this shipment ({where})"))
            used_memory.append(f"{name.replace('_', ' ').lower()} {value} ({where})")
    calc = calculate(inp)
    if used_memory:
        calc.flags.append(Flag("INFO", "I used what you told me earlier about this shipment: " + "; ".join(used_memory) + "."))
    suggest: list = []
    for sc in calc.scenarios:
        kept = []
        for q in sc.questions:
            key = _question_key(q)
            if key and asked_before(session, rec.thread_id, key):
                sc.flags.append(Flag("ASSUMPTION", "I asked about this earlier in this thread, so I do not ask again: " +
                                     {"TERMS": "EXW or FOB is still not stated, so every charge listed is added, origin charges included.",
                                      "TRANSPORT": "air or sea is still not stated.",
                                      "LOAD_TYPE": "full or shared container is still not stated."}[key]))
                continue
            kept.append(q)
            if key:
                suggest.append((key, ""))
                mark_asked(session, rec.thread_id, key)
        sc.questions = kept
        for m in sc.missing_facts:
            suggest.append(("FACT", m))
    problems = verify(calc)
    if problems:
        write_audit(session, actor="agent", object_type="EmailRecord", object_id=rec.id, action="cost_check_failed",
                    detail="; ".join(problems)[:1500])
        sent = reply_fn(cost_check_failed_text(problems), "cost_check_failed_notice")
        finish("second calculation disagreed; sender told")
        return CostOutcome(sent.outcome, "second calculation disagreed", [])
    quotations = _persist(session, rec, calc, messages, inp.rates)
    _remember_from(session, calc, refs, rec)
    sent = reply_fn(cost_text(calc, _table_section(session, settings, llm, decision, docs)), "cost_calculation")
    for q, sc in zip(quotations, calc.scenarios):
        target = QuotationStatus.CALCULATED if sc.state == "FULL" else QuotationStatus.AWAITING_MISSING_INFO
        transition(session, q, target, actor="agent",
                   reason=f"{sc.state.lower()} calculation; reply {sent.outcome}; no approval step")
        if target is QuotationStatus.AWAITING_MISSING_INFO:
            schedule_reminders(session, settings, kind="MISSING_INFO", ref_type="Quotation", ref_id=q.id,
                               to_address=rec.sender or "")
    _supersede_older(session, rec, quotations)
    finish(f"cost calculation {calc.state}; reply {sent.outcome}")
    return CostOutcome(sent.outcome, f"cost calculation {calc.state}: {', '.join(q.reference_code for q in quotations)}",
                       [q.reference_code for q in quotations], suggest=suggest)
