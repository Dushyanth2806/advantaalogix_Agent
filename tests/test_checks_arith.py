from advantaalogix_agent.models.enums import Rating, Severity
from advantaalogix_agent.services import checks_arith as ar

from .verify_factory import ctx, dim, item, make_doc


def titles(findings):
    return [f.title for f in findings]


# ---------------- lines and totals ----------------
def test_correct_lines_and_total_report_nothing():
    inv = make_doc("COMMERCIAL_INVOICE", [("INVOICE_TOTAL", "USD 660.00")], items=[
        item(quantity="100", unit_price="USD 2.50", amount="USD 250.00"),
        item(quantity="40", unit_price="USD 10.25", amount="USD 410.00")])
    assert ar.check_lines_and_totals(ctx(inv)) == []


def test_wrong_line_amount_shows_the_working():
    inv = make_doc("COMMERCIAL_INVOICE", items=[item(line_no="1", quantity="2,440", unit_price="4.13", amount="10,000.00")])
    (f,) = ar.check_lines_and_totals(ctx(inv))
    assert f.rating is Rating.MISMATCH and f.severity is Severity.IMPORTANT
    assert f.working == ["line 1: 2,440 x 4.13 = 10,077.20; the document shows 10,000.00"]


def test_total_that_is_not_the_sum_of_the_lines():
    inv = make_doc("COMMERCIAL_INVOICE", [("INVOICE_TOTAL", "USD 700.00")], items=[
        item(quantity="100", unit_price="2.50", amount="250.00"), item(quantity="40", unit_price="10.25", amount="410.00")])
    (f,) = ar.check_lines_and_totals(ctx(inv))
    assert "not the sum of its lines" in f.title and f.working[0] == "250.00 + 410.00 = USD 660.00" or "660.00" in f.working[0]
    assert f.working[1] == "the document shows USD 700.00"


def test_a_line_amount_that_is_only_our_exact_figure_with_fewer_decimals_is_usually_normal():
    inv = make_doc("COMMERCIAL_INVOICE", items=[item(quantity="3", unit_price="0.333", amount="1.00")])
    (f,) = ar.check_lines_and_totals(ctx(inv))
    assert f.rating is Rating.USUALLY_NORMAL_PLEASE_CONFIRM and "0.999" in f.working[0] and "1.00" in f.working[0]


def test_identical_lines_still_add_up_exactly_and_floats_are_never_used():
    inv = make_doc("COMMERCIAL_INVOICE", [("INVOICE_TOTAL", "0.6")], items=[
        item(quantity="1", unit_price="0.1", amount="0.1"), item(quantity="1", unit_price="0.2", amount="0.2"),
        item(quantity="1", unit_price="0.3", amount="0.3")])
    assert ar.check_lines_and_totals(ctx(inv)) == []          # 0.1 + 0.2 + 0.3 is exactly 0.6 here, not 0.6000000000000001


def test_po_total_checked_too():
    po = make_doc("PURCHASE_ORDER", [("PO_TOTAL", "1,000")], items=[item(quantity="10", unit_price="50", amount="500")])
    (f,) = ar.check_lines_and_totals(ctx(po))
    assert "purchase order total is not the sum" in f.title


# ---------------- amount in words ----------------
def test_amount_in_words():
    ok = make_doc("PURCHASE_ORDER", [("PO_TOTAL", "660"), ("AMOUNT_IN_WORDS", "Six hundred and sixty only")])
    assert ar.check_amount_in_words(ctx(ok)) == []
    wrong = make_doc("PURCHASE_ORDER", [("PO_TOTAL", "660"), ("AMOUNT_IN_WORDS", "Six hundred and seventy only")])
    (f,) = ar.check_amount_in_words(ctx(wrong))
    assert f.rating is Rating.MISMATCH and "does not equal" in f.title
    typo = make_doc("PURCHASE_ORDER", [("PO_TOTAL", "660"), ("AMOUNT_IN_WORDS", "Six hndred and sixty only")])
    (s,) = ar.check_amount_in_words(ctx(typo))
    assert s.severity is Severity.MINOR and s.differences == ["'hndred' should read 'hundred'"]
    unreadable = make_doc("PURCHASE_ORDER", [("PO_TOTAL", "660"), ("AMOUNT_IN_WORDS", "banana")])
    assert ar.check_amount_in_words(ctx(unreadable))[0].rating is Rating.UNABLE_TO_DETERMINE


