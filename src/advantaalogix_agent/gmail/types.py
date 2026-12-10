"""Plain data types shared by the Gmail layer."""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Optional


@dataclass(frozen=True)
class RawMessage:
    gmail_id: str
    thread_id: str
    raw: bytes
    label_ids: tuple[str, ...] = ()


@dataclass
class ParsedAttachment:
    filename: str
    mime: str
    data: bytes


@dataclass
class ParsedEmail:
    gmail_id: str
    thread_id: str
    message_id: Optional[str]
    in_reply_to: Optional[str]
    references: list[str]
    sender: str                      # From address, lower-case ("" if unreadable)
    subject: str
    date: Optional[dt.datetime]
    body_text: str
    attachments: list[ParsedAttachment] = field(default_factory=list)
    auth: dict[str, str] = field(default_factory=dict)   # spf/dkim/dmarc -> result
    sender_name: str = ""            # display name in the From header (untrusted; used only for a greeting)


@dataclass
class SendResult:
    outcome: str                     # SENT | DRAFT_PREPARED | BLOCKED | DRY_RUN
    gmail_message_id: Optional[str] = None
    reason: str = ""

    @property
    def sent(self) -> bool:
        return self.outcome == "SENT" and bool(self.gmail_message_id)
