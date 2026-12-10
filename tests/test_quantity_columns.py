from advantaalogix_agent.documents.types import Page
from advantaalogix_agent.services.calc_confirm import confirm_from_documents
from advantaalogix_agent.services.checks_arith import run_arithmetic
from advantaalogix_agent.services.quantity_columns import fix_quantity_columns

from .verify_factory import ctx, make_doc

PAGE = ("No. Description Model Quantity Unit Price Amount\n"
        '24 Oil seal with Bush for 40hp 133RA 5 $16.60 $83\n'
        '25 Line Filter 015, G3/4" 1.5m3/min pre post, oil filter each 10 no 30 $6.00 $180\n'
        '26 Line Filter 024, G1-1/2" 2.4 m3/min pre post, oil filter each 3 no 9 $8.58 $77\n')


def row(n, qty, price, amount, desc="Line Filter"):
    return {"line_no": str(n), "description": desc, "quantity": qty, "unit_price": price, "amount": amount, "page": 1}


def pages(text=PAGE):
    return {1: Page("i.pdf", 1, text, "text_layer")}


def test_a_quantity_copied_from_the_description_is_read_from_the_quantity_column_and_reported():
    rows = [row(24, "5", "$16.60", "$83"), row(25, "10", "$6.00", "$180"), row(26, "3", "$8.58", "$77")]
    notes = fix_quantity_columns(rows, pages())
    assert [r["quantity"] for r in rows] == ["5", "30", "9"]
    assert len(notes) == 2 and notes[0].startswith("READING NOTE: line 25: the quantity is 30") and "10 is written inside the description" in notes[0]
    assert "line 26" in notes[1] and "quantity is 9" in notes[1]


def test_the_arithmetic_then_agrees_and_still_finds_a_really_wrong_amount():
    rows = [row(25, "10", "$6.00", "$180"), row(26, "3", "$8.58", "$77")]
    fix_quantity_columns(rows, pages())
    doc = make_doc("COMMERCIAL_INVOICE", [("INVOICE_NO", "I1")], key="I1", items=rows)
    assert [f.title for f in run_arithmetic(ctx(doc)) if "quantity times price" in f.title] == []           # 30 x 6 = 180, 9 x 8.58 = 77.22
    assert any("30 x 6.00 = 180" in w for c in confirm_from_documents([doc]) for w in c.working)
    wrong = [row(25, "10", "$6.00", "$999")]
    fix_quantity_columns(wrong, pages(PAGE.replace("$180", "$999")))
    bad = make_doc("COMMERCIAL_INVOICE", [("INVOICE_NO", "I1")], key="I1", items=wrong)
    assert wrong[0]["quantity"] == "30" and [f for f in run_arithmetic(ctx(bad)) if "quantity times price" in f.title]   # position, not arithmetic, decides


def test_rows_are_left_alone_when_the_rule_does_not_clearly_apply():
    right = [row(24, "5", "$16.60", "$83")]
    assert fix_quantity_columns(right, pages()) == [] and right[0]["quantity"] == "5"
    elsewhere = [row(25, "77", "$6.00", "$180")]                     # a quantity that is not in the description: not touched
    assert fix_quantity_columns(elsewhere, pages()) == [] and elsewhere[0]["quantity"] == "77"
    price_first = PAGE.replace("Quantity Unit Price Amount", "Unit Price Quantity Amount")
    swapped = [row(25, "10", "$6.00", "$180")]
    assert fix_quantity_columns(swapped, pages(price_first)) == [] and swapped[0]["quantity"] == "10"   # the table puts the price first
    unit = PAGE.replace("each 10 no 30 $6.00", "each 10 no 30 PCS $6.00")
    pcs = [row(25, "10", "$6.00", "$180")]
    assert fix_quantity_columns(pcs, pages(unit)) == [] and pcs[0]["quantity"] == "10"                   # a unit word before the price: not sure
    gone = [row(25, "10", "$6.00", "$180")]
    assert fix_quantity_columns(gone, {}) == []


