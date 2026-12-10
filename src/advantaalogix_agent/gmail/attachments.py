"""Save attachments of ALLOWED senders under data/incoming/<gmail_id>/. Names are sanitised."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from ..core.settings import Settings
from .types import ParsedAttachment

_BAD = re.compile(r"[^\w.\-() &]+", re.UNICODE)


@dataclass
class SavedAttachment:
    filename: str                # original name as sent (for reports)
    mime: str
    sha256: str
    size: int
    path: Optional[Path]         # None when skipped
    skipped_reason: Optional[str] = None


def safe_name(name: str) -> str:
    base = re.split(r"[\\/]", name)[-1].strip().strip(".")
    base = _BAD.sub("_", base)[:120] or "file"
    return base


def safe_dir_name(gmail_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_\-]", "_", gmail_id)[:64] or "msg"


def _split_combined(settings: Settings, attachments: list[ParsedAttachment]) -> list[ParsedAttachment]:
    """A PDF that holds several documents becomes one file per document (named 'file - Packing List (page 2).pdf')."""
    if not getattr(settings, "split_combined_pdfs", True):
        return attachments
    from ..documents.pdf_split import split_pdf
    out: list[ParsedAttachment] = []
    for att in attachments:
        parts = split_pdf(att.data) if att.filename.lower().endswith(".pdf") and att.data else None
        if not parts:
            out.append(att)
            continue
        stem = att.filename[:-4]
        for part in parts:
            pages = f"page {part.first_page}" if part.first_page == part.last_page else f"pages {part.first_page}-{part.last_page}"
            out.append(ParsedAttachment(f"{stem} - {part.label} ({pages}).pdf", att.mime, part.data))
    return out


def save_attachments(settings: Settings, gmail_id: str,
                     attachments: list[ParsedAttachment]) -> list[SavedAttachment]:
    folder = settings.data_dir / "incoming" / safe_dir_name(gmail_id)
    limit = settings.max_attachment_mb * 1024 * 1024
    saved: list[SavedAttachment] = []
    seen_hashes: set[str] = set()
    attachments = _split_combined(settings, attachments)
    for index, att in enumerate(attachments, start=1):
        digest = hashlib.sha256(att.data).hexdigest()
        ext = att.filename.rsplit(".", 1)[-1].lower() if "." in att.filename else ""
        reason = None
        if ext not in settings.allowed_attachment_extensions:
            reason = f"file type '.{ext}' is not supported" if ext else "file has no type"
        elif len(att.data) > limit:
            reason = f"file is larger than {settings.max_attachment_mb} MB"
        elif not att.data:
            reason = "file is empty"
        elif digest in seen_hashes:
            reason = "same file attached twice"
        if reason:
            saved.append(SavedAttachment(att.filename, att.mime, digest, len(att.data), None, reason))
            continue
        seen_hashes.add(digest)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{index:02d}_{safe_name(att.filename)}"
        path.write_bytes(att.data)
        saved.append(SavedAttachment(att.filename, att.mime, digest, len(att.data), path))
    return saved
