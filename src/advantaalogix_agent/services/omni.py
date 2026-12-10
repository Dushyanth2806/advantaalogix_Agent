"""Run every check on every email (owner decision 2026-12-08).

The subject and the body are read like a chat prompt. The agent no longer chooses one use case, asks "which one do you
need?" or assumes anything. It runs every module that has something to work on, and puts first what the subject and
body are mostly about (the classifier's confidence only decides the ORDER and whether a hinted request gets a
section; it never blocks a module that has input, such as attached documents).

- A module with nothing to work on (no rates, no tracking number, no question) is left out.
- Everything goes in ONE reply to the sender, in the same thread, with "Regards, AdvantaaLogix".
- What is missing is listed once under "WHAT TO WRITE NEXT TIME" with an example the sender can copy, and is recorded as
  a customer service request ("Missing information") on the thread.
- Each module runs separately: if one fails, its section says so and the others are still delivered."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.llm import LLMClient
from ..core.logger import get_logger
from ..core.settings import Settings
from ..documents.types import DocumentText
from ..gmail.sender import send_reply
from ..gmail.types import SendResult
from ..models.enums import EmailStatus, ServiceRequestStatus, UseCase
from ..models.status import transition
from ..models.tables import ServiceRequest
from ..schemas.classification import DocType, Intent
from .audit import write_audit
from .browser import make_fetcher
from .cases import link_references, new_case, register_document
from .clearance_flow import run_clearance
from .cost_flow import _table_section, run_cost
from .doc_verify import extract_all, references_from, verify_case
from .live_checks import add_sections, live_sections
from .memory import asked_before, mark_asked, remember
from .price_list_checks import price_list_result
from .reminders import schedule_reminders
from .replies import SIGNATURE, case_conflict_text
from .checkpoints import qualifies, reply_for_documents
from .draft_check import draft_section
from .rules import load_rules
from .sales_flow import run_sales
from .service_flow import run_service
from .short_reply import _first_name, build_short_reply
from .suggest import suggestion_block
from .track_flow import run_track

log = get_logger("advantaalogix.omni")

_NOT_VERIFIABLE = {DocType.OTHER, DocType.CATALOGUE, DocType.PRICE_LIST, DocType.BANK_STATEMENT, DocType.RATE_QUOTATION, DocType.BOOKING_DETAILS}
_TITLES = {Intent.DOCUMENTS: "DOCUMENT CHECK", Intent.COST: "COST CALCULATION", Intent.SERVICE: "CUSTOMER REQUEST",
           Intent.SALES: "SALES ENQUIRY", Intent.TRACKING: "SHIPMENT TRACKING", Intent.CLEARANCE: "IMPORT CLEARANCE"}
_USE_CASE = {Intent.DOCUMENTS: UseCase.DOCUMENTS, Intent.COST: UseCase.COST, Intent.SERVICE: UseCase.SERVICE,
             Intent.SALES: UseCase.SALES, Intent.TRACKING: UseCase.TRACKING, Intent.CLEARANCE: UseCase.CLEARANCE}
_GREETING = re.compile(r"\A(?:Hi [^\n]*|Hello),\n\n")
_NOTHING_SENT = re.compile(r"^Nothing was sent to (?:the customer or to )?anyone else\.?\s*$", re.M)
_DOCUMENT_BASE = 0.4          # documents attached with no stronger hint still rank above silence


def _capture(bucket: list[str]):
    def fn(body_text, kind=None, *args, **kw):
        bucket.append(body_text)
        return SendResult("DEFERRED", None, "included in the combined reply")
    return fn


def _clean(text: str) -> str:
    """A module's reply as a section: no greeting, no signature, no repeated 'Nothing was sent' line."""
    text = (text or "").strip()
    head, sep, _ = text.rpartition(SIGNATURE)
    text = (head if sep else text).strip()
    text = _GREETING.sub("", text, count=1)
    return re.sub(r"\n{3,}", "\n\n", _NOTHING_SENT.sub("", text)).strip()


