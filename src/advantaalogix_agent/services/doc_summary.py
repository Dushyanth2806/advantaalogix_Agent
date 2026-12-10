"""The "What the documents say" part of a document reply (owner request 2026-12-08: show the important points of
every document, not only the errors).

Python picks the values (config/summary_fields.json, copied from what the document holds). Claude may word them as
readable lines, and Python checks every line: no link or address, no number, date or capitalised name that is not in
that document's values. If any line of a document fails the check, or Claude is not available, the plain
"Label: value" lines are used for that document, so the section is always complete and never invented."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session

from ..agents.doc_summary_writer import write_doc_lines
from ..core.exceptions import ClaudeOutputInvalid, ClaudeRefused, LLMError, TransientError
from ..core.llm import LLMClient
from ..core.logger import get_logger
from ..core.security import delimit_untrusted
from ..core.settings import Settings
from .docdata import DocData
from .findings import field_phrase
from .rules import Rules

log = get_logger("advantaalogix.doc_summary")

CONFIG = Path(__file__).resolve().parents[3] / "config" / "summary_fields.json"
MAX_VALUE_CHARS = 200
MAX_LINE_WORDS = 45
_NUMBER = re.compile(r"\d[\d.,/\-:]*\d|\d")
_FORBIDDEN = re.compile(r"https?://|www\.|@|[*#`]")
_CAPITALISED = re.compile(r"\b[A-Z][A-Za-z]{2,}\b")
_PLAIN = {"The", "And", "From", "Via", "For", "With", "Dated", "Flight", "Total"}
_LINE_COUNT_TYPES = ("COMMERCIAL_INVOICE", "PACKING_LIST", "PURCHASE_ORDER")


def _load() -> dict:
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def _norm(text: str) -> str:
    return " ".join((text or "").split())


def facts_for(doc: DocData, config: Optional[dict] = None) -> list[tuple[str, str]]:
    """(label, value) in the configured order. Only values the document holds and that were read with certainty."""
    config = config or _load()
    names = config.get(doc.doc_type) or config["default"]
    out: list[tuple[str, str]] = []
    for name in names:
        good = [f for f in doc.all(name) if not f.uncertain]
        if good:
            value = _norm(good[0].value)
            if len(value) > MAX_VALUE_CHARS:
                value = value[:MAX_VALUE_CHARS].rstrip() + "..."
            out.append((field_phrase(name).capitalize(), value))
    if doc.doc_type in _LINE_COUNT_TYPES and doc.line_items:
        out.append(("Lines listed", str(len(doc.line_items))))
    return out


def _allowed_text(facts: list[tuple[str, str]]) -> str:
    return _norm(" ".join(f"{k} {v}" for k, v in facts))


def line_ok(line: str, allowed: str) -> bool:
    """A reworded line passes only if every number and every capitalised name AFTER the label is in the values."""
    s = _norm(line)
    if not s or len(s.split()) > MAX_LINE_WORDS or _FORBIDDEN.search(s):
        return False
    body = s.split(":", 1)[1] if ":" in s else s
    low = allowed.lower()
    for tok in _NUMBER.findall(body):
        t = tok.rstrip(".,-:/")
        if t and t not in allowed:
            return False
    return all(w.lower() in low or w in _PLAIN for w in _CAPITALISED.findall(body))


def _prompt(blocks: list[tuple[str, list[tuple[str, str]]]]) -> str:
    parts = []
    for i, (title, facts) in enumerate(blocks, 1):
        parts.append(f"DOCUMENT {i}: {title}\n" + "\n".join(f"- {k}: {v}" for k, v in facts))
    return delimit_untrusted("\n\n".join(parts), "DOCUMENT VALUES")


def summary_lines(session: Optional[Session], settings: Settings, llm: Optional[LLMClient], docs: list[DocData],
                  rules: Rules) -> list[str]:
    """The finished section (empty list when no document has a value to show)."""
    config = _load()
    blocks = []
    for d in docs:
        facts = facts_for(d, config)
        if facts:
            blocks.append((f"{rules.label(d.doc_type).capitalize()} ({d.filename})", facts))
    if not blocks:
        return []
    written: dict[int, list[str]] = {}
    if llm is not None and settings.document_summary_wording:
        try:
            result = write_doc_lines(llm, session, settings, _prompt(blocks))
            for item in result.documents:
                if 1 <= item.doc_id <= len(blocks):
                    written[item.doc_id] = [_norm(x) for x in item.lines if _norm(x)]
        except (ClaudeOutputInvalid, ClaudeRefused, TransientError, LLMError) as exc:
            log.warning("document summary: Claude wording not used (%s)", type(exc).__name__)
    out = ["What the documents say:"]
    for i, (title, facts) in enumerate(blocks, 1):
        allowed = _allowed_text(facts)
        lines = written.get(i)
        if not lines or not all(line_ok(x, allowed) for x in lines):
            lines = [f"{k}: {v}" for k, v in facts]                     # fixed wording from the values themselves
        out += ["", f"{title}:"] + [f"- {x}" for x in lines]
    return out