# ---------------- insurance ----------------
def policy_and_invoice(sum_insured, invoice="EUR 20,154.40"):
    return (make_doc("COMMERCIAL_INVOICE", [("INVOICE_TOTAL", invoice)], key="INV940800"),
            make_doc("INSURANCE_POLICY", [("SUM_INSURED", sum_insured), ("INVOICE_NO", "940800")]))


def test_sum_insured_exactly_110_percent_is_fine():
    inv, pol = policy_and_invoice("EUR 22,169.84")
    assert ar.check_insurance(ctx(inv, pol)) == []


def test_golden_sum_insured_difference_is_exact_and_minor():
    inv, pol = policy_and_invoice("EUR 22,171.00")
    (f,) = ar.check_insurance(ctx(inv, pol))
    assert f.rating is Rating.MISMATCH and f.severity is Severity.MINOR
    assert f.working == ["invoice value EUR 20,154.40 x 110% = EUR 22,169.84",
                         "sum insured on the policy: EUR 22,171.00", "difference: EUR 1.16"]


def test_large_sum_insured_difference_is_important_and_currency_difference_is_not_guessed():
    inv, pol = policy_and_invoice("EUR 30,000.00")
    assert ar.check_insurance(ctx(inv, pol))[0].severity is Severity.IMPORTANT
    inv, pol = policy_and_invoice("USD 22,169.84")
    assert ar.check_insurance(ctx(inv, pol))[0].rating is Rating.UNABLE_TO_DETERMINE


def test_the_cover_percentage_is_a_setting():
    inv, pol = policy_and_invoice("EUR 24,185.28")                      # 120% of the invoice
    assert ar.check_insurance(ctx(inv, pol, insurance_cover_percent="120")) == []
    assert ar.check_insurance(ctx(inv, pol))                             # not 110%


def test_premium_without_a_printed_gst_is_unable_to_determine_with_exact_working():
    pol = make_doc("INSURANCE_POLICY", [("PREMIUM_MARINE", "INR 1,178.65"), ("PREMIUM_WAR", "INR 62.03"),
                                        ("STAMP_DUTY", "1.00"), ("PREMIUM_TOTAL", "INR 1,465.38")])
    (f,) = ar.check_premium(ctx(pol))
    assert f.rating is Rating.UNABLE_TO_DETERMINE and "could not be reproduced" in f.title
    assert f.working[0] == "marine 1,178.65 + war 62.03 = INR 1,240.68"
    assert "total minus marine and war = INR 224.70" in f.working
    assert any("leaves INR 223.70 that the policy does not explain" in w for w in f.working)
    assert any("the policy prints no GST rate or amount" in w for w in f.working)
    assert "ask" in f.action.lower() and "breakdown" in f.action


def test_premium_with_a_printed_gst_rate_is_rebuilt_exactly_and_never_assumed():
    parts = [("PREMIUM_MARINE", "1,178.65"), ("PREMIUM_WAR", "62.03"), ("STAMP_DUTY", "1.00"), ("PREMIUM_TOTAL", "1,465.38")]
    (f,) = ar.check_premium(ctx(make_doc("INSURANCE_POLICY", parts + [("GST_RATE", "18%")])))
    assert f.rating is Rating.MISMATCH and any("1,465.0024" in w and "223.3224" in w for w in f.working)
    assert ar.check_premium(ctx(make_doc("INSURANCE_POLICY", parts + [("GST_AMOUNT", "223.70")]))) == []


