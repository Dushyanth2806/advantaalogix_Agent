"""HSN check with the official ICEGATE text (Phase 10). Every line is reported, whatever the result (owner decision
2026-12-05, replacing the skill's "reply only if every line matches").

Claude copies the official wording and compares it with the description. Python validates the code format,
guards every copied value against the page text, limits what may be called MATCH, and writes the report.
A line is MATCH only when the official ICEGATE text was read live; otherwise it is NOT CONFIRMED."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from sqlalchemy.orm import Session

from ..agents.web_reader import judge_line, read_official
from ..core import identifiers
from ..core.exceptions import ClaudeOutputInvalid, ClaudeRefused
from ..core.llm import LLMClient
from ..core.settings import Settings
from ..documents.types import Page
from ..schemas.hsn import OfficialItem
from .browser import BLOCKED, OK, PageFetcher, PageResult
from .docdata import DocData
from .guard import check_value

ICEGATE_URL = "https://www.icegate.gov.in/Webappl/Trade-Guide-on-Imports"
NOT_CONFIRMED = "NOT CONFIRMED"
RESULTS = ("MATCH", "PARTIAL", "MISMATCH")
DISCLAIMER = ("This is a documentary check of the description against the tariff heading. The final classification, "
              "duty and any compliance requirement must be confirmed by the customs broker before filing.")


@dataclass
class HsnLine:
    filename: str
    line_no: str
    description: str
    hsn: str
    also_in: tuple = ()              # other files that carry the same code and description (reported once, not twice)


def _priced(row: dict) -> bool:
    return bool((row.get("amount") or "").strip() or (row.get("unit_price") or "").strip())


def collect_lines(data: list[DocData]) -> list[HsnLine]:
    """Every goods line that carries an HSN, plus blank-HSN lines of an invoice (so a missing code is reported).
    A row with no code and no price, in a file whose other rows are priced or coded, is a packing row (packing lists
    carry no tariff code), so it is not reported as missing. The same code and description in two files is one line."""
    out: list[HsnLine] = []
    seen: dict[tuple, int] = {}
    for d in data:
        rows = d.line_items
        relevant = any((r.get("hsn") or "").strip() for r in rows) or d.doc_type == "COMMERCIAL_INVOICE"
        if not relevant:
            continue
        has_priced = any(_priced(r) for r in rows)
        for i, r in enumerate(rows, start=1):
            desc, hsn = (r.get("description") or "").strip(), (r.get("hsn") or "").strip()
            if not desc and not hsn:
                continue
            if not hsn and has_priced and not _priced(r):
                continue                                   # a packing row, not an invoice line
            key = (hsn.upper(), " ".join(desc.split()).casefold())
            if hsn and key in seen and d.filename != out[seen[key]].filename and d.filename not in out[seen[key]].also_in:
                prior = out[seen[key]]
                out[seen[key]] = HsnLine(prior.filename, prior.line_no, prior.description, prior.hsn,
                                         prior.also_in + (d.filename,))
                continue
            seen.setdefault(key, len(out))
            out.append(HsnLine(d.filename, (r.get("line_no") or str(i)).strip(), desc, hsn))
    return out


def _judged(memo: dict, llm, session, description: str, code: str, item):
    """The same description against the same code is judged once per email (many lines repeat it)."""
    key = (code, " ".join((description or "").split()).casefold())
    if key not in memo:
        memo[key] = judge_line(llm, session, description, code, item)
    return memo[key]


def _numbers_ok(reason: str, allowed_text: str) -> bool:
    """A figure of 3+ digits in Claude's reason must be on the description or the official text."""
    tokens = {m.group(0) for m in re.finditer(r"\d{3,}", allowed_text)}
    return not _bad_figures(reason, tokens)


def _bad_figures(reason: str, tokens: set[str]) -> list[str]:
    """Figures of 3+ digits in the reason that are neither a number on the page or description nor the start of one
    (a 4-digit heading or 6-digit subheading is the start of the 8-digit code)."""
    return [m.group(0) for m in re.finditer(r"\d{3,}", reason)
            if not any(t.startswith(m.group(0)) for t in tokens)]


@dataclass
class _Official:
    state: str                       # OK, NOT_RUN, BLOCKED, FAILED, NOT_FOUND
    item: Optional[OfficialItem] = None
    when: str = ""
    why: str = ""
    page_text: str = ""              # the page text, used only to check figures; never logged or stored