def _remember_from_documents(session: Session, data, refs: list[str], rec) -> None:
    """Terms and air/sea that the shipment's own documents show are kept for its reference numbers (owner 2026-12-08),
    so a later cost email about the same shipment does not have to be asked again."""
    source = f"the documents in {rec.reference}" if rec.reference else "documents sent earlier"
    terms, transport = set(), set()
    for d in data:
        for f in d.all("INCOTERMS"):
            terms |= set(re.findall(r"\b(EXW|FOB)\b", f.value.upper()))
        if d.doc_type in ("HAWB", "MAWB"):
            transport.add("air")
        elif d.doc_type in ("BILL_OF_LADING_HOUSE", "BILL_OF_LADING_MASTER"):
            transport.add("sea")
    if len(terms) == 1:
        remember(session, refs, "TERMS", next(iter(terms)), source, rec.thread_id)
    if len(transport) == 1:
        remember(session, refs, "TRANSPORT", next(iter(transport)), source, rec.thread_id)


def _points(n: int, what: str) -> str:
    return f"{n} {what} point{'' if n == 1 else 's'}"


def adjust_verdict(text: str, wrong: int, rounding: int) -> str:
    """The opening verdict of the document check must count the price list too (owner 2026-12-08), so it never says
    'no errors' above a price list section that lists errors."""
    if not (wrong or rounding):
        return text
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if line.startswith("Document verification result: "):        # never say VERIFIED above a price list that needs attention
            note = (f"The price list in this email has {_points(wrong, 'point')} to fix and "
                    f"{_points(rounding, 'rounding point')} to confirm (shown below).")
            if "VERIFIED - " in line and "PENDING" not in line:
                lines[i] = "Document verification result: PENDING REVIEW - the shipping documents passed, but the price list needs attention."
                lines.insert(i + 1, note + " The documents are not yet verified.")
            else:
                lines.insert(i + 1, note)
            return "\n".join(lines).replace(                    # the closing summary must not say everything is correct either
                "Everything is correct. There are no errors. No action is needed.",
                "The shipping documents passed, but the price list needs attention (see the price list checks in this email).")
        prefix = next((p for p in ("Check result: ", "VERDICT: ") if line.startswith(p)), None)
        if prefix is None:
            continue
        body = line[len(prefix):]
        if wrong:
            fix = f"{_points(wrong, 'price list')} to fix"
            if re.search(r"Needs correction: \d+ errors? to fix", body):
                body = re.sub(r"(Needs correction: \d+ errors? to fix)", lambda m: m.group(1) + " and " + fix, body, count=1)
            else:
                body = re.sub(r"No serious errors found\.|No errors found\.", f"Needs correction: {fix}.", body, count=1)
                if "Needs correction" not in body:
                    body = f"Needs correction: {fix}. " + body
        if rounding:
            body = body.rstrip() + f" {rounding} price list rounding difference{'' if rounding == 1 else 's'} to confirm."
        lines[i] = prefix + body
        break
    return "\n".join(lines)


def _documents_part(session: Session, settings: Settings, llm: LLMClient, result, decision, rows, docs) -> str:
    rec, parsed = result.record, result.parsed
    hints = {i: t.value for i, t in decision.doc_types.items()}
    data = extract_all(session, llm, settings, docs, hints)
    ref_pairs = references_from(data, decision.references)
    _remember_from_documents(session, data, [v for _, v in ref_pairs], rec)
    match = link_references(session, ref_pairs)
    if match.conflict:
        from ..models.tables import ShipmentCase
        refs = [session.get(ShipmentCase, i).reference_code for i in match.conflict_case_ids]
        return case_conflict_text(refs)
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
    checkpoint = reply_for_documents(session, settings, llm, outcome, data, docs, parsed, case.id)
    if checkpoint is not None:
        text = checkpoint
    elif settings.verification_reply_style == "short":
        text = build_short_reply(session, settings, llm, outcome, load_rules(), parsed.sender_name, sections,
                                 new_files=[a.filename for a in result.attachments if not a.skipped_reason])
    else:
        text = add_sections(outcome.text, outcome.html, sections)[0]
    try:                                       # the arithmetic in the tables of ANY attached file (price lists, quotes ...)
        tables = [ln for ln in _table_section(session, settings, llm, decision, docs)]
    except Exception as exc:                   # never lose the document check because of this extra
        log.warning("table checks failed (%s)", type(exc).__name__)
        tables = []
    try:                                       # price lists: subtotals, standard vs maximum price, HSN and GST
        price_lines, wrong, rounding = price_list_result([(Path(r.path), r.filename) for r in rows if r.path])
        tables += price_lines
        text = adjust_verdict(text, wrong, rounding)
    except Exception as exc:
        log.warning("price list checks failed (%s)", type(exc).__name__)
    if tables:
        head, sep, tail = text.rpartition("\n\nThis is a documentary check only")
        block = "\n".join(tables).strip()
        text = (head + "\n\n" + block + sep + tail) if sep else (text.rstrip() + "\n\n" + block + "\n")
    return text