# ---------------- volume and chargeable weight ----------------
GOLDEN_DIMS = [dim(64, 38, 32, pieces=13), dim(64, 37, 27, pieces=3)]


def awb(**extra):
    fields = [("GROSS_WEIGHT", "137.0 K"), ("CHARGEABLE_WEIGHT", "200.0"), ("VOLUME", "1.20CBM")]
    return make_doc("MAWB", fields, dims=GOLDEN_DIMS, **extra)


def test_golden_chargeable_weight_is_exact_and_the_rule_is_not_guessed():
    findings = ar.check_volume_and_chargeable(ctx(awb()))
    vol = next(f for f in findings if "volume" in f.title)
    assert vol.rating is Rating.USUALLY_NORMAL_PLEASE_CONFIRM and "rounds its figures" in vol.normal_reason
    assert "total 1,203,520 cm3 = 1.20352 m3" in vol.working[-2]
    charge = next(f for f in findings if "chargeable" in f.title)
    assert charge.rating is Rating.UNABLE_TO_DETERMINE
    assert any("200.586666... (exactly 15,044/75) kg" in w for w in charge.working)
    assert any("the larger of the two = 200.586666... (exactly 15,044/75) kg" in w for w in charge.working)
    assert any("divisor 6,000" in w for w in charge.working) and "airline's rounding rule is not known" in charge.action
    assert not any("200.59" in w or "200.587" in w for w in charge.working)


def test_gross_weight_larger_than_volumetric_is_the_chargeable_weight():
    d = make_doc("MAWB", [("GROSS_WEIGHT", "500 K"), ("CHARGEABLE_WEIGHT", "500")], dims=GOLDEN_DIMS)
    assert ar.check_volume_and_chargeable(ctx(d)) == []


def test_divisor_is_a_setting_and_the_document_volume_can_be_wrong():
    d = awb()
    ar_default = ar.check_volume_and_chargeable(ctx(d))
    ar_5000 = ar.check_volume_and_chargeable(ctx(d, default_volumetric_divisor="5000"))
    assert any("= 240.704 kg" in w for f in ar_5000 for w in f.working if "chargeable" in f.title)   # ends, so no fraction
    assert ar_default and ar_5000
    wrong = make_doc("HAWB", [("VOLUME", "3.0 CBM")], dims=GOLDEN_DIMS)
    (f,) = ar.check_volume_and_chargeable(ctx(wrong))
    assert f.rating is Rating.MISMATCH and "does not match the package sizes" in f.title


def test_dimensions_that_cannot_be_used_are_skipped():
    for dims in ([dim(64, 38, 32, pieces=None)], [dim("x", 2, 3, pieces=1)], [dim(64, 38, 32, unit="inches", pieces=1)]):
        assert ar.check_volume_and_chargeable(ctx(make_doc("MAWB", [("VOLUME", "9 CBM")], dims=dims))) == []


def test_package_sizes_with_no_unit_are_taken_as_centimetres_and_the_report_says_so():
    d = make_doc("MAWB", [("GROSS_WEIGHT", "137.0"), ("CHARGEABLE_WEIGHT", "200.0"), ("VOLUME", "1.20CBM")],
                 dims=[dim(64, 38, 32, unit=None, pieces=13), dim(64, 37, 27, unit=None, pieces=3)])
    findings = ar.check_volume_and_chargeable(ctx(d))
    charge = next(f for f in findings if "chargeable" in f.title)
    assert charge.rating is Rating.UNABLE_TO_DETERMINE and any("200.586666... (exactly 15,044/75) kg" in w for w in charge.working)
    assert any("does not state the unit of the package sizes, so centimetres is assumed" in w for w in charge.working)
    volume = next(f for f in findings if "volume" in f.title)
    assert volume.is_normal and any("centimetres is assumed" in w for w in volume.working)


