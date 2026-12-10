"""Build the verification report in the fixed order, in plain English, as text and as HTML.

Order: VERDICT, WHAT I CHECKED, ERRORS THAT MUST BE FIXED, POINTS TO CONFIRM, SMALL CORRECTIONS, DOCUMENTS STILL
NEEDED, TICK-OFF LIST, WHAT HAPPENS NEXT, then the case reference (last line before the sign-off).
Every number comes from the data (exact values and working); the wording around it is fixed templates.
Anything copied from a document is escaped in HTML (documents are untrusted).
"""
from __future__ import annotations

import html
from dataclasses import dataclass, field
from typing import Optional

from ..models.enums import Rating, Severity
from .cases import HistoryItem
from .findings import NORMAL_LABEL, Diff, Finding, Observation, field_phrase
from .replies import SIGNATURE
from .rules import Rules
from .verification import Verification

OPEN_LABEL = "Cannot be decided from the documents - please confirm"
_DATE_FIELDS = ("INVOICE_DATE", "PO_DATE", "EXECUTED_DATE", "AWB_DATE", "ISSUE_DATE", "POLICY_DATE", "VALUE_DATE",
                "SHIPMENT_DATE", "ON_BOARD_DATE")


@dataclass
class Block:
    heading: str
    lines: list[str] = field(default_factory=list)
    table: list[tuple[str, str, str]] = field(default_factory=list)      # (document, where, value as written)


@dataclass
class Section:
    title: str
    blocks: list[Block] = field(default_factory=list)
    paragraphs: list[str] = field(default_factory=list)


@dataclass
class Report:
    verdict: str
    sections: list[Section]
    case_ref: str
    version: int


