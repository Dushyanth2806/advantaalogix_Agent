"""What the readers return. Every piece of text keeps its document name and page number."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class Page:
    document: str                       # file name as sent
    page: int                           # 1-based; sheet number for Excel/CSV
    text: str
    source: str                         # text_layer | ocr | sheet | csv | docx | image
    label: str = ""                     # sheet name, if any
    confidence: Optional[float] = None  # OCR mean word confidence, 0-100
    uncertain_numbers: tuple[str, ...] = ()   # numbers the OCR passes disagreed on
    readable: bool = True
    problem: str = ""                   # plain-English reason when not readable
    warnings: list[str] = field(default_factory=list)
    ocr_text: str = ""                  # for a page read from its image: what the scan reader (Tesseract) had made of it


@dataclass
class DocumentText:
    filename: str
    sha256: str = ""
    pages: list[Page] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    error: str = ""                     # whole document could not be read (plain English)

    @property
    def readable(self) -> bool:
        return not self.error and any(p.readable and p.text.strip() for p in self.pages)

    @property
    def unreadable_pages(self) -> list[Page]:
        return [p for p in self.pages if not p.readable]

    def full_text(self) -> str:
        return "\n\n".join(p.text for p in self.pages if p.readable)

    def excerpt(self, chars: int, max_pages: int = 3) -> str:
        parts: list[str] = []
        used = 0
        for p in self.pages[:max_pages]:
            if not p.readable or not p.text.strip():
                continue
            take = p.text[: max(0, chars - used)]
            parts.append(f"[page {p.page}] {take}")
            used += len(take)
            if used >= chars:
                break
        return "\n".join(parts)