def test_the_guard_keeps_the_reading_note_with_the_document():
    from advantaalogix_agent.documents.types import DocumentText
    from advantaalogix_agent.schemas.classification import DocType
    from advantaalogix_agent.schemas.extraction import LineItem
    from advantaalogix_agent.services.extraction_guard import guard_extraction
    from .fake_llm import extraction

    item = LineItem(line_no="25", part_number="", description="Line Filter", hsn="", quantity="10", unit="", unit_price="$6.00",
                    amount="$180", count="", unit_weight="", line_weight="", page=1)
    doc = DocumentText("i.pdf", "e" * 64, [Page("i.pdf", 1, PAGE, "text_layer")])
    data = guard_extraction(extraction(DocType.COMMERCIAL_INVOICE, "I1", [("INVOICE_NO", "I1")], line_items=[item]), doc)
    assert data.line_items[0]["quantity"] == "30" and data.notes[0].startswith("READING NOTE: line 25")


def test_a_total_that_follows_the_exact_products_is_a_rounding_point_not_an_error():
    rows = [row(1, "5", "$10.70", "$54"), row(2, "5", "$10.70", "$54"), row(3, "5", "$13.83", "$69")]     # printed lines add up to 177
    doc = make_doc("COMMERCIAL_INVOICE", [("INVOICE_NO", "I1"), ("INVOICE_TOTAL", "$176")], key="I1", items=rows)   # exact: 53.5+53.5+69.15 = 176.15
    found = [f for f in run_arithmetic(ctx(doc)) if "total" in f.title]
    assert len(found) == 1 and "fewer decimals" in found[0].title and found[0].is_normal and not found[0].is_error
    assert any("176.15" in w and "rounded on its own" in w for w in found[0].working)
    wrong = make_doc("COMMERCIAL_INVOICE", [("INVOICE_NO", "I1"), ("INVOICE_TOTAL", "$190")], key="I1", items=rows)
    assert [f.title for f in run_arithmetic(ctx(wrong)) if "total" in f.title] == ["The commercial invoice total is not the sum of its lines"]


def test_half_up_rounding_rule_for_printed_amounts():
    from fractions import Fraction as F
    from advantaalogix_agent.services.exact import compare_half_up, round_half_up
    for exact, whole in ((F(16, 10), 2), (F(25, 10), 3), (F(49, 10), 5), (F(11, 10), 1), (F(92, 10), 9), (F(33, 10), 3), (F(1005, 10), 101)):
        assert round_half_up(exact, 0) == whole                                 # .5 and above up, below .5 down
    assert compare_half_up("$54", F(535, 10)) == "ROUNDED" and compare_half_up("$69", F(6915, 100)) == "ROUNDED"
    assert compare_half_up("$73", F(7265, 100)) == "ROUNDED" and compare_half_up("$30", F(304, 10)) == "ROUNDED"
    assert compare_half_up("$53", F(535, 10)) == "DIFFERENT" and compare_half_up("$54", F(534, 10)) == "DIFFERENT"   # cut, not rounded
    assert compare_half_up("$10,683.00", F(106832, 10)) == "ROUNDED"             # a whole figure printed with .00
    assert compare_half_up("10,683.50", F(106832, 10)) == "DIFFERENT" and compare_half_up("12.35", F(1235, 100)) == "EXACT"


def test_rounded_lines_are_correct_and_the_rounded_total_is_not_an_error():
    rows = [row(1, "5", "$10.70", "$54"), row(2, "5", "$13.83", "$69"), row(3, "5", "$14.53", "$73"), row(4, "2", "$15.20", "$30")]
    doc = make_doc("COMMERCIAL_INVOICE", [("INVOICE_NO", "I"), ("INVOICE_TOTAL", "$226.00")], key="I", items=rows)    # exact 225.9? see below
    item = confirm_from_documents([doc])[0]
    assert item.status == "CONFIRMED" and "4 correct" in item.title and any("(rounded half up)" in w for w in item.working)
    cut = [row(1, "5", "$10.70", "$53")]                                          # 53.5 cut to 53: not the rounded value
    bad = confirm_from_documents([make_doc("COMMERCIAL_INVOICE", [("INVOICE_NO", "I")], key="I", items=cut)])[0]
    assert bad.status == "DIFFERENT"
