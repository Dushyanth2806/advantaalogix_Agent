"""The short verification reply (owner decision 2026-12-07): the real errors and the open questions, in plain
sentences. Nothing is hidden silently: counts of what was left out are stated.

Python finds, verifies and counts everything. Claude only words each verified finding as one sentence, and Python
rejects any sentence that contains a number, link or address that is not in that finding. A rejected or missing
sentence is replaced by a fixed one built from the finding itself, so the reply is always complete and correct."""
from __future__ import annotations

import re
from typing import Optional

from sqlalchemy.orm import Session

from ..agents.summary_writer import write_sentences
from ..core.exceptions import ClaudeOutputInvalid, ClaudeRefused, LLMError, TransientError
from ..core.llm import LLMClient
from ..core.logger import get_logger
from ..core.security import delimit_untrusted
from ..core.settings import Settings
from ..models.enums import Severity
from .findings import Finding
from .doc_summary import summary_lines
from .replies import SIGNATURE
from .report import _plural
from .rules import Rules

log = get_logger("advantaalogix.short_reply")

_NUMBER = re.compile(r"\d[\d.,/\-:]*\d|\d")
_FORBIDDEN = re.compile(r"https?://|www\.|@|[*#`]")
MAX_WORDS = 70


def _norm(text: str) -> str:
    return " ".join((text or "").split())


def _finding_text(f: Finding, rules: Rules) -> str:
    """Everything a sentence about this finding may legitimately contain."""
    parts = [f.title, f.why, f.normal_reason, f.fix_to or "", f.fix_source or "", *f.differences, *f.working]
    for o in f.observations:
        parts.append(f"{rules.label(o.doc_type)} {o.filename} {o.field} {o.value}")
    return _norm(" ".join(parts))


def sentence_ok(sentence: str, allowed: str) -> bool:
    s = _norm(sentence)
    if not s or len(s.split()) > MAX_WORDS or _FORBIDDEN.search(s):
        return False
    return all(tok.rstrip(".,-:/") in allowed for tok in _NUMBER.findall(s) if tok.rstrip(".,-:/"))


def fallback_sentence(f: Finding, rules: Rules) -> str:
    """Fixed wording built only from the finding."""
    values = "; ".join(dict.fromkeys(f"{rules.label(o.doc_type)}: {o.value}" for o in f.observations))
    return f"{f.title.rstrip('.')}." + (f" {values}." if values else "")


def _prompt(findings: list[Finding], rules: Rules) -> str:
    blocks = []
    for i, f in enumerate(findings, 1):
        lines = [f"FINDING {i}: {f.title}"]
        lines += [f"- {rules.label(o.doc_type)} ({o.filename}), {o.field.lower().replace('_', ' ')}: {o.value}" for o in f.observations]
        lines += [f"- difference: {d}" for d in f.differences]
        lines += [f"- working: {w}" for w in f.working]
        if f.normal_reason:
            lines.append(f"- usual reason: {f.normal_reason}")
        blocks.append("\n".join(lines))
    return delimit_untrusted("\n\n".join(blocks), "FINDINGS")


def _sentences(session: Optional[Session], settings: Settings, llm: Optional[LLMClient], findings: list[Finding],
               rules: Rules) -> list[str]:
    """One sentence per finding, in order: Claude's if it passed the guard, otherwise the fixed one."""
    fixed = [fallback_sentence(f, rules) for f in findings]
    if not findings or llm is None:
        return fixed
    try:
        written = write_sentences(llm, session, settings, _prompt(findings, rules))
    except (ClaudeOutputInvalid, ClaudeRefused, TransientError, LLMError) as exc:
        log.warning("short reply: Claude wording not used (%s)", type(exc).__name__)
        return fixed
    out = list(fixed)
    for item in written.issues:
        if 1 <= item.finding_id <= len(findings) and sentence_ok(item.sentence, _finding_text(findings[item.finding_id - 1], rules)):
            out[item.finding_id - 1] = _norm(item.sentence)
    return out


def _first_name(display: str) -> str:
    m = re.match(r"[^\W\d_]+", (display or "").strip())
    return m.group(0).capitalize() if m else ""


def _hsn_line(sections: Optional[list[str]]) -> str:
    for sec in sections or []:
        if sec.startswith("HSN check"):
            m = re.search(r"^Summary: (.*)\.$", sec, re.M)
            if m and ("MISMATCH" in m.group(1) or "MISSING" in m.group(1)):
                return f"HSN codes: {m.group(1)}. Please have the customs broker look at these before filing."
    return ""


