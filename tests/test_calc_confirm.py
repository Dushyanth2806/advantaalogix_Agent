"""Table checks that need no rates: exact, shown for passes and failures, second engine agrees, rounding labelled."""
from fractions import Fraction

from advantaalogix_agent.services.calc_confirm import (CONFIRMED, DIFFERENT, ROUNDED, UNCONFIRMED, _product, _sum, confirm_from_documents,
                                                        confirm_lines)
from advantaalogix_agent.services.docdata import DocData, DocField


def row(no, qty, price, amount, **kw):
    base = dict(line_no=str(no), quantity=qty, unit_price=price, amount=amount, count="", unit_weight="", line_weight="", page=1)
    base.update(kw)
    return base


def field(name, value):
    return DocField(name=name, value=value, page=1, snippet="", confidence=0.9) if "confidence" in DocField.__dataclass_fields__ \
        else DocField(name=name, value=value, page=1)


def invoice(rows, total=None):
    d = DocData(filename="inv.xlsx", doc_type="COMMERCIAL_INVOICE", line_items=rows)
    if total:
        d.fields.append(field("INVOICE_TOTAL", total))
    return d


def test_correct_lines_and_total_are_confirmed_with_working():
    items = confirm_from_documents([invoice([row(1, "10", "2.50", "25.00"), row(2, "3", "4.10", "12.30")], "USD 37.30")])
    assert [c.status for c in items] == [CONFIRMED]
    text = "\n".join(confirm_lines(items, True))
    assert "2 line(s) checked: 2 correct" in text and "10 x 2.50 = 25" in text
    assert text.startswith("WHAT I COULD CONFIRM FROM THE TABLES")


def test_a_wrong_line_is_reported_with_both_numbers():
    items = confirm_from_documents([invoice([row(1, "10", "2.50", "25.00"), row(2, "3", "4.10", "13.30")])])
    assert items[0].status == DIFFERENT and "1 do not match" in items[0].title
    assert any("3 x 4.10 = 12.3" in w and "13.30" in w for w in items[0].working)


def test_a_figure_the_document_rounded_half_up_is_correct_and_says_so():
    items = confirm_from_documents([invoice([row(1, "3", "0.3333", "1.00")])])        # 0.9999 rounds half up to 1.00 (owner 2026-12-09)
    assert items[0].status == CONFIRMED and "(rounded half up)" in items[0].working[0]
    cut = confirm_from_documents([invoice([row(1, "3", "0.3333", "0.99")])])           # 0.9999 cut to 0.99 is not the rounded value
    assert cut[0].status == DIFFERENT


def test_weights_and_package_totals():
    d = invoice([row(1, "10", "1", "10", count="2", unit_weight="5.5 kg", line_weight="11 kg"),
                 row(2, "10", "1", "10", count="3", unit_weight="5.5 kg", line_weight="20 kg")])
    d.doc_type = "PACKING_LIST"
    d.fields.append(field("PACKAGES", "5"))
    titles = [c.title for c in confirm_from_documents([d])]
    assert not any("weight" in t and ("per unit" in t or "column" in t) for t in titles)      # no row-wise weight check (owner 2026-12-09)


def test_engines_agree_and_nothing_is_rounded():
    assert _product(Fraction(25, 10), Fraction(41, 10)) == Fraction(1025, 100) and _sum([Fraction(1, 10)] * 3) == Fraction(3, 10)


def test_other_document_types_and_empty_results_are_said_plainly():
    d = invoice([row(1, "1", "1", "1")])
    d.doc_type = "HAWB"
    assert confirm_from_documents([d]) == []
    assert confirm_lines([], True) == []
    assert "could not read the tables" in "\n".join(confirm_lines([], False))


def test_the_column_heading_decides_what_is_multiplied():
    from advantaalogix_agent.services.calc_confirm import weight_basis
    assert weight_basis("C/NO. | CTNs | QTY/CTN | G.W/CTN(KGs) | Total G.W(KGS)")[0] == "count"
    assert weight_basis("Item | Qty | Weight per pc | Total weight")[0] == "quantity"
    assert weight_basis("Item | Qty | Weight")[0] == ""
    d = invoice([row(1, "154", "1", "154", count="1", unit_weight="12.1", line_weight="12.9"),
                 row(2, "10", "1", "10", count="10", unit_weight="6.72", line_weight="67.2")])
    d.doc_type = "PACKING_LIST"
    assert not [c for c in confirm_from_documents([d], {d.filename: "CTNs | G.W/CTN(KGs) | Total G.W(KGS)"}) if "column" in c.title]
