"""The HSN codes written in the sender's attachments (and email text), for a question such as "give me the
description for all the HSN codes in this document".

Only codes that are written in the sender's own material are listed. No HSN description is given from memory: the
official description must come from an official source (not built yet), so the reply says so plainly.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from ..core.identifiers import check_hsn
from ..documents.types import DocumentText
from .hsn_check import ICEGATE_URL, _Official, lookup_official
from .price_list_checks import RawTable, _num, _roles, read_tables

MAX_NAMES = 3
_DESC_HEADER = re.compile(r"\b(?:description|product|item|particulars|goods|material)\b", re.I)
_LABELLED = re.compile(r"\b(?:hsn|sac)\b[^0-9\n]{0,25}((?:\d[\s.]?){4,8})", re.I)
_EIGHT = re.compile(r"(?<![\d,-])(?<!\d\.)\d{8}(?![\d,-])(?!\.\d)")


@dataclass
class HsnEntry:
    code: str
    names: list[str] = field(default_factory=list)      # product names from the document that use this code
    files: list[str] = field(default_factory=list)
    count: int = 0                                      # lines that carry this code


def _add(found: dict[str, HsnEntry], code: str, name: str, where: str) -> None:
    entry = found.setdefault(code, HsnEntry(code))
    entry.count += 1
    if name and name not in entry.names:
        entry.names.append(name)
    if where and where not in entry.files:
        entry.files.append(where)


def _from_tables(tables: list[RawTable], found: dict[str, HsnEntry], file: str) -> None:
    hsn_col: Optional[int] = None                               # kept across tables: later pages often have no header
    desc_col: Optional[int] = None
    width = 0
    for table in tables:
        for raw in table.rows:
            cells = [(c or "").strip() for c in raw]
            roles = _roles(cells)
            if "HSN" in roles:                                  # a header row
                hsn_col, width = roles["HSN"], len(cells)
                desc_col = next((i for i, c in enumerate(cells) if re.search(r'description|particulars', c, re.I)), None)
                if desc_col is None:
                    desc_col = next((i for i, c in enumerate(cells) if _DESC_HEADER.search(c)), None)
                continue
            if hsn_col is None or len(cells) != width:
                continue
            check = check_hsn(cells[hsn_col])
            if not check.valid:
                continue
            if desc_col is not None:
                name = cells[desc_col]
            else:
                name = next((c for c in reversed(cells) if c and _num(c) is None), "")
            _add(found, check.value, " ".join(name.split()), file)


def _from_text(text: str, found: dict[str, HsnEntry], file: str, bare_eight: bool) -> None:
    for m in _LABELLED.finditer(text):
        check = check_hsn(re.sub(r"\D", "", m.group(1)))
        if check.valid:
            _add(found, check.value, "", file)
    if bare_eight:
        for m in _EIGHT.finditer(text):
            if check_hsn(m.group(0)).valid:
                _add(found, m.group(0), "", file)


def hsn_in_material(files: list[tuple[Path, str]], docs: list[DocumentText], email_text: str = "") -> list[HsnEntry]:
    """Distinct HSN codes in the order they first appear. Tables are read first; the written text of the documents is
    used only when no table gave any code; the email text is always looked at."""
    found: dict[str, HsnEntry] = {}
    for path, name in files:
        try:
            _from_tables(read_tables(Path(path), name), found, name)
        except Exception:                                       # an unreadable file must not stop the answer
            continue
    if not found:
        for d in docs:
            _from_text(d.full_text(), found, d.filename, bare_eight=False)
    _from_text(email_text, found, "your email", bare_eight=True)
    return list(found.values())


def describe_codes(session, settings, llm, fetcher, entries: list[HsnEntry]) -> dict[str, _Official]:
    """The official ICEGATE text for each distinct code, up to settings.icegate_max_codes codes in one email.
    A code that is not looked up gets no entry. Nothing is guessed: a failed look-up says why."""
    out: dict[str, _Official] = {}
    if not settings.icegate_enabled or fetcher is None:
        return {e.code: _Official("NOT_RUN", why="the live ICEGATE look-up is switched off") for e in entries}
    for e in entries[: settings.icegate_max_codes]:
        off = lookup_official(session, settings, llm, fetcher, e.code)
        if off.state == "OK" and not _on_the_codes_line(off, e.code):
            off = _Official("MISMATCHED", when=off.when,
                            why="the text I read from the page does not belong to this code, so I did not use it")
        out[e.code] = off
    return out


def _squash(text: str) -> str:
    return " ".join(text.split()).casefold()


def _on_the_codes_line(off: _Official, code: str) -> bool:
    """The description must sit on the SAME line of the page as the code itself. The page also lists neighbouring
    codes, so text copied from another code's line is not accepted."""
    item = _squash(off.item.item_text) if off.item else ""
    if not item:
        return False
    for line in off.page_text.splitlines():
        if code in re.sub(r"[\s.]", "", line) and item in _squash(line):
            return True
    return False