def _verdict(outcome, errors, questions, normal, minor) -> str:
    """The opening verdict with counts that match what the reply shows (full report counts are not reused)."""
    if outcome.diff is not None:
        return outcome.report.verdict
    v = outcome.verification
    needed = len(v.needed) + len(v.unreadable)
    points = len(questions) + len(normal)
    parts = []
    if points:
        detail = f" ({len(questions)} shown below, {len(normal)} usually normal and left out)" if normal else ""
        parts.append(f"{_plural(points, 'point')} to confirm{detail}")
    if minor:
        parts.append(f"{_plural(len(minor), 'small correction')} (left out below)")
    parts.append(f"{_plural(needed, 'document')} still needed")
    if errors:
        return f"Needs correction: {_plural(len(errors), 'error')} to fix, " + ", ".join(parts) + "."
    if points or minor or needed:
        return "No serious errors found. " + ", ".join(parts)[0].upper() + ", ".join(parts)[1:] + "."
    return outcome.report.verdict


def build_short_reply(session: Optional[Session], settings: Settings, llm: Optional[LLMClient], outcome, rules: Rules,
                      sender_name: str = "", live_sections: Optional[list[str]] = None,
                      new_files: Optional[list[str]] = None) -> str:
    v, diff = outcome.verification, outcome.diff
    errors = [f for f in v.findings if f.is_error and f.severity is not Severity.MINOR]
    minor = [f for f in v.findings if f.is_error and f.severity is Severity.MINOR]
    questions = [f for f in v.findings if f.is_open_question]
    normal = [f for f in v.findings if f.is_normal]
    sentences = _sentences(session, settings, llm, errors + questions, rules)
    err_s, q_s = sentences[:len(errors)], sentences[len(errors):]

    name = _first_name(sender_name)
    result_lead = "Check result: "
    if diff is not None:
        result_lead += (f"This is check number {outcome.round_no} of the documents for shipment {outcome.report.case_ref}. "
                        f"Compared with the previous check: ")
    out = [f"Hi {name}," if name else "Hello,", "", "Thank you for sending the documents."]
    wider = bool(new_files) and len(v.docs) + len(v.set_aside) > len(new_files)       # earlier documents are included
    if wider:
        out += ["", "Received in this email: " + "; ".join(new_files) + "."]
    checked = ", ".join(f"{rules.label(d.doc_type)}{(' ' + d.doc_key) if d.doc_key else ''}" for d in v.docs)
    if checked:
        out += ["", ("Checked together with the earlier documents of this shipment: " if wider else "Documents checked: ")
                + checked + "."]
    for d in v.set_aside:
        out.append(f"Not compared: {rules.label(d.doc_type)} ({d.filename}), because it belongs to a different request, "
                   f"such as a cost calculation.")
    if settings.document_summary_enabled:
        said = summary_lines(session, settings, llm, v.docs, rules)
        if said:
            out += [""] + said
    out += ["", result_lead + _verdict(outcome, errors, questions, normal, minor)]
    if diff is not None and diff.fixed:
        out += ["", "Fixed since the last check: " + "; ".join(f.title.rstrip('.') for f in diff.fixed) + "."]
    if errors:
        out += ["", "What needs fixing:"]
        for i, (s, f) in enumerate(zip(err_s, errors), 1):
            out.append(f"{i}. {s}")
    if questions:
        out += ["", "What needs confirming:"]
        for s, f in zip(q_s, questions):
            out.append(f"- {s}")
    for n in v.needed:
        out.append(f"Still needed: {n.label}: {n.reason}.")
    for name_, why in v.unreadable:
        out.append(f"Could not read: {name_}: {why}.")
    if v.unable:
        out += ["", "I could not read these values clearly (a clearer copy would let me check them):"]
        out += [f"- {file}: {why}" for file, why in v.unable]
    hsn = _hsn_line(live_sections)
    if hsn:
        out += ["", hsn]
    left_out = []
    if minor:
        left_out.append(f"{len(minor)} small spelling or formatting correction{'s' if len(minor) != 1 else ''}")
    if normal:
        left_out.append(f"{len(normal)} point{'s' if len(normal) != 1 else ''} that {'are' if len(normal) != 1 else 'is'} usually normal")
    if left_out:
        out += ["", "Left out of this summary: " + " and ".join(left_out) + "."]
    out += ["", "This is a documentary check only. Please verify the figures against the originals before any customs "
                "or external use.", "", SIGNATURE]
    return "\n".join(out).rstrip() + "\n"
