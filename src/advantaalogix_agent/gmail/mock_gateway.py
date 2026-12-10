"""Mock gateway (reads saved .eml files) and the dry-run wrapper (prints, sends nothing)."""
from __future__ import annotations

import hashlib
import re
from email import message_from_bytes, policy
from pathlib import Path
from typing import Optional

from .types import RawMessage


def mock_thread_id(raw: bytes) -> str:
    """Stable thread id: hash of the root Message-ID (first References entry, else In-Reply-To, else own id)."""
    msg = message_from_bytes(raw, policy=policy.default)
    explicit = msg.get("X-Mock-Thread-Id")
    if explicit:
        return str(explicit).strip()
    ids = re.findall(r"<[^>]+>", str(msg.get("References", ""))) \
        or re.findall(r"<[^>]+>", str(msg.get("In-Reply-To", ""))) \
        or re.findall(r"<[^>]+>", str(msg.get("Message-ID", "")))
    root = ids[0] if ids else str(msg.get("Subject", ""))
    return hashlib.sha1(root.encode()).hexdigest()[:16]


class MockGateway:
    """Reads *.eml from a folder. Records labels and outgoing mail in memory (and optionally on disk)."""

    def __init__(self, mock_dir: Path, outbox_dir: Optional[Path] = None) -> None:
        self.mock_dir = Path(mock_dir)
        self.outbox_dir = Path(outbox_dir) if outbox_dir else None
        self.labels: dict[str, set[str]] = {}
        self.sent: list[tuple[bytes, Optional[str], str]] = []
        self.drafts: list[tuple[bytes, Optional[str], str]] = []
        self.allow_send = True      # set False to test the DRAFT PREPARED path
        self._counter = 0

    def list_new_message_ids(self, state):
        return [p.stem for p in sorted(self.mock_dir.glob("*.eml"))], dict(state)

    def fetch_raw(self, gmail_id: str) -> RawMessage:
        raw = (self.mock_dir / f"{gmail_id}.eml").read_bytes()
        return RawMessage(gmail_id=gmail_id, thread_id=mock_thread_id(raw), raw=raw)

    def apply_label(self, gmail_id: str, label_name: str) -> None:
        self.labels.setdefault(gmail_id, set()).add(label_name)

    def _next_id(self, prefix: str) -> str:
        self._counter += 1
        return f"{prefix}-{self._counter:04d}"

    def send(self, mime_bytes: bytes, thread_id: Optional[str]) -> Optional[str]:
        if not self.allow_send:
            return None
        message_id = self._next_id("mock-sent")
        self.sent.append((mime_bytes, thread_id, message_id))
        self._write(message_id, mime_bytes)
        return message_id

    def create_draft(self, mime_bytes: bytes, thread_id: Optional[str]) -> Optional[str]:
        draft_id = self._next_id("mock-draft")
        self.drafts.append((mime_bytes, thread_id, draft_id))
        self._write(draft_id, mime_bytes)
        return draft_id

    def _write(self, name: str, mime_bytes: bytes) -> None:
        if self.outbox_dir:
            self.outbox_dir.mkdir(parents=True, exist_ok=True)
            (self.outbox_dir / f"{name}.eml").write_bytes(mime_bytes)


def _safe_print(text: str) -> None:
    """Print to a console that may not know every character (a Windows console cannot show the rupee sign): the
    unknown ones are replaced, so a dry run never fails because of how the screen displays a reply."""
    import sys
    enc = getattr(sys.stdout, "encoding", None) or "utf-8"
    print(text.encode(enc, errors="replace").decode(enc, errors="replace"))


class DryRunGateway:
    """Wraps any gateway. Reads pass through. Nothing is sent, drafted or labelled; replies are printed."""

    is_dry_run = True

    def __init__(self, inner, printer=None) -> None:
        self.inner = inner
        self.printer = printer or _safe_print
        self.would_send: list[tuple[bytes, Optional[str]]] = []

    def list_new_message_ids(self, state):
        return self.inner.list_new_message_ids(state)

    def fetch_raw(self, gmail_id):
        return self.inner.fetch_raw(gmail_id)

    def apply_label(self, gmail_id, label_name):
        self.printer(f"[dry-run] would label {gmail_id} as {label_name}")

    def send(self, mime_bytes, thread_id):
        self.would_send.append((mime_bytes, thread_id))
        msg = message_from_bytes(mime_bytes, policy=policy.default)
        body = msg.get_body(preferencelist=("plain",))
        self.printer("[dry-run] REPLY NOT SENT\n"
                     f"  To: {msg['To']}\n  Subject: {msg['Subject']}\n  Thread: {thread_id}\n"
                     + "\n".join("  | " + line for line in (body.get_content() if body else "").splitlines()))
        return None

    def create_draft(self, mime_bytes, thread_id):
        return self.send(mime_bytes, thread_id)