def _lookup(session, settings, llm, fetcher, code: str) -> _Official:
    if not settings.icegate_enabled or fetcher is None:
        return _Official("NOT_RUN", why="live ICEGATE look-up is switched off")
    page: PageResult = fetcher.lookup(ICEGATE_URL, code)
    if page.outcome == BLOCKED:
        return _Official("BLOCKED", why=page.reason)
    if page.outcome != OK:
        return _Official("FAILED", why=f"the ICEGATE page could not be read after {page.attempts} tries ({page.reason})")
    when = page.retrieved_at.strftime("%d-%b-%Y %H:%M UTC") if page.retrieved_at else ""
    try:
        item = read_official(llm, session, settings, code, page.text)
    except (ClaudeRefused, ClaudeOutputInvalid):
        return _Official("FAILED", when=when, why="the ICEGATE page loaded but could not be read reliably")
    pages = [Page("icegate", 1, page.text, "text_layer")]
    clean = item.model_copy()
    for name in ("heading_text", "subheading_text", "item_text"):
        v = getattr(item, name).strip()
        setattr(clean, name, v if v and check_value(v, pages).ok else "")
    clean.duty_lines = [" ".join(x.split()) for x in item.duty_lines if x.strip() and check_value(x, pages).ok]
    if not item.found or not (clean.heading_text or clean.subheading_text or clean.item_text):
        return _Official("NOT_FOUND", when=when, why="ICEGATE showed no tariff text for this code")
    return _Official("OK", clean, when, page_text=page.text)


lookup_official = _lookup          # one ICEGATE look-up for one code (also used to describe the codes a sender asks about)


def run_hsn(session: Optional[Session], settings: Settings, llm: LLMClient, fetcher: Optional[PageFetcher],
            data: list[DocData]) -> Optional[list[str]]:
    lines = collect_lines(data)
    if not lines:
        return None
    docs = ", ".join(sorted({f for ln in lines for f in (ln.filename, *ln.also_in)}))
    out = [f"HSN check of the goods lines in {docs}: {len(lines)} line(s) checked."]
    cache: dict[str, _Official] = {}
    judged: dict[tuple, object] = {}
    counts = {"MATCH": 0, "PARTIAL": 0, "MISMATCH": 0, "MISSING": 0, NOT_CONFIRMED: 0}
    actions: dict[str, list[str]] = {}               # what to do -> the lines it applies to
    looked_up = 0
    for ln in lines:
        where = ln.filename + ("".join(f" and {f}" for f in ln.also_in))
        out += ["", f"Line {ln.line_no} (in {where}): {ln.description or 'no description written'}",
                f"Declared HSN: {ln.hsn or 'Not found'}"]
        check = identifiers.check_hsn(ln.hsn)
        if not check.valid:
            counts["MISSING"] += 1
            out += ["Official heading text: not looked up",
                    "Result: MISSING", f"Reason: {'No HSN code is written on this line.' if not ln.hsn else 'The code is not valid: ' + check.reason + '.'}"]
            actions.setdefault(f"the supplier must give a valid HSN code.", []).append(ln.line_no)
            continue
        code = check.value
        if code not in cache:
            if looked_up >= settings.icegate_max_codes:
                cache[code] = _Official("NOT_RUN", why=f"only the first {settings.icegate_max_codes} different codes are looked up in one email")
            else:
                cache[code] = _lookup(session, settings, llm, fetcher, code)
                looked_up += cache[code].state != "NOT_RUN"
        off = cache[code]
        if off.state != "OK":
            counts[NOT_CONFIRMED] += 1
            msg = {"NOT_FOUND": "The declared code could not be confirmed on ICEGATE. I have not guessed a replacement."}.get(
                off.state, f"I could not read the official text from ICEGATE: {off.why}.")
            out += [f"Official heading text: Not available (source: ICEGATE, {ICEGATE_URL})", f"Result: {NOT_CONFIRMED}",
                    f"Reason: {msg} The code is not confirmed. Format check only: {', '.join(check.notes) or 'the code has 8 digits'}."]
            actions.setdefault(f"the customs broker must confirm code {code} on ICEGATE.", []).append(ln.line_no)
            continue
        item = off.item
        official = " | ".join(x for x in (item.heading_text, item.subheading_text, item.item_text) if x)
        out.append(f"Official heading text (source: ICEGATE / CBIC, read {off.when}): {official}")
        if not ln.description:
            counts[NOT_CONFIRMED] += 1
            out += [f"Result: {NOT_CONFIRMED}", "Reason: The line has no description, so it cannot be compared with the tariff text."]
            actions.setdefault(f"the supplier must give a description of the goods.", []).append(ln.line_no)
            continue
        try:
            j = _judged(judged, llm, session, ln.description, code, item)
        except (ClaudeRefused, ClaudeOutputInvalid):
            counts[NOT_CONFIRMED] += 1
            out += [f"Result: {NOT_CONFIRMED}", "Reason: I could not compare the description with the tariff text reliably."]
            actions.setdefault(f"the customs broker must check the description against code {code}.", []).append(ln.line_no)
            continue
        result = j.result.strip().upper()
        reason = j.reason.strip()
        allowed = ln.description + " " + official + " " + code + " " + off.page_text
        if result not in RESULTS:
            result, reason = "PARTIAL", "The comparison did not give a clear result, so the code is not confirmed."
        elif not reason or not _numbers_ok(reason, allowed):
            bad = _bad_figures(reason, {m.group(0) for m in re.finditer(r"\d{3,}", allowed)}) if reason else []
            reason = ("The comparison text contained a figure (" + ", ".join(bad) + ") that is not in the description or the "
                      "official text, so it is withheld." if bad else "No reason was given, so none is shown.")
            result = "PARTIAL" if result == "MATCH" else result
        counts[result] += 1
        out += [f"Result: {result}", f"Reason: {reason}"]
        alts = []
        for a in j.alternatives[:2]:
            c = identifiers.check_hsn(a.code)
            if c.valid and c.value != code and a.reason.strip() and _numbers_ok(a.reason, allowed):
                alts.append(f"{c.value} ({a.reason.strip()})")
        if alts:
            out.append("Alternative codes to consider (for the broker to check, not official): " + "; ".join(alts))
        if item.duty_lines:
            out.append("Duty shown by ICEGATE (as in its table: unit, rate of duty, import policy): " + "; ".join(item.duty_lines))
        if result != "MATCH":
            actions.setdefault(f"the supplier or customs broker must confirm code {code} ({result}).", []).append(ln.line_no)
    out += ["", "Summary: " + ", ".join(f"{n} {k}" for k, n in counts.items() if n) + ".",
            "A line is confirmed only if it is MATCH. PARTIAL, MISMATCH, MISSING and NOT CONFIRMED mean the declared code is not confirmed."]
    if actions:
        out += ["", "What needs confirming:"] + [
            f"- {'Line' if len(set(nums)) == 1 else 'Lines'} {', '.join(dict.fromkeys(nums))}: {text}" for text, nums in actions.items()]
    out += ["", DISCLAIMER]
    return out


