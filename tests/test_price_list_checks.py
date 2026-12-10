"""Price list checks: group subtotals, standard price vs maximum price, HSN digits and one GST rate per HSN.
All figures are invented."""
from advantaalogix_agent.services.price_list_checks import RawTable, check_table, result_lines

HEAD = ["S. No.", "Group", "Code", "Description", "Quantity", "Maximum Selling Price", "Standard Selling Price", "HSN Code", "GST Rate"]


def table(*rows):
    return [RawTable("list.pdf, page 1", [HEAD, *[list(r) for r in rows]])]


def item(desc, qty, high, low, hsn="84243000", gst="18"):
    return ["", "", "A-1", desc, qty, high, low, hsn, gst]


def sub(qty, high, low):
    return ["", "", "", "", qty, high, low, "", ""]


def test_subtotals_that_add_up_are_confirmed_even_with_spaces_inside_the_numbers():
    res = check_table(table(item("Pump", "1", "1 ,55,127", "1 ,20,999"), item("Filter", "1", "2 ,284", "1 ,955"),
                            sub("2", "1 ,57,411", "1 ,22,954"),
                            item("Gun", "1", "9,000", "8,000"), sub("1", "9,000", "8,000"),
                            item("Hose", "1", "100", "90")), "list.pdf")
    assert res.subtotals_checked == 6 and res.subtotal_problems == []


def test_a_subtotal_that_is_off_is_reported_with_the_working_and_the_difference():
    res = check_table(table(item("Pump", "1", "3,32,050", "2,58,999"), item("Booster", "1", "9,699", "8,300"),
                            item("Set", "1", "6 04", "5 17"), sub("3", "3,42,352", "2,67,816")), "list.pdf")
    assert res.subtotal_problems == [] and len(res.subtotal_rounded) == 1       # 1 off on three printed prices: rounding
    p = res.subtotal_rounded[0]
    assert "3,32,050 + 9,699 + 604 = 3,42,353" in p
    assert "3,42,352" in p and "1 lower" in p and "maximum price" in p


def test_standard_price_above_maximum_price_is_reported():
    res = check_table(table(item("Pump", "1", "1,000", "1,200"), item("Hose", "1", "500", "400"), item("Gun", "1", "300", "250")), "list.pdf")
    assert res.pairs_checked == 3 and len(res.price_problems) == 1 and "Pump" in res.price_problems[0]


def test_bad_hsn_and_two_gst_rates_for_one_hsn_are_reported():
    res = check_table(table(item("A", "1", "10", "9", hsn="842430", gst="18"), item("B", "1", "10", "9", hsn="842430", gst="12"),
                            item("C", "1", "10", "9", hsn="12", gst="18"), item("D", "1", "10", "9", hsn="39269099", gst="18")), "list.pdf")
    assert res.hsn_checked == 4 and len(res.hsn_problems) == 1 and "at least 4 digits" in res.hsn_problems[0]
    assert len(res.gst_problems) == 1 and "842430" in res.gst_problems[0] and "12%" in res.gst_problems[0]


def test_an_unclear_figure_is_not_called_an_error_and_a_non_price_list_gives_nothing():
    res = check_table(table(item("A", "1", "12,50", "10"), item("B", "1", "10", "9"), sub("2", "22", "19"),
                            item("C", "1", "10", "9")), "list.pdf")
    assert res.subtotal_problems == [] and res.subtotal_unconfirmed >= 1
    assert result_lines(check_table([RawTable("x", [["a", "b"], ["1", "2"]])], "x")) == []


def test_the_reply_lines_say_what_passed():
    res = check_table(table(item("A", "1", "10", "9"), item("B", "1", "10", "9"), item("C", "1", "10", "9"),
                            sub("3", "30", "27")), "list.pdf")
    text = "\n".join(result_lines(res))
    assert "Group subtotals: 3 of 3 add up exactly." in text and "all 3 lines are correct" in text
    assert "HSN codes (4 to 8 digits): all 3 are valid." in text and "One GST rate for each HSN code: yes." in text


def test_a_subtotal_that_rounding_cannot_explain_is_a_real_mismatch():
    res = check_table(table(item("A", "1", "1,000", "900"), item("B", "1", "2,000", "1,800"), sub("2", "3,100", "2,700"),
                            item("C", "1", "10", "9")), "list.pdf")
    assert len(res.subtotal_problems) == 1 and "100 higher" in res.subtotal_problems[0]
    assert "1 do not add up" in "\n".join(result_lines(res))


def test_section_opens_with_a_one_line_result(tmp_path):
    import openpyxl
    from advantaalogix_agent.services.price_list_checks import price_list_section
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(HEAD)
    for r in (item("A", 1, 10, 12), item("B", 1, 10, 9), item("C", 1, 10, 9)):
        ws.append(r)
    path = tmp_path / "p.xlsx"
    wb.save(path)
    lines = price_list_section([(path, "p.xlsx")])
    assert lines[0] == "PRICE LIST CHECKS" and lines[1] == "Result: 1 point to correct."


def test_the_main_verdict_counts_price_list_errors():
    from advantaalogix_agent.services.omni import adjust_verdict
    a = adjust_verdict("Hi,\n\nCheck result: No serious errors found. 2 points to confirm (1 shown below).\n\nx", 3, 22)
    assert "Check result: Needs correction: 3 price list points to fix. 2 points to confirm" in a
    assert a.count("22 price list rounding differences to confirm.") == 1
    b = adjust_verdict("Check result: Needs correction: 2 errors to fix, 1 document still needed.", 1, 0)
    assert "Needs correction: 2 errors to fix and 1 price list point to fix, 1 document" in b
    c = adjust_verdict("VERDICT: No errors found. Every check passed.", 0, 4)
    assert c.startswith("VERDICT: No errors found.") and c.endswith("4 price list rounding differences to confirm.")
    assert adjust_verdict("Check result: No serious errors found.", 0, 0) == "Check result: No serious errors found."
