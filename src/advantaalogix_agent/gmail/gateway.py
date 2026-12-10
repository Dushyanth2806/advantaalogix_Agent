"""The Gmail gateway interface. Real client, mock gateway and the dry-run wrapper all implement it.

Only gmail/sender.py may call send() or create_draft(). tests/test_architecture.py enforces it.
"""
from __future__ import annotations

from typing import Optional, Protocol

from .types import RawMessage

# Labels the agent applies (names only; ids are the gateway's business)
LABEL_PROCESSED = "AdvantaaLogix/Processed"
LABEL_IGNORED = "AdvantaaLogix/Ignored"
LABEL_DUPLICATE = "AdvantaaLogix/Duplicate"
LABEL_FAILED = "AdvantaaLogix/Failed"


class GmailGateway(Protocol):
    def list_new_message_ids(self, state: dict[str, str]) -> tuple[list[str], dict[str, str]]:
        """Candidate message ids plus the new poll state. Caller drops ids it already knows."""

    def fetch_raw(self, gmail_id: str) -> RawMessage: ...

    def apply_label(self, gmail_id: str, label_name: str) -> None: ...

    def send(self, mime_bytes: bytes, thread_id: Optional[str]) -> Optional[str]:
        """Return the Gmail message id, or None if nothing was sent."""

    def create_draft(self, mime_bytes: bytes, thread_id: Optional[str]) -> Optional[str]:
        """Return the draft id, or None."""
