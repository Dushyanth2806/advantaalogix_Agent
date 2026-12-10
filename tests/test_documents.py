import csv
from decimal import Decimal
from pathlib import Path

import openpyxl
import pytest
from docx import Document as WordDocument

from advantaalogix_agent.documents.reader import read_document

from .doc_factory import ocr_available, png_bytes, scanned_pdf, text_pdf

needs_ocr = pytest.mark.skipif(not ocr_available(), reason="Tesseract not installed")


@pytest.fixture
def settings(make_settings, tmp_path):
    # real tesseract path/languages from .env so OCR tests run where it is installed
    from advantaalogix_agent.core.settings import Settings
    base = Settings(_env_file=".env")
    return make_settings(tesseract_cmd=base.tesseract_cmd, tessdata_dir=base.tessdata_dir,
                         ocr_languages="eng", data_dir=tmp_path)


def test_text_pdf_keeps_pages_and_repeated_lines(settings, tmp_path):
    lines = ["COMMERCIAL INVOICE 000123", "Line 1  part A  qty 2,440  price 4.13  total 10,077.20",
             "Line 2  part A  qty 2,440  price 4.13  total 10,077.20", "Total EUR 20,154.40"]
    doc = read_document(text_pdf(tmp_path / "inv.pdf", [lines, ["Page two text with enough characters here."]]), settings)
    assert [p.page for p in doc.pages] == [1, 2] and doc.readable and not doc.error
    assert all(p.document == "inv.pdf" and p.source == "text_layer" for p in doc.pages)
    page1 = doc.pages[0].text
    assert page1.count("Line 1  part A") + page1.count("part A") >= 2     # identical lines are NOT removed
    assert "20,154.40" in page1 and len(doc.sha256) == 64


def test_huge_repeated_text_layer_is_reduced_and_flagged(settings, tmp_path):
    block = [f"Clause {n}: the carrier shall not be liable for delay of goods in transit {n}" for n in range(280)]
    path = text_pdf(tmp_path / "policy.pdf", [block, block, block, block], font_size=2)
    s = settings.model_copy(update={"pdf_abnormal_page_chars": 5000})
    doc = read_document(path, s)
    total = sum(len(p.text) for p in doc.pages)
    first = len(doc.pages[0].text)
    assert total < first * 1.2                       # pages 2-4 repeat page 1: kept once
    assert any("repeated line" in w for p in doc.pages for w in p.warnings)
    assert any("repeats text already shown" in w for p in doc.pages[1:] for w in p.warnings)
    assert all(p.readable for p in doc.pages)        # emptied duplicates are not sent to OCR


def test_page_and_size_limits(settings, tmp_path):
    path = text_pdf(tmp_path / "long.pdf", [[f"page {n} has some readable text on it" for _ in range(3)]
                                            for n in range(1, 6)])
    doc = read_document(path, settings.model_copy(update={"pdf_max_pages": 2}))
    assert len(doc.pages) == 2 and any("first 2 of 5" in w for w in doc.warnings)
    doc = read_document(path, settings.model_copy(update={"doc_max_chars": 100}))
    assert len(doc.pages) < 5 and any("size limit" in w for w in doc.warnings)


def test_password_protected_pdf_is_reported_not_crashed(settings, tmp_path):
    path = text_pdf(tmp_path / "locked.pdf", [["secret text that is long enough to count"]], encrypt="pw123")
    doc = read_document(path, settings)
    assert "password protected" in doc.error and not doc.readable


def test_garbage_and_unsupported_files_never_raise(settings, tmp_path):
    bad = tmp_path / "broken.pdf"
    bad.write_bytes(b"this is not a pdf at all")
    d = read_document(bad, settings)
    assert d.error and "damaged" in d.error and not d.readable
    exe = tmp_path / "tool.exe"
    exe.write_bytes(b"MZ")
    assert "not supported" in read_document(exe, settings).error
    assert read_document(tmp_path / "missing.pdf", settings).error