def _plan(decision, rows, settings: Settings) -> list[Intent]:
    """Every module that has something to work on, most relevant first."""
    thr = settings.omni_min_confidence
    scores = dict(decision.scores)
    types = set(decision.doc_types.values())
    plan: list[Intent] = []
    if rows:                                  # every attached file is read and checked, whatever its type (owner 2026-12-08)
        plan.append(Intent.DOCUMENTS)
        scores.setdefault(Intent.DOCUMENTS, _DOCUMENT_BASE)
    if scores.get(Intent.COST, 0) >= thr or DocType.RATE_QUOTATION in types:
        plan.append(Intent.COST)
        scores.setdefault(Intent.COST, thr)
    for intent in (Intent.SERVICE, Intent.CLEARANCE, Intent.SALES, Intent.TRACKING):
        if scores.get(intent, 0) >= thr:
            plan.append(intent)
    if (Intent.TRACKING not in plan and decision.references and not rows
            and scores.get(Intent.TRACKING, 0) >= thr):
        plan.append(Intent.TRACKING)
    plan = list(dict.fromkeys(plan))
    return sorted(plan, key=lambda i: scores.get(i, 0.0), reverse=True)


def _record_missing_request(session: Session, settings: Settings, rec, items: list[tuple[str, str]]) -> None:
    """The missing information is itself a customer service request on the thread (updated, never duplicated)."""
    if not items or not rec.thread_id:
        return
    text = "Missing information the sender can supply: " + "; ".join(
        dict.fromkeys(detail or key.replace("_", " ").lower() for key, detail in items)) + "."
    sr = session.scalars(select(ServiceRequest).where(
        ServiceRequest.thread_id == rec.thread_id, ServiceRequest.category == "Missing information",
        ServiceRequest.status != ServiceRequestStatus.RESOLVED)).first()
    if sr is None:
        sr = ServiceRequest(category="Missing information", thread_id=rec.thread_id, assigned_to=rec.sender, summary=text)
        session.add(sr)
        session.flush()
        schedule_reminders(session, settings, kind="SERVICE_PENDING", ref_type="ServiceRequest", ref_id=sr.id,
                           to_address=rec.sender or "")
    else:
        sr.summary = text
    write_audit(session, actor="agent", object_type="ServiceRequest", object_id=sr.id, action="missing_information",
                detail=f"items={[k for k, _ in items]}")


