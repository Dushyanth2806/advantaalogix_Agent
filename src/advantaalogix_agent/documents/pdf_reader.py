"""PDF reader: text layer first, OCR for scans, safeguards for hostile or odd files.

- Normal pages: pdfplumber (keeps columns and tables readable). pypdf is the fast fallback.
- Abnormal pages (text layer larger than PDF_ABNORMAL_PAGE_CHARS, e.g. hidden or overprinted text that
  is repeated on every page): pypdf only, with repeated lines removed across those pages. On normal pages
  repeated lines are KEPT, because two identical invoice lines are a real finding (duplicate suspected).
- Pages with (almost) no text are scans: rendered with pypdfium2 and read with OCR.
- Hard limits on pages and total characters. Never raises: problems become plain-English warnings.
"""
from __future__ import annotations

import logging
from contextlib import contextmanager
from pathlib import Path

from ..core.settings import Settings
from .ocr import OcrUnavailable, ocr_image
from .types import DocumentText, Page

MIN_TEXT_CHARS = 40   # fewer characters than this = treat the page as a scan


def _dedupe_lines(text: str, seen: set[str]) -> tuple[str, int]:
    kept, dropped = [], 0
    for line in text.splitlines():
        key = " ".join(line.split())
        if not key:
            continue
        if key in seen:
            dropped += 1
            continue
        seen.add(key)
        kept.append(line.rstrip())
    return "\n".join(kept), dropped


def _ocr_page(pdf_path: Path, index: int, settings: Settings, name: str) -> Page:
    try:
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(str(pdf_path))
        try:
            image = pdf[index].render(scale=settings.ocr_dpi / 72).to_pil()
        finally:
            pdf.close()
        result = ocr_image(image, settings)
    except OcrUnavailable as exc:
        return Page(name, index + 1, "", "ocr", readable=False,
                    problem=f"this page is a scan and could not be read because {exc}")
    except Exception as exc:  # corrupt page etc.
        return Page(name, index + 1, "", "ocr", readable=False,
                    problem=f"this page could not be read ({type(exc).__name__})")
    ok = result.mean_confidence >= settings.ocr_min_confidence and len(result.text.strip()) >= 20
    page = Page(name, index + 1, result.text if ok else "", "ocr", confidence=result.mean_confidence,
                uncertain_numbers=result.uncertain_numbers, readable=ok)
    if not ok:
        page.problem = "this page is a scan that is too unclear to read reliably; please send a clearer copy"
    elif result.uncertain_numbers:
        page.warnings.append(f"{len(result.uncertain_numbers)} number(s) on this scanned page are uncertain")
    return page


class _PypdfNotes(logging.Handler):
    """Collects what pypdf says about a damaged PDF instead of letting it spill onto the screen."""

    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.count = 0

    def emit(self, record: logging.LogRecord) -> None:
        self.count += 1


@contextmanager
def _collect_pypdf_warnings():
    log = logging.getLogger("pypdf")
    handler, was = _PypdfNotes(), log.propagate
    log.addHandler(handler)
    log.propagate = False
    try:
        yield handler
    finally:
        log.removeHandler(handler)
        log.propagate = was


def read_pdf(path: Path, settings: Settings, filename: str) -> DocumentText:
    """Some PDFs have damaged internal references (pypdf says 'Ignoring wrong pointing object ...'). pypdf skips them and
    the text is read as usual, so this is not an error: it is counted and noted on the document, not printed."""
    with _collect_pypdf_warnings() as notes:
        doc = _read_pdf(path, settings, filename)
    if notes.count:
        doc.warnings.append(f"the PDF file has {notes.count} damaged internal reference(s); they were skipped and the pages were read normally")
    return doc


def _read_pdf(path: Path, settings: Settings, filename: str) -> DocumentText:
    from pypdf import PdfReader
    doc = DocumentText(filename)
    reader = PdfReader(str(path))
    if reader.is_encrypted:
        try:
            if not reader.decrypt(""):
                doc.error = "the PDF is password protected; please send an unlocked copy"
                return doc
        except Exception:
            doc.error = "the PDF is password protected; please send an unlocked copy"
            return doc

    total = len(reader.pages)
    count = min(total, settings.pdf_max_pages)
    if total > count:
        doc.warnings.append(f"only the first {count} of {total} pages were read")

    plumber = None
    try:
        import pdfplumber
        plumber = pdfplumber.open(str(path))
    except Exception:
        plumber = None

    seen_abnormal: set[str] = set()
    chars_used = 0
    try:
        for i in range(count):
            if chars_used >= settings.doc_max_chars:
                doc.warnings.append(f"reading stopped at page {i} (size limit)")
                break
            try:
                fast = reader.pages[i].extract_text() or ""
            except Exception:
                fast = ""
            page: Page
            if len(fast) > settings.pdf_abnormal_page_chars:
                text, dropped = _dedupe_lines(fast, seen_abnormal)
                page = Page(filename, i + 1, text, "text_layer")
                page.warnings.append(
                    f"unusually large text layer; {dropped} repeated line(s) removed (may contain hidden text)")
                if not text.strip():
                    page.warnings.append("this page repeats text already shown on an earlier page")
            else:
                text = fast
                if plumber is not None and fast.strip():
                    try:
                        text = plumber.pages[i].extract_text() or fast
                    except Exception:
                        text = fast
                page = Page(filename, i + 1, text, "text_layer")
            if len(fast.strip()) < MIN_TEXT_CHARS and len(page.text.strip()) < MIN_TEXT_CHARS:
                page = _ocr_page(path, i, settings, filename)   # a real scan: nothing in the text layer
            chars_used += len(page.text)
            doc.pages.append(page)
    finally:
        if plumber is not None:
            plumber.close()
    return doc