@dataclass
class HsnResult:
    """One declared HSN code checked against ICEGATE: INVALID (not a valid code), MATCH, PARTIAL, MISMATCH or
    NOT_CONFIRMED (the check could not be completed; reason says why). Lines with no code are not part of this."""
    line: HsnLine
    result: str
    reason: str
    official: str = ""


def hsn_candidates(data: list[DocData]) -> list[HsnLine]:
    """The invoice lines that carry an HSN code, and a code written once for a whole invoice (with its goods
    description). Documents with no HSN code give nothing: then there is nothing to check."""
    lines = [ln for ln in collect_lines(data) if ln.hsn]
    for d in data:
        if d.doc_type == "COMMERCIAL_INVOICE" and not any((r.get("hsn") or "").strip() for r in d.line_items):
            code = d.first("HSN_CODE")
            if code is not None and not code.uncertain:
                desc = d.first("GOODS_DESCRIPTION")
                lines.append(HsnLine(d.filename, "-", desc.value if desc else "", code.value))
    return lines


def evaluate_hsn(session: Optional[Session], settings: Settings, llm: LLMClient, fetcher: Optional[PageFetcher],
                 data: list[DocData]) -> list[HsnResult]:
    """Check each declared code and its description against the ICEGATE tariff text. Same look-up, same figure guard and
    same judgement as run_hsn, but returned as data so the report can show only what is wrong."""
    out: list[HsnResult] = []
    cache: dict[str, _Official] = {}
    judged: dict[tuple, object] = {}
    looked_up = 0
    for ln in hsn_candidates(data):
        check = identifiers.check_hsn(ln.hsn)
        if not check.valid:
            out.append(HsnResult(ln, "INVALID", check.reason))
            continue
        code = check.value
        if code not in cache:
            if looked_up >= settings.icegate_max_codes:
                cache[code] = _Official("NOT_RUN", why=f"only the first {settings.icegate_max_codes} different codes are looked up in one email")
            else:
                cache[code] = _lookup(session, settings, llm, fetcher, code)
                looked_up += cache[code].state != "NOT_RUN"
        off = cache[code]
        if off.state != "OK":
            why = "ICEGATE showed no tariff text for this code" if off.state == "NOT_FOUND" else off.why
            out.append(HsnResult(ln, NOT_CONFIRMED, why))
            continue
        item = off.item
        official = " | ".join(x for x in (item.heading_text, item.subheading_text, item.item_text) if x)
        if not ln.description:
            out.append(HsnResult(ln, NOT_CONFIRMED, "the line has no description to compare with the tariff text", official))
            continue
        try:
            j = _judged(judged, llm, session, ln.description, code, item)
        except (ClaudeRefused, ClaudeOutputInvalid):
            out.append(HsnResult(ln, NOT_CONFIRMED, "the description could not be compared with the tariff text reliably", official))
            continue
        result, reason = j.result.strip().upper(), j.reason.strip()
        allowed = ln.description + " " + official + " " + code + " " + off.page_text
        if result not in RESULTS:
            result, reason = "PARTIAL", "the comparison did not give a clear result, so the code is not confirmed"
        elif not reason or not _numbers_ok(reason, allowed):
            result = "PARTIAL" if result == "MATCH" else result
            reason = "the reason given contained a figure that is not in the description or the tariff text, so it is withheld"
        out.append(HsnResult(ln, result, reason, official))
    return out