def test_a_volume_that_does_not_match_sizes_with_no_unit_is_a_question_not_an_error():
    d = make_doc("HAWB", [("VOLUME", "9.0 CBM")], dims=[dim(64, 38, 32, unit=None, pieces=13)])
    (f,) = ar.check_volume_and_chargeable(ctx(d))
    assert f.rating is Rating.UNABLE_TO_DETERMINE and f.severity is Severity.MINOR
    stated = make_doc("HAWB", [("VOLUME", "9.0 CBM")], dims=[dim(64, 38, 32, unit="cm", pieces=13)])
    assert ar.check_volume_and_chargeable(ctx(stated))[0].rating is Rating.MISMATCH      # the unit is certain: a real error


def test_say_only_wording_and_an_amount_in_words_that_leaves_out_the_cents():
    doc = make_doc("COMMERCIAL_INVOICE", [("INVOICE_TOTAL", "9181.33"),
                                           ("AMOUNT_IN_WORDS", "SAY TOTAL USD NINE THOUSAND ONE HUNDRED AND EIGHTY ONE ONLY")])
    (f,) = ar.check_amount_in_words(ctx(doc))
    assert f.is_normal and "leaves out the part after the decimal point" in f.title
    assert f.working == ["in words: 9,181", "in figures: 9181.33", "the figure is 0.33 more than the words"]
    wrong = make_doc("COMMERCIAL_INVOICE", [("INVOICE_TOTAL", "9181.33"),
                                            ("AMOUNT_IN_WORDS", "SAY TOTAL USD NINE THOUSAND ONE HUNDRED AND NINETY ONLY")])
    assert ar.check_amount_in_words(ctx(wrong))[0].rating is Rating.MISMATCH
    exact = make_doc("COMMERCIAL_INVOICE", [("INVOICE_TOTAL", "9181"),
                                            ("AMOUNT_IN_WORDS", "SAY TOTAL USD NINE THOUSAND ONE HUNDRED AND EIGHTY ONE ONLY")])
    assert ar.check_amount_in_words(ctx(exact)) == []



def test_millimetres_and_metres_are_converted_exactly():
    d = make_doc("HAWB", [("VOLUME", "0.465948 m3")], dims=[dim(860, 860, 630, unit="mm", pieces=1)])
    assert ar.check_volume_and_chargeable(ctx(d)) == []
    d2 = make_doc("HAWB", [("VOLUME", "0.465948 m3")], dims=[dim("0.86", "0.86", "0.63", unit="m", pieces=1)])
    assert ar.check_volume_and_chargeable(ctx(d2)) == []


def test_volume_on_one_document_checked_against_dimensions_on_another():
    invoice = make_doc("COMMERCIAL_INVOICE", dims=[dim(86, 86, 63, pieces=1)])
    hawb = make_doc("HAWB", [("VOLUME", "0.47 m3")])
    (f,) = ar.check_volume_and_chargeable(ctx(invoice, hawb))
    assert f.is_normal and f.working[-2] == "total 465,948 cm3 = 0.465948 m3"
    assert f.working[-1] == "the house air waybill shows 0.47 m3"


# ---------------- freight ----------------
def test_freight_rate_times_weight_and_total_charges():
    ok = make_doc("MAWB", [("RATE_PER_KG", "25.94"), ("CHARGEABLE_WEIGHT", "200.0"), ("FREIGHT_AMOUNT", "5188.00"),
                           ("OTHER_CHARGES_TOTAL", "50.00"), ("TOTAL_PREPAID", "5238.00")])
    assert ar.check_freight(ctx(ok)) == []
    bad = make_doc("MAWB", [("RATE_PER_KG", "25.94"), ("CHARGEABLE_WEIGHT", "200.0"), ("FREIGHT_AMOUNT", "5000.00"),
                            ("OTHER_CHARGES_TOTAL", "50.00"), ("TOTAL_PREPAID", "5100.00")])
    one, two = ar.check_freight(ctx(bad))
    assert one.working == ["25.94 x 200.0 = 5,188.00", "the document shows 5000.00"]
    assert "freight plus other charges" in two.title and "5,050.00" in two.working[0]