def test_excel_reads_every_sheet_with_values_as_stored(settings, tmp_path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "CI"
    ws.append(["No.", "Item", "Qty", "Rate", "Amount"])
    ws.append([1, "Panel gold", 161, 8.27, 1331.47])
    ws.append([2, "Panel gold", 161, 8.27, 1331.47])             # identical rows kept
    ws2 = wb.create_sheet("PL")
    ws2.append(["Total", 1779])
    wb.create_sheet("Empty")
    path = tmp_path / "ci.xlsx"
    wb.save(path)
    doc = read_document(path, settings)
    assert [(p.page, p.label) for p in doc.pages] == [(1, "CI"), (2, "PL"), (3, "Empty")]
    assert doc.pages[0].text.count("Panel gold") == 2 and "1331.47" in doc.pages[0].text
    assert Decimal("1779") == Decimal(doc.pages[1].text.split("|")[1].strip())
    assert not doc.pages[2].readable and "empty" in doc.pages[2].problem
    assert doc.readable


def test_excel_row_limit(settings, tmp_path):
    wb = openpyxl.Workbook()
    for n in range(50):
        wb.active.append([n, "x"])
    path = tmp_path / "many.xlsx"
    wb.save(path)
    doc = read_document(path, settings.model_copy(update={"sheet_max_rows": 10}))
    assert any("first 10 rows" in w for w in doc.pages[0].warnings)


def make_xls(path):
    import datetime as dt
    import xlwt
    wb = xlwt.Workbook()
    ws = wb.add_sheet("Packing List")
    rows = [["PACKING LIST", None, None, None], ["Item", "Description", "Qty", "Gross Wt (kg)"], [1, "Switch panel", 10, 12.5],
            [2, "Socket panel", 20, 8.1], ["TOTAL", None, 30, 20.6]]
    for r, row in enumerate(rows):
        for c, v in enumerate(row):
            if v is not None:
                ws.write(r, c, v)
    style = xlwt.easyxf(num_format_str="YYYY-MM-DD")
    ws.write(6, 0, "Date")
    ws.write(6, 1, dt.datetime(2026, 10, 12), style)
    wb.add_sheet("Empty")
    wb.save(str(path))


def test_old_xls_files_are_read_with_values_exactly_as_stored(settings, tmp_path):
    path = tmp_path / "pl.xls"
    make_xls(path)
    doc = read_document(path, settings)
    assert doc.error == "" and len(doc.pages) == 2 and doc.pages[0].label == "Packing List"
    text = doc.pages[0].text
    assert "Item | Description | Qty | Gross Wt (kg)" in text
    assert "1 | Switch panel | 10 | 12.5" in text and "2 | Socket panel | 20 | 8.1" in text      # whole numbers without .0, decimals exact
    assert "TOTAL | 30 | 20.6" in text and "Date | 2026-10-12T00:00:00" in text
    assert doc.pages[1].readable is False and "empty" in doc.pages[1].problem                    # an empty sheet is said to be empty
    assert doc.sha256


def test_old_xls_tables_are_available_to_the_table_checks(tmp_path):
    from advantaalogix_agent.services.price_list_checks import read_tables
    path = tmp_path / "pl.xls"
    make_xls(path)
    tables = read_tables(path, "pl.xls")
    assert tables[0].rows[1] == ["Item", "Description", "Qty", "Gross Wt (kg)"] and tables[0].rows[2][3] == "12.5"


def test_a_damaged_or_fake_xls_is_reported_plainly_not_as_a_crash(settings, tmp_path):
    path = tmp_path / "old.xls"
    path.write_bytes(b"\xd0\xcf\x11\xe0 fake")
    err = read_document(path, settings).error
    assert "could not be read" in err and "damaged" in err


def test_csv_encodings_and_delimiters(settings, tmp_path):
    path = tmp_path / "rates.csv"
    path.write_bytes("Charge;Rate;Currency\nFreight;25,94;CNY\nCafé fee;1;EUR\n".encode("cp1252"))
    doc = read_document(path, settings)
    text = doc.pages[0].text
    assert "Freight | 25,94 | CNY" in text and "Café fee" in text
    u16 = tmp_path / "u16.csv"
    with open(u16, "w", encoding="utf-16", newline="") as f:
        csv.writer(f).writerow(["a", "b"])
    assert "a | b" in read_document(u16, settings).pages[0].text


def test_word_paragraphs_and_tables_in_order(settings, tmp_path):
    d = WordDocument()
    d.add_paragraph("TECHNICAL WRITE-UP")
    t = d.add_table(rows=2, cols=3)
    for c, v in enumerate(["No", "HSN", "Item"]):
        t.cell(0, c).text = v
    for c, v in enumerate(["1", "85389000", "Panel"]):
        t.cell(1, c).text = v
    d.add_paragraph("End of document")
    path = tmp_path / "w.docx"
    d.save(path)
    doc = read_document(path, settings)
    lines = doc.pages[0].text.splitlines()
    assert lines == ["TECHNICAL WRITE-UP", "No | HSN | Item", "1 | 85389000 | Panel", "End of document"]
    assert any("no fixed pages" in w for w in doc.warnings)


@needs_ocr
def test_scanned_pdf_is_read_with_ocr_and_marked_as_ocr(settings, tmp_path):
    path = scanned_pdf(tmp_path / "scan.pdf", ["INVOICE NUMBER 940800", "TOTAL EUR 20154.40", "Delivery note 16533"])
    doc = read_document(path, settings)
    page = doc.pages[0]
    assert page.source == "ocr" and page.readable and page.confidence and page.confidence > 50
    assert "940800" in page.text and "16533" in page.text


@needs_ocr
def test_image_file_is_read_with_ocr(settings, tmp_path):
    path = tmp_path / "photo.png"
    path.write_bytes(png_bytes(["PACKING LIST 4488", "Gross weight 137.0 kg", "Packages 16"]))
    doc = read_document(path, settings)
    assert doc.pages[0].source == "image" and "4488" in doc.pages[0].text


@needs_ocr
def test_blank_scan_is_unreadable_with_a_plain_reason(settings, tmp_path):
    path = scanned_pdf(tmp_path / "blank.pdf", [" "])
    page = read_document(path, settings).pages[0]
    assert not page.readable and "clearer copy" in page.problem and page.text == ""


def test_ocr_unavailable_is_reported_per_page(settings, tmp_path):
    path = scanned_pdf(tmp_path / "scan2.pdf", ["INVOICE NUMBER 1"])
    s = settings.model_copy(update={"tesseract_cmd": str(tmp_path / "no_such_tesseract.exe")})
    page = read_document(path, s).pages[0]
    assert not page.readable and "not installed" in page.problem


REAL = Path(__file__).parent / "fixtures" / "documents"


@pytest.mark.skipif(not REAL.exists() or not any(REAL.glob("*.pdf")), reason="real sample files not present")
def test_real_samples_regression(settings):
    """Regression only: proves the generic reader copes with the owner's real examples (kept local)."""
    from advantaalogix_agent.core.settings import Settings
    s = Settings(_env_file=".env")
    swift = read_document(next(REAL.glob("SWIFT_COPY.pdf")), s)
    assert "769637,00" in swift.full_text() or "769,637" in swift.full_text()
    hawb = read_document(next(REAL.glob("HAWB REI2607202621.pdf")), s)
    assert len(hawb.full_text()) < 80_000 and hawb.readable          # was ~495,000 characters before cleaning
    invoice = read_document(next(REAL.glob("KERNEX*.pdf")), s)
    assert invoice.pages[0].source == "ocr" and "940800" in invoice.full_text()


def test_pypdf_complaints_about_a_damaged_pdf_are_counted_not_printed(tmp_path, make_settings, capsys, monkeypatch):
    import logging
    from advantaalogix_agent.documents import pdf_reader
    from advantaalogix_agent.documents.types import DocumentText

    def noisy(path, settings, filename):
        for n in range(3):
            logging.getLogger("pypdf._reader").warning("Ignoring wrong pointing object %d 0 (offset 0)", 800 + n)
        return DocumentText(filename)

    monkeypatch.setattr(pdf_reader, "_read_pdf", noisy)
    doc = pdf_reader.read_pdf(tmp_path / "x.pdf", make_settings(), "x.pdf")
    assert "3 damaged internal reference(s)" in doc.warnings[0]
    out = capsys.readouterr()
    assert "wrong pointing object" not in out.err + out.out                  # nothing is printed
    assert logging.getLogger("pypdf").propagate is True                       # and the logger is left as it was
