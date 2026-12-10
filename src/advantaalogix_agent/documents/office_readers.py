"""Excel, CSV, Word and image readers. Every sheet is read. Values are shown exactly as stored."""
from __future__ import annotations

import csv
import datetime as dt
import io
from pathlib import Path

from ..core.settings import Settings
from .ocr import OcrUnavailable, ocr_image
from .types import DocumentText, Page


def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (dt.datetime, dt.date)):
        return value.isoformat()
    return str(value).strip()


def _rows_to_text(rows, max_rows: int) -> tuple[str, bool]:
    lines, truncated = [], False
    for n, row in enumerate(rows):
        if n >= max_rows:
            truncated = True
            break
        cells = [_cell(v) for v in row]
        if any(cells):
            lines.append(" | ".join(c for c in cells if c))
    return "\n".join(lines), truncated


def xls_sheets(path: Path) -> list[tuple[str, list[list]]]:
    """Every sheet of an old Excel (.xls) file as (title, rows of values), values as stored: text stays text, a whole number
    has no '.0', a decimal keeps the digits Excel stored, a date becomes an ISO date. Formulas give the value Excel last
    saved. Hidden text, comments and macros are not read."""
    import xlrd
    book = xlrd.open_workbook(str(path), on_demand=True, formatting_info=False)
    sheets = []
    try:
        for index in range(book.nsheets):
            sheet = book.sheet_by_index(index)
            rows = []
            for r in range(sheet.nrows):
                row = []
                for c in range(sheet.ncols):
                    cell = sheet.cell(r, c)
                    t, v = cell.ctype, cell.value
                    if t in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK, xlrd.XL_CELL_ERROR):
                        row.append(None)
                    elif t == xlrd.XL_CELL_DATE:
                        try:
                            row.append(xlrd.xldate.xldate_as_datetime(v, book.datemode))
                        except Exception:
                            row.append(v)
                    elif t == xlrd.XL_CELL_NUMBER:
                        row.append(int(v) if float(v).is_integer() else v)
                    elif t == xlrd.XL_CELL_BOOLEAN:
                        row.append(bool(v))
                    else:
                        row.append(v)
                rows.append(row)
            sheets.append((sheet.name, rows))
            book.unload_sheet(index)
    finally:
        book.release_resources()
    return sheets


def read_excel(path: Path, settings: Settings, filename: str) -> DocumentText:
    doc = DocumentText(filename)
    if path.suffix.lower() == ".xls":
        for number, (title, rows) in enumerate(xls_sheets(path), start=1):
            text, truncated = _rows_to_text(rows, settings.sheet_max_rows)
            page = Page(filename, number, text, "sheet", label=title, readable=bool(text.strip()))
            if not page.readable:
                page.problem = "this sheet is empty"
            if truncated:
                page.warnings.append(f"only the first {settings.sheet_max_rows} rows were read")
            doc.pages.append(page)
        return doc
    import openpyxl
    wb = openpyxl.load_workbook(str(path), data_only=True, read_only=True)
    try:
        for number, ws in enumerate(wb.worksheets, start=1):
            text, truncated = _rows_to_text(ws.iter_rows(values_only=True), settings.sheet_max_rows)
            page = Page(filename, number, text, "sheet", label=ws.title, readable=bool(text.strip()))
            if not page.readable:
                page.problem = "this sheet is empty"
            if truncated:
                page.warnings.append(f"only the first {settings.sheet_max_rows} rows were read")
            doc.pages.append(page)
    finally:
        wb.close()
    return doc


def read_csv(path: Path, settings: Settings, filename: str) -> DocumentText:
    raw = path.read_bytes()
    text = None
    # UTF-16 only when the file says so (byte-order mark or null bytes); otherwise a plain Windows
    # (cp1252) file with an even byte count would be misread as UTF-16 garbage.
    utf16 = raw[:2] in (b"\xff\xfe", b"\xfe\xff") or b"\x00" in raw[:200]
    for enc in (("utf-16",) if utf16 else ()) + ("utf-8-sig", "cp1252"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeError:
            continue
    doc = DocumentText(filename)
    if text is None:
        doc.error = "the file's text encoding could not be understood"
        return doc
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    body, truncated = _rows_to_text(csv.reader(io.StringIO(text), dialect), settings.sheet_max_rows)
    page = Page(filename, 1, body, "csv", readable=bool(body.strip()))
    if truncated:
        page.warnings.append(f"only the first {settings.sheet_max_rows} rows were read")
    doc.pages.append(page)
    return doc


def read_word(path: Path, settings: Settings, filename: str) -> DocumentText:
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    document = Document(str(path))
    lines: list[str] = []
    for child in document.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            text = Paragraph(child, document).text.strip()
            if text:
                lines.append(text)
        elif tag == "tbl":
            for row in Table(child, document).rows:
                cells, previous = [], None
                for cell in row.cells:
                    if cell._tc is previous:      # merged cells repeat; read once
                        continue
                    previous = cell._tc
                    value = " ".join(cell.text.split())
                    if value:
                        cells.append(value)
                if cells:
                    lines.append(" | ".join(cells))
    page = Page(filename, 1, "\n".join(lines), "docx", readable=bool(lines))
    if not lines:
        page.problem = "the document has no readable text"
    doc = DocumentText(filename, pages=[page])
    doc.warnings.append("Word files have no fixed pages; all text is shown as page 1")
    return doc


def read_image(path: Path, settings: Settings, filename: str) -> DocumentText:
    from PIL import Image, ImageOps, ImageSequence
    doc = DocumentText(filename)
    with Image.open(path) as img:
        for number, frame in enumerate(ImageSequence.Iterator(img), start=1):
            if number > 50:
                doc.warnings.append("only the first 50 pages of the image file were read")
                break
            image = ImageOps.exif_transpose(frame.convert("RGB"))
            try:
                result = ocr_image(image, settings)
            except OcrUnavailable as exc:
                doc.pages.append(Page(filename, number, "", "image", readable=False,
                                      problem=f"this image could not be read because {exc}"))
                continue
            ok = result.mean_confidence >= settings.ocr_min_confidence and len(result.text.strip()) >= 20
            page = Page(filename, number, result.text if ok else "", "image",
                        confidence=result.mean_confidence,
                        uncertain_numbers=result.uncertain_numbers, readable=ok)
            if not ok:
                page.problem = "this image is too unclear to read reliably; please send a clearer copy"
            doc.pages.append(page)
    return doc