def run_all(session: Session, gateway, settings: Settings, llm: LLMClient, result, decision, rows,
            docs: list[DocumentText]):
    from .workflow import CycleOutcome                      # imported here: workflow imports this module
    rec, parsed = result.record, result.parsed
    plan = _plan(decision, rows, settings)
    rec.use_case = _USE_CASE.get(plan[0], UseCase.UNKNOWN) if plan else UseCase.UNKNOWN
    transition(session, rec, EmailStatus.CLASSIFIED, actor="agent",
               reason=f"run all checks: {', '.join(i.value for i in plan) or 'none had input'}")
    sections: list[tuple[Intent, str]] = []
    suggest: list[tuple[str, str]] = []
    done: list[str] = []

    for intent in plan:
        bucket: list[str] = []
        capture = _capture(bucket)
        try:
            if intent is Intent.DOCUMENTS:
                bucket.append(_documents_part(session, settings, llm, result, decision, rows, docs))
            elif intent is Intent.COST:
                out = run_cost(session, settings, llm, result, decision, docs, capture, defer=True)
                suggest += out.suggest
            elif intent is Intent.SERVICE:
                run_service(session, settings, llm, result, decision, docs, capture, defer=True)
            elif intent is Intent.CLEARANCE:
                run_clearance(session, settings, llm, result, decision, docs, capture, defer=True)
            elif intent is Intent.SALES:
                run_sales(session, settings, llm, result, decision, docs, capture, defer=True)
            elif intent is Intent.TRACKING:
                run_track(session, settings, llm, make_fetcher(settings), result, decision, docs, capture, defer=True)
                if not bucket:
                    suggest.append(("TRACKING_NUMBER", ""))
        except Exception as exc:                            # one module failing must not lose the others
            log.warning("run-all: %s failed (%s)", intent.value, type(exc).__name__)
            bucket[:] = [f"I could not complete this part because something went wrong ({type(exc).__name__}). "
                         "Nothing was estimated."]
        if bucket:
            sections.append((intent, _clean(bucket[0])))
            done.append(intent.value)

    skipped = [(a.filename, a.skipped_reason) for a in result.attachments if a.skipped_reason]
    if not rows and decision.scores.get(Intent.DOCUMENTS, 0) >= settings.omni_min_confidence:
        suggest.append(("DOCUMENTS", ""))

    # what to write next time: each item once per thread
    shown: list[tuple[str, str]] = []
    for key, detail in suggest:
        mark = (key if key != "FACT" else "F" + hashlib.sha1(detail.encode("utf-8")).hexdigest()[:10])[:32]
        if key in ("TERMS", "TRANSPORT", "LOAD_TYPE"):          # already recorded when the question was first asked
            shown.append((key, detail))
        elif not asked_before(session, rec.thread_id, mark):
            mark_asked(session, rec.thread_id, mark)
            shown.append((key, detail))

    name = _first_name(parsed.sender_name)
    out = [f"Hi {name}," if name else "Hello,", ""]
    if sections:
        n = len([r for r in rows])
        out.append("I read your message" + (f" and {n} attached document{'s' if n != 1 else ''}" if n else "")
                   + ", and ran every check that had something to work on. What your message is mostly about is first.")
        for intent, body in sections:
            out += ["", _TITLES[intent], "", body]
    else:
        if rows:
            out.append("I read your message and the attached file(s) (" + ", ".join(r.filename for r in rows) +
                       "), but I found nothing in them that I could check or answer.")
        else:
            out.append("I read your message, but I found no attached document, rates, tracking number, question or "
                       "enquiry that I could work on.")
        if not shown:
            shown = [("DOCUMENTS", ""), ("RATES", ""), ("TRACKING_NUMBER", "")]
    if skipped:
        out += ["", "FILES I COULD NOT USE", ""] + [f"- {n}: {why}" for n, why in skipped]
    refs = list(decision.references)
    block = suggestion_block(shown, refs)
    if block:
        out += [""] + block
    out += ["", "Nothing was sent to anyone else.", "", SIGNATURE]
    text = "\n".join(out).rstrip() + "\n"

    _record_missing_request(session, settings, rec, shown)
    sent = send_reply(session, gateway, settings, to_address=rec.sender, original_subject=rec.subject or "", body_text=text,
                      thread_id=rec.thread_id, in_reply_to=parsed.message_id, references=parsed.references,
                      kind="combined_reply", email_id=rec.id)
    transition(session, rec, EmailStatus.PROCESSED, actor="agent",
               reason=f"run-all reply ({', '.join(done) or 'no section'}); {sent.outcome}")
    return CycleOutcome(rec.gmail_id, "new", "run all: " + (", ".join(done) or "nothing to work on"), rec.reference, sent.outcome)