def _plural(n: int, one: str, many: Optional[str] = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def _human(name: str) -> str:
    return field_phrase(name)


def _where(rules: Rules, o: Observation) -> str:
    return f"page {o.page}, {_human(o.field)}"


def _side_by_side(rules: Rules, f: Finding) -> list[tuple[str, str, str]]:
    return [(rules.label(o.doc_type) + (f" ({o.filename})" if o.filename else ""), _where(rules, o), o.value)
            for o in f.observations]


def _classify(v: Verification):
    errors = [f for f in v.findings if f.is_error and f.severity is not Severity.MINOR]
    minor = [f for f in v.findings if f.is_error and f.severity is Severity.MINOR]
    confirm = [f for f in v.findings if f.is_normal or f.is_open_question]
    return errors, minor, confirm


def _verdict(v: Verification, diff: Optional[Diff]) -> str:
    errors, minor, confirm = _classify(v)
    needed = len(v.needed) + len(v.unreadable)
    tail = (f"{_plural(len(confirm), 'point')} to confirm, {_plural(len(minor), 'small correction')}, "
            f"{_plural(needed, 'document')} still needed")
    if diff is not None:
        open_errors = [f for f in diff.still_open if f.severity is not Severity.MINOR]
        base = (f"{len(diff.fixed)} of {_plural(diff.earlier_count, 'earlier error')} fixed, {len(diff.still_open)} still open, "
                f"{_plural(len(diff.new), 'new problem')} found.")
        return base + f" {tail[0].upper() + tail[1:]}."
    if errors:
        return f"Needs correction: {_plural(len(errors), 'error')} to fix, {tail}."
    if minor or confirm or needed:
        return f"No serious errors found. {tail[0].upper() + tail[1:]}."
    return "No errors found. Every check passed on the documents received."


def _doc_line(rules: Rules, d) -> str:
    date = next((f"{f.value}" for n in _DATE_FIELDS for f in d.all(n)), None)
    number = f" {d.doc_key}" if d.doc_key else ""
    also = f", also contains: {', '.join(rules.label(t) for t in d.includes)}" if d.includes else ""
    return (f"{rules.label(d.doc_type).capitalize()}{number} (file {d.filename}){also}, "
            f"{'dated ' + date if date else 'date not found'}, version {d.version_no}")


def _error_block(rules: Rules, n: int, f: Finding, prefix: str, earlier: Optional[Finding] = None) -> Block:
    b = Block(f"{prefix} {n} - {f.title}.")
    if f.observations:
        where = "; ".join(dict.fromkeys(f"{rules.label(o.doc_type)}, {_where(rules, o)}" for o in f.observations))
        b.lines.append(f"Where: {where}.")
        b.table = _side_by_side(rules, f)
    if f.differences:
        b.lines.append("Exact differences: " + "; ".join(f.differences) + ".")
    for w in f.working:
        b.lines.append(f"Working: {w}")
    if earlier is not None and [o.value for o in earlier.observations] != [o.value for o in f.observations]:
        b.lines.append("Earlier version said: " + "; ".join(f"{rules.label(o.doc_type)}: {o.value}" for o in earlier.observations))
    if f.why:
        b.lines.append(f"Why it matters: {f.why}.")
    action = f.action
    if f.fix_to:
        action += (f" The {f.fix_source} says: {f.fix_to}" if f.fix_source else f" The text should read: {f.fix_to}")
    if action:
        b.lines.append(f"What to do: {action.strip()}")
    return b


def _confirm_block(rules: Rules, n: int, f: Finding) -> Block:
    b = Block(f"POINT {n} - {f.title}.")
    b.lines.append(NORMAL_LABEL + "." if f.is_normal else OPEN_LABEL + ".")
    if f.observations:
        b.table = _side_by_side(rules, f)
    for w in f.working:
        b.lines.append(f"Working: {w}")
    if f.normal_reason:
        b.lines.append(("Usual reason: " if f.is_normal else "Why it cannot be decided: ") + f.normal_reason + ".")
    elif f.why:
        b.lines.append(f"Why it matters: {f.why}.")
    if f.action:
        b.lines.append(f"What to do: {f.action}")
    return b


def _small_lines(rules: Rules, f: Finding) -> list[str]:
    from .cases import norm_ref
    if f.observations and f.fix_to:
        o = next((x for x in f.observations if norm_ref(x.value) != norm_ref(f.fix_to)), f.observations[0])
        if f.fix_source:
            lines = [f"- {rules.label(o.doc_type).capitalize()}, page {o.page}, {_human(o.field)}: it says '{o.value}', "
                     f"but the {f.fix_source} says '{f.fix_to}'."]
        else:
            lines = [f"- {rules.label(o.doc_type).capitalize()}, page {o.page}, {_human(o.field)}: wrong text '{o.value}', correct text '{f.fix_to}'."]
    elif f.observations:
        lines = ["- " + f.title + ": " + "; ".join(f"{rules.label(o.doc_type)}, page {o.page}: '{o.value}'" for o in f.observations) + "."]
    else:
        lines = [f"- {f.title}. {f.action}".strip()]
    if f.differences and f.check == "SPELLING":
        lines = [f"- {rules.label(f.observations[0].doc_type).capitalize()}, page {f.observations[0].page}: {f.differences[0]}."]
    return lines + [f"    Working: {w}" for w in f.working]


def _tick_items(rules: Rules, f: Finding) -> list[str]:
    """One line for each document that has to change. When another document shows the right text, the documents
    that already say it are left out."""
    from .cases import norm_ref
    if f.check == "PAYMENT" or not f.corrects:                       # not a document to re-issue: someone must check
        return [f"{f.title} - to be checked and confirmed in writing - {f.action}"]
    should = ((f"the {f.fix_source} says '{f.fix_to}'" if f.fix_source else f"it should say '{f.fix_to}'")
              if f.fix_to else "it should be corrected or explained in writing")
    who_all = f.corrects
    if not f.observations:
        return [f"{f.title} - nothing is written there now - {should} - corrected by {who_all}"]
    targets = [o for o in f.observations if rules.issuer(o.doc_type) in who_all]
    targets = [o for o in targets if not f.fix_to or norm_ref(o.value) != norm_ref(f.fix_to)] or f.observations[:1]
    return [f"{rules.label(o.doc_type)} - page {o.page} - {_human(o.field)} - current text '{o.value}' - {should}"
            f" - corrected by {rules.issuer(o.doc_type)}" for o in targets]


def build_report(v: Verification, rules: Rules, case_ref: str, version: int,
                 history: Optional[list[HistoryItem]] = None, diff: Optional[Diff] = None, scoped: bool = False) -> Report:
    errors, minor, confirm = _classify(v)
    sections: list[Section] = []

    checked = Section("WHAT I CHECKED")
    checked.paragraphs = [f"- {_doc_line(rules, d)}" for d in v.docs]
    checked.paragraphs += [f"- Not compared: {_doc_line(rules, d)}. It is a {rules.label(d.doc_type)}, which belongs to a different "
                           f"request (for example a cost calculation), so it was not checked against the shipping documents."
                           for d in v.set_aside]
    if history and any(h.version_no > 1 or not h.current for h in history):
        checked.paragraphs.append("Version history:")
        checked.paragraphs += [f"- {rules.label(h.doc_type or 'OTHER')}{(' ' + h.doc_key) if h.doc_key else ''}: version "
                               f"{h.version_no} (file {h.filename or 'unknown'})" + ("" if h.current else ", replaced by a newer version")
                               for h in history]
    sections.append(checked)

    if diff is not None:
        fixed = Section("FIXED SINCE THE LAST CHECK")
        fixed.paragraphs = [f"- {f.title}. It was: " + "; ".join(f"{rules.label(o.doc_type)}: {o.value}" for o in f.observations)
                            if f.observations else f"- {f.title}." for f in diff.fixed] or ["Nothing was fixed yet."]
        sections.append(fixed)
        still = Section("STILL OPEN")
        still.blocks = [_error_block(rules, i, f, "OPEN", diff.earlier.get(f.key)) for i, f in enumerate(
            sorted(diff.still_open, key=lambda x: x.severity.value), 1) if f.severity is not Severity.MINOR]
        if not still.blocks:
            still.paragraphs = ["Nothing serious is still open."]
        sections.append(still)
        new = Section("NEW PROBLEMS FOUND")
        new.blocks = [_error_block(rules, i, f, "NEW", None) for i, f in enumerate(diff.new, 1) if f.severity is not Severity.MINOR]
        if not new.blocks:
            new.paragraphs = ["No new problems."]
        sections.append(new)
    else:
        err = Section("ERRORS THAT MUST BE FIXED")
        err.blocks = [_error_block(rules, i, f, "ERROR") for i, f in enumerate(errors, 1)]
        if not err.blocks:
            err.paragraphs = ["None."]
        sections.append(err)

    pts = Section("POINTS TO CONFIRM (usually normal, but please check)")
    pts.blocks = [_confirm_block(rules, i, f) for i, f in enumerate(confirm, 1)]
    if not pts.blocks:
        pts.paragraphs = ["None."]
    sections.append(pts)

    small = Section("SMALL CORRECTIONS (spelling, formatting)")
    small.paragraphs = [line for f in minor for line in _small_lines(rules, f)] or ["None."]
    sections.append(small)

    still_needed = Section("DOCUMENTS STILL NEEDED")
    still_needed.paragraphs = [f"- {n.label.capitalize()}: {n.reason}." for n in v.needed]
    still_needed.paragraphs += [f"- A clearer copy of {name}: {why}." for name, why in v.unreadable]
    if not still_needed.paragraphs:
        still_needed.paragraphs = ["None."]
    sections.append(still_needed)
    if v.unable:
        unable = Section("VALUES I COULD NOT VERIFY (read from a scan or photo)")
        unable.paragraphs = [f"- {name}: {why}." for name, why in v.unable]
        unable.paragraphs.append("A clearer or text-based copy of these documents would let me check them.")
        sections.append(unable)

    fixes = [f for f in (diff.still_open + diff.new if diff is not None else errors + minor) if f.is_error]
    if fixes:
        ticks = Section("TICK-OFF LIST (one line per correction)")
        lines = [line for f in fixes for line in _tick_items(rules, f)]
        ticks.paragraphs = [f"{i}. [ ] {line}" for i, line in enumerate(lines, 1)]
        sections.append(ticks)

    nxt = Section("WHAT HAPPENS NEXT")
    if (fixes or v.needed or v.unreadable) and scoped:
        nxt.paragraphs = ["Send the corrected or missing documents in a new email. I will check the documents in that email."]
    elif fixes or v.needed or v.unreadable:
        nxt.paragraphs = ["Send the corrected or missing documents as a reply to this email. I will compare them with the "
                          "earlier versions and tell you what is fixed and what is still open."]
    else:
        nxt.paragraphs = ["Nothing more is needed. If you send corrected or additional documents as a reply to this email, "
                          "I will check them again."]
    sections.append(nxt)
    return Report(_verdict(v, diff), sections, case_ref, version)


# ---------------- rendering ----------------
def _table_text(rows: list[tuple[str, str, str]]) -> list[str]:
    return [f"  - {doc}: \"{value}\"" for doc, where, value in rows]


def render_text(r: Report) -> str:
    out = [f"VERDICT: {r.verdict}", ""]
    for s in r.sections:
        out += [s.title, ""]
        for b in s.blocks:
            out.append(b.heading)
            out += _table_text(b.table)
            out += [f"  {line}" for line in b.lines]
            out.append("")
        out += s.paragraphs
        if s.paragraphs:
            out.append("")
    out += [f"Case reference: {r.case_ref}. Version {r.version}.", "", SIGNATURE]
    return "\n".join(out).rstrip() + "\n"


def render_html(r: Report) -> str:
    e = html.escape
    parts = ["<html><body style=\"font-family:Arial,sans-serif;font-size:14px\">",
             f"<p><b>VERDICT:</b> {e(r.verdict)}</p>"]
    for s in r.sections:
        parts.append(f"<h3>{e(s.title)}</h3>")
        for b in s.blocks:
            parts.append(f"<p><b>{e(b.heading)}</b></p>")
            if b.table:
                parts.append("<table border=\"1\" cellpadding=\"4\" cellspacing=\"0\" style=\"border-collapse:collapse\">"
                             "<tr><th>Document</th><th>Where</th><th>As written</th></tr>")
                parts += [f"<tr><td>{e(d)}</td><td>{e(w)}</td><td>{e(v)}</td></tr>" for d, w, v in b.table]
                parts.append("</table>")
            if b.lines:
                parts.append("<ul>" + "".join(f"<li>{e(line)}</li>" for line in b.lines) + "</ul>")
        parts += [f"<p>{e(p)}</p>" for p in s.paragraphs]
    parts.append(f"<p>Case reference: {e(r.case_ref)}. Version {r.version}.</p>")
    parts.append("<p>" + e(SIGNATURE).replace("\n", "<br>") + "</p></body></html>")
    return "".join(parts)
