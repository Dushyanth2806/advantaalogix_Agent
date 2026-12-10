"""A labelled TOTAL row in the text is used when Claude's reading missed the total."""
from advantaalogix_agent.documents.types import DocumentText, Page
from advantaalogix_agent.services.docdata import DocData, DocField
from advantaalogix_agent.services.total_recovery import recover_total


def doc(text):
    return DocumentText(filename="i.xlsx", pages=[Page(document="i.xlsx", page=1, text=text, source="sheet")])


def test_total_amount_row_is_recovered_with_its_line():
    d = doc("1 | 85389000 | goods | 161 | 8.27 | 1331.47\nTOTAL AMOUNT | 9181.33\nSAY TOTAL USD NINE THOUSAND")
    f = recover_total(DocData(filename="i.xlsx", doc_type="COMMERCIAL_INVOICE"), d)
    assert f.name == "INVOICE_TOTAL" and f.value == "9181.33" and f.snippet.startswith("TOTAL AMOUNT") and f.page == 1


def test_nothing_added_when_already_read_plain_total_or_two_different_totals():
    d = doc("TOTAL AMOUNT | 9181.33")
    have = DocData(filename="i", doc_type="COMMERCIAL_INVOICE", fields=[DocField("INVOICE_TOTAL", "1", 1, "x")])
    assert recover_total(have, d) is None
    assert recover_total(DocData(filename="i", doc_type="COMMERCIAL_INVOICE"), doc("TOTAL | 16 | 120.5")) is None
    assert recover_total(DocData(filename="i", doc_type="COMMERCIAL_INVOICE"),
                         doc("TOTAL AMOUNT | 100\nGRAND TOTAL | 200")) is None
    assert recover_total(DocData(filename="i", doc_type="HAWB"), d) is None
