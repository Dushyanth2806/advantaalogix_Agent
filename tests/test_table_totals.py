"""Every TOTAL in a table is checked by adding the column above it, exactly, from the table layout itself."""
from advantaalogix_agent.documents.types import DocumentText, Page
from advantaalogix_agent.services.calc_confirm import CONFIRMED, DIFFERENT, ROUNDED, UNCONFIRMED
from advantaalogix_agent.services.table_totals import confirm_table_totals


def doc(text, label="S"):
    return DocumentText(filename="f.xlsx", pages=[Page("f.xlsx", 1, text, "sheet", label)])


INVOICE = ("No. | Item | Quantity | Rate | Amount\n1 | A | 10 | 2.50 | 25.00\n2 | B | 3 | 4.10 | 12.30\n"
           "TOTAL AMOUNT | {total}\n")


def test_a_correct_total_is_confirmed_with_working():
    items = confirm_table_totals([doc(INVOICE.format(total="37.30"))])
    assert [i.status for i in items] == [CONFIRMED] and '"Amount"' in items[0].title and "25 + 12.3 = 37.3" in items[0].working[0]


def test_a_wrong_total_over_a_named_column_is_a_real_mismatch():
    items = confirm_table_totals([doc(INVOICE.format(total="38.30"))])
    assert items[0].status == DIFFERENT and "does not equal the sum" in items[0].title and "37.3" in items[0].working[0]


def test_an_unplaceable_total_is_not_called_an_error():
    text = "C/NO. | Product | CTNs | Weight\n1 | A | 1 | 12.9\n2 | B | 2 | 14.4\nTOTAL | 3 | 99.9\n"
    items = confirm_table_totals([doc(text)])
    assert [i.status for i in items] == [CONFIRMED, UNCONFIRMED]


def test_summary_lines_are_checked_and_rounding_is_labelled():
    text = ("C/NO. | Product | CTNs | CBM\n1 | A | 1 | 0.057645\n2 | B | 2 | 0.6882\nTOTAL | 3 | 0.745845\n"
            "Quantity: 3 CTNs\nCBM: 0.75 CBM\n")
    statuses = [i.status for i in confirm_table_totals([doc(text)])]
    assert statuses == [CONFIRMED, CONFIRMED, CONFIRMED, ROUNDED]


def test_tables_without_a_total_or_with_uneven_rows_are_left_alone():
    assert confirm_table_totals([doc("No. | Item | Qty\n1 | A | 5\n2 | B\n")]) == []
    assert confirm_table_totals([doc("No. | Item | Qty\n1 | A | 5\n2 | B | 6\n")]) == []
