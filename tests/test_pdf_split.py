"""One PDF holding several documents is split into one file per document (documents/pdf_split.py)."""
import io

from pypdf import PdfReader

from advantaalogix_agent.documents.pdf_split import split_pdf
from advantaalogix_agent.gmail.attachments import save_attachments
from advantaalogix_agent.gmail.types import ParsedAttachment
from tests.doc_factory import text_pdf

FILLER = "Further readable text so this page is not treated as a scan."


def combined(tmp_path, pages):
    return text_pdf(tmp_path / "all.pdf", [p + [FILLER] for p in pages]).read_bytes()


def test_a_combined_pdf_is_split_at_each_title_and_a_page_without_a_title_stays_with_the_document_before_it(tmp_path):
    data = combined(tmp_path, [["C O M M E R C I A L  I N V O I C E", "Invoice no. 1"], ["P A C K I N G   L I S T", "Invoice no. 1"],
                               ["Chemical composition of the goods"], ["BILL OF LADING", "B/L No. X1"]])
    parts = split_pdf(data)
    assert [(p.label, p.first_page, p.last_page) for p in parts] == [("Commercial Invoice", 1, 1), ("Packing List", 2, 3), ("Bill of Lading", 4, 4)]
    assert [len(PdfReader(io.BytesIO(p.data)).pages) for p in parts] == [1, 2, 1]


def test_a_pdf_with_one_kind_of_document_or_no_title_is_left_alone(tmp_path):
    assert split_pdf(combined(tmp_path, [["COMMERCIAL INVOICE", "page 1 of 2"], ["COMMERCIAL INVOICE", "page 2 of 2"]])) is None
    assert split_pdf(combined(tmp_path, [["Some letter"], ["Another page"]])) is None
    assert split_pdf(b"not a pdf") is None
    assert split_pdf(combined(tmp_path, [["A line that only mentions a packing list in the middle of a sentence below the title area"] + ["x"] * 12 + ["PACKING LIST"],
                                         ["COMMERCIAL INVOICE"]])) is None


def test_attachments_are_saved_as_one_file_per_document_and_can_be_switched_off(make_settings, tmp_path):
    data = combined(tmp_path, [["COMMERCIAL INVOICE"], ["PACKING LIST"], ["HOUSE BILL OF LADING"]])
    s = make_settings(data_dir=tmp_path / "data")
    saved = save_attachments(s, "g1", [ParsedAttachment("D657503-Final documents.pdf", "application/pdf", data)])
    assert [x.filename for x in saved] == ["D657503-Final documents - Commercial Invoice (page 1).pdf", "D657503-Final documents - Packing List (page 2).pdf",
                                          "D657503-Final documents - Bill of Lading (page 3).pdf"]
    assert all(x.path and x.path.exists() for x in saved)
    off = save_attachments(make_settings(data_dir=tmp_path / "data2", split_combined_pdfs=False), "g1", [ParsedAttachment("all.pdf", "application/pdf", data)])
    assert [x.filename for x in off] == ["all.pdf"]