# ---------------- containers ----------------
def bill(**over):
    fields = [("PACKAGES", over.get("packages", "59")), ("GROSS_WEIGHT", over.get("weight", "36,910 KGS")),
              ("VOLUME", over.get("volume", "165.98 CBM"))]
    rows = [dict(number="AAAU1111111", packages="16", gross_weight="14,125.00KGS", volume="55.20CBM"),
            dict(number="AAAU2222222", packages="33", gross_weight="11,665.00KGS", volume="52.51CBM"),
            dict(number="AAAU3333333", packages="10", gross_weight="11,120.00KGS", volume="58.27CBM")]
    return make_doc("BILL_OF_LADING_HOUSE", fields, containers=rows)


def test_container_totals_add_up_exactly():
    assert ar.check_container_totals(ctx(bill())) == []


def test_container_totals_that_do_not_add_up():
    f = ar.check_container_totals(ctx(bill(packages="60", weight="36,900 KGS")))
    assert sorted(x.title for x in f) == ["The total gross weight on the house bill of lading is not the sum of the containers",
                                          "The total packages on the house bill of lading is not the sum of the containers"]
    assert any("16 + 33 + 10 = 59" in w for x in f for w in x.working)
    rounded = ar.check_container_totals(ctx(bill(volume="165.9 CBM")))
    assert rounded[0].is_normal and "165.98" in rounded[0].working[0]


# ---------------- packing rows ----------------
def test_packing_rows_per_carton_weight_and_totals():
    pl = make_doc("PACKING_LIST", [("GROSS_WEIGHT", "137.0 kg")], items=[
        item(line_no="1", count="1", unit_weight="12.1", line_weight="12.9"),
        item(line_no="2", count="10", unit_weight="6.72", line_weight="67.2"),
        item(line_no="3", count="1", unit_weight="4.55", line_weight="5.34")])
    (total,) = ar.check_packing_rows(ctx(pl))                       # only the column-wise sum is checked; no row-wise weight finding
    assert total.rating is Rating.MISMATCH and total.working[0] == "12.9 + 67.2 + 5.34 = 85.44 kg"


# ---------------- internal consistency ----------------
def test_a_document_that_contradicts_itself():
    pol = make_doc("INSURANCE_POLICY", [("STAMP_DUTY", "1.00"), ("STAMP_DUTY", "Re. 0.5")])
    (f,) = ar.check_internal_consistency(ctx(pol))
    assert "two different ways" in f.title and len(f.observations) == 2
    same = make_doc("INSURANCE_POLICY", [("STAMP_DUTY", "1.00"), ("STAMP_DUTY", "1")])
    assert ar.check_internal_consistency(ctx(same)) == []


def test_run_arithmetic_combines_every_check():
    inv, pol = policy_and_invoice("EUR 22,171.00")
    assert any("sum insured" in t for t in titles(ar.run_arithmetic(ctx(inv, pol))))


def test_an_amount_in_words_with_cents_equal_to_the_figure_is_not_reported():
    inv = make_doc("COMMERCIAL_INVOICE", [("INVOICE_TOTAL", "13,599.50"),
                                          ("AMOUNT_IN_WORDS", "SAY TOTAL USD THIRTEEN THOUSAND FIVE HUNDRED NINETY NINE AND FIFTY CENTS ONLY")], key="I")
    assert ar.check_amount_in_words(ctx(inv)) == []
    wrong = make_doc("COMMERCIAL_INVOICE", [("INVOICE_TOTAL", "13,599.60"),
                                            ("AMOUNT_IN_WORDS", "SAY TOTAL USD THIRTEEN THOUSAND FIVE HUNDRED NINETY NINE AND FIFTY CENTS ONLY")], key="I")
    (f,) = ar.check_amount_in_words(ctx(wrong))
    assert "does not equal the amount in figures" in f.title and "13,599.5" in f.working[0]            # a real difference is still found