def _official_line(off: Optional[_Official], limit: int) -> str:
    if off is None:
        return ""
    if off.state == "OK" and off.item is not None:
        it = off.item
        parts = [it.item_text]
        if len(it.item_text) <= 12:                     # "Other" or "Parts" says little: add the heading it sits under
            parts += [it.subheading_text if it.subheading_text != it.item_text else "",
                      it.heading_text if len(it.heading_text) <= 200 else it.heading_text[:200].rstrip() + "..."]
        text = " | ".join(x for x in parts if x)
        return f"   Official description (ICEGATE, read {off.when}): {text}"
    why = {"NOT_FOUND": "ICEGATE showed no tariff text for this code. I have not guessed one."}.get(
        off.state, f"I could not read it from ICEGATE: {off.why}.")
    return f"   Official description: not available. {why}"


def hsn_answer_lines(entries: list[HsnEntry], file_names: list[str], skipped: list[tuple[str, str]],
                     question: str, official: Optional[dict[str, _Official]] = None, limit: int = 0) -> list[str]:
    official = official or {}
    out = ["HSN CODES FROM YOUR MESSAGE AND DOCUMENT"]
    if question:
        out.append(f"Question: {question}")
    out.append("")
    if not entries:
        where = (" in " + ", ".join(file_names)) if file_names else ""
        out.append(f"I could not find any HSN codes{where}.")
        if not file_names:
            out.append("No document with line items came through with this email.")
        for name, reason in skipped:
            out.append(f"- {name} could not be used: {reason}")
        out += ["Please attach the document again, or paste the HSN codes as text in the email.", ""]
        return out
    out.append(f"I found {len(entries)} different HSN code{'' if len(entries) == 1 else 's'} (each code is listed once, "
               "in the order it first appears):")
    for i, e in enumerate(entries, start=1):
        names = "; ".join(e.names[:MAX_NAMES])
        more = f" (and {len(e.names) - MAX_NAMES} more)" if len(e.names) > MAX_NAMES else ""
        used = f"{e.count} line{'' if e.count == 1 else 's'}"
        out.append(f"{i}. {e.code} - {used}" + (f": {names}{more}" if names else ""))
        line = _official_line(official.get(e.code), limit)
        if line:
            out.append(line)
    rest = [e.code for e in entries if official and e.code not in official]
    if rest:
        out += ["", f"Official description NOT looked up for {len(rest)} code{'' if len(rest) == 1 else 's'}: "
                + ", ".join(rest) + f". At most {limit} different codes are looked up in one email; send the rest in "
                "a new email, or raise ICEGATE_MAX_CODES."]
    got = sum(1 for o in official.values() if o.state == "OK")
    out.append("")
    if got:
        out.append(f"The official descriptions are the words shown by ICEGATE ({ICEGATE_URL}) at the time shown, copied "
                   "exactly. I did not write any description from memory. The names under each code are the words in "
                   "your document, not tariff text.")
    else:
        out.append("No official description could be read, so none is given. I do not write an HSN description from "
                   "memory, because a wrong one can lead to a wrong customs declaration. Please check each code in the "
                   "Customs tariff (ICEGATE) or ask the customs broker.")
    out += ["The final classification must be confirmed by the customs broker before filing.", ""]
    return out
