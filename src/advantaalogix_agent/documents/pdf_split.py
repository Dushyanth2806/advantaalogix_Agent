"""One PDF that holds several documents (invoice, packing list, bill of lading ...) is split into one file per document.

A page that starts with a known title (config/document_titles.json: generic words only) begins a new document; a page with no title
(a continuation, a blank scan) stays with the document before it. A PDF is split only when at least TWO different titles are found;
otherwise it is left exactly as it came. Pages are copied unchanged. Nothing is read by Claude here and no content is logged.
"""
from __future__ import annotations

import io
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

CONFIG_PATH = Path(__file__).resolve().parents[3] / "config" / "document_titles.json"


@dataclass
class Part:
    label: str
    first_page: int          # 1-based
    last_page: int
    data: bytes


def _config() -> dict:
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def _title_of(text: str, cfg: dict) -> Optional[str]:
    lines = [ln for ln in (text or "").splitlines() if ln.strip()][: int(cfg.get("title_lines", 10))]
    squashed = [re.sub(r"[^A-Z0-9]", "", ln.upper()) for ln in lines]
    squashed = [x for x in squashed if len(x) <= int(cfg.get("title_max_chars", 60))]          # a title is a short line, not a sentence that mentions one
    for entry in cfg["titles"]:
        for word in entry["match"]:
            if any(word in s for s in squashed):
                return entry["label"]
    return None


def split_pdf(data: bytes, max_pages: int = 200) -> Optional[list[Part]]:
    """The parts of a combined PDF, or None when it is not a combined one (or cannot be read)."""
    try:
        from pypdf import PdfReader, PdfWriter
        reader = PdfReader(io.BytesIO(data))
        n = len(reader.pages)
        if n < 2 or n > max_pages:
            return None
        cfg = _config()
        titles = []
        for page in reader.pages:
            try:
                titles.append(_title_of(page.extract_text() or "", cfg))
            except Exception:
                titles.append(None)
        if len({t for t in titles if t}) < 2:
            return None
        sections: list[list] = []                      # [label, first index, last index]
        for i, t in enumerate(titles):
            if sections and (t is None or t == sections[-1][0]):
                sections[-1][2] = i                    # a continuation, or the same document going on
            elif t is None:
                sections.append(["Document", i, i])    # pages before the first title
            else:
                sections.append([t, i, i])
        parts = []
        for label, first, last in sections:
            writer = PdfWriter()
            for i in range(first, last + 1):
                writer.add_page(reader.pages[i])
            buf = io.BytesIO()
            writer.write(buf)
            parts.append(Part(label, first + 1, last + 1, buf.getvalue()))
        return parts if len(parts) >= 2 else None
    except Exception:
        return None


def shipping_title(text: str) -> Optional[str]:
    """The shipping-document title (commercial invoice, packing list, bill of lading ...) a page starts with, or None."""
    try:
        return _title_of(text, _config())
    except Exception:
        return None
