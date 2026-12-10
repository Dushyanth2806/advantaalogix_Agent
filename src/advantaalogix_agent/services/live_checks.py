"""Phase 10 glue: the carrier-tracking and HSN/ICEGATE sections that are added to the document report.
Both are added before the sign-off; the reply still goes to the sender only."""
from __future__ import annotations

import html
from typing import Optional

from sqlalchemy.orm import Session

from ..core.llm import LLMClient
from ..core.logger import get_logger
from ..core.settings import Settings
from .audit import write_audit
from .browser import PageFetcher
from .docdata import DocData
from .hsn_check import run_hsn
from .replies import SIGNATURE
from .tracking import run_tracking

log = get_logger("advantaalogix.live_checks")


def live_sections(session: Session, settings: Settings, llm: LLMClient, fetcher: Optional[PageFetcher],
                  data: list[DocData], case_id: Optional[int] = None, skip_hsn: bool = False) -> list[str]:
    """Plain-text sections (each a block of lines joined by newlines). A failure in one never stops the report."""
    sections: list[str] = []
    try:
        t = run_tracking(session, settings, llm, fetcher, data)
        if t:
            sections.append("\n".join(t.lines))
            write_audit(session, actor="agent", object_type="ShipmentCase", object_id=case_id, action="tracking",
                        detail=f"state={t.state}; carrier={t.carrier or '-'}; retrieved={t.retrieved or '-'}")
    except Exception as exc:                                   # the verification report must still go out
        log.error("tracking section failed: %s", type(exc).__name__)
        sections.append("Shipment tracking\nI could not complete the tracking check because of an internal error. "
                        "Nothing was looked up.")
    try:
        h = None if skip_hsn else run_hsn(session, settings, llm, fetcher, data)       # the checkpoint does its own HSN check
        if h:
            sections.append("\n".join(h))
            write_audit(session, actor="agent", object_type="ShipmentCase", object_id=case_id, action="hsn_check",
                        detail=f"lines={sum(1 for x in h if x.startswith('Line '))}")
    except Exception as exc:
        log.error("hsn section failed: %s", type(exc).__name__)
        sections.append("HSN check\nI could not complete the HSN check because of an internal error. No code is confirmed.")
    return sections


def add_sections(text: str, body_html: Optional[str], sections: list[str]) -> tuple[str, Optional[str]]:
    if not sections:
        return text, body_html
    extra = "\n\n".join(sections)
    head, sep, tail = text.rpartition(SIGNATURE)
    new_text = (head.rstrip() + "\n\n" + extra + "\n\n" + SIGNATURE + tail) if sep else text.rstrip() + "\n\n" + extra + "\n"
    new_html = body_html
    if body_html:
        block = "<pre style=\"font-family:Arial,sans-serif;font-size:14px;white-space:pre-wrap\">" + html.escape(extra) + "</pre>"
        h, sep2, t = body_html.rpartition("<p>" + html.escape(SIGNATURE).replace("\n", "<br>"))
        new_html = (h + block + sep2 + t) if sep2 else body_html.replace("</body>", block + "</body>")
    return new_text, new_html
