"""Use case: an email that asks where a shipment is. The agent reads the numbers and carrier from the email and its
attachments, opens ONLY that carrier's page (services/tracking.py) and replies to the sender. No keyword commands."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from sqlalchemy.orm import Session

from ..agents.track_request_extractor import extract_track_request
from ..core.exceptions import ClaudeOutputInvalid, ClaudeRefused
from ..core.llm import LLMClient
from ..core.settings import Settings
from ..documents.types import DocumentText
from ..models.enums import EmailStatus, UseCase
from ..models.status import transition
from ..models.tables import EmailRecord
from .audit import write_audit
from .browser import PageFetcher
from .replies import SIGNATURE
from .tracking import run_tracking


@dataclass
class TrackOutcome:
    reply_outcome: Optional[str]
    summary: str


def run_track(session: Session, settings: Settings, llm: LLMClient, fetcher: Optional[PageFetcher], result, decision,
              docs: list[DocumentText], reply_fn, defer: bool = False) -> TrackOutcome:
    rec: EmailRecord = result.record
    parsed = result.parsed
    if not defer:
        rec.use_case = UseCase.TRACKING
        transition(session, rec, EmailStatus.CLASSIFIED, actor="agent", reason=f"TRACKING {decision.confidence:.2f} route=MODULE")

    def finish(reason: str) -> None:
        if not defer:
            transition(session, rec, EmailStatus.PROCESSED, actor="agent", reason=reason)
    try:
        data, notes = extract_track_request(llm, session, settings, parsed.subject, parsed.body_text, docs)
        section = run_tracking(session, settings, llm, fetcher, [data])
    except (ClaudeRefused, ClaudeOutputInvalid):
        sent = reply_fn("I could not read this tracking request reliably, so I looked nothing up.\n\n"
                        f"Please check it yourself or send it again.\n\n{SIGNATURE}\n", "track_unreadable_notice")
        finish("tracking request could not be read; sender told")
        return TrackOutcome(sent.outcome, "the tracking request could not be read reliably")
    if section is None and defer:
        return TrackOutcome(None, "no tracking number found")           # run-all mode: nothing to show
    if section is None:
        body = ["I could not find a bill of lading, booking, container or air waybill number in this email, so I looked "
                "nothing up. Please send the number and, if you know it, the carrier."]
        state = "NO_REFERENCE"
    else:
        body = section.lines
        state = section.state
    if notes:
        body += ["", "Please note:"] + [f"- {n}" for n in notes]
    body += ["", "Nothing was sent to the customer or to anyone else.", "", SIGNATURE]
    write_audit(session, actor="agent", object_type="EmailRecord", object_id=rec.id, action="tracking_request",
                detail=f"state={state}; carrier={section.carrier if section else '-'}; retrieved={section.retrieved if section else '-'}")
    sent = reply_fn("\n".join(body) + "\n", "tracking_report")
    finish(f"tracking {state}; reply {sent.outcome}")
    return TrackOutcome(sent.outcome, f"tracking request: {state}")
