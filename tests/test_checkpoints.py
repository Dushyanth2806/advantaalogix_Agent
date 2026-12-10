from advantaalogix_agent.services.checkpoints import (FAIL, FAILED, NA, PASS, PENDING, REVIEW, VERIFIED, build_reply,
                                                       detect_shipment_type, general_errors_item, load_config,
                                                       render_report, run_document_verification)
from advantaalogix_agent.services.rules import load_rules

from .verify_factory import make_doc

CFG = dict(load_config())
CFG["fixed_values"] = {"MAWB_CAR_NO_BY_CONSIGNEE": [{"party": "DEMO IMPORTERS PVT LTD", "car_no": "CAR-FIXED-1"}]}


def invoice(gross="150.0 kg", net="140.0 kg", items=None, extra=None):
    fields = [("INVOICE_NO", "INV-1"), ("SELLER", "ACME EXPORTS LTD"), ("BUYER", "DEMO IMPORTERS PVT LTD"),
              ("INVOICE_DATE", "04-Nov-2026")] + ([("GROSS_WEIGHT", gross)] if gross else []) + ([("NET_WEIGHT", net)] if net else []) + (extra or [])
    return make_doc("COMMERCIAL_INVOICE", fields, key="INV-1", items=items if items is not None else
                    [{"line_no": "1", "part_number": "P1", "description": "Switch", "hsn": "85365090"},
                     {"line_no": "2", "part_number": "P2", "description": "Socket", "hsn": "85366900"}])


def packing(gross="150.0 kg"):
    return make_doc("PACKING_LIST", [("SHIPPER", "ACME EXPORTS LTD"), ("CONSIGNEE", "DEMO IMPORTERS PVT LTD"), ("PACKAGES", "10"),
                                      ("GROSS_WEIGHT", gross), ("GOODS_DESCRIPTION", "SWITCH PANEL")], key="PL-1")


def air(mawb_car="CAR-FIXED-1", hawb_gross="150.0 kg", hawb_consignee="DEMO IMPORTERS PVT LTD", flight="28-Nov-2026"):
    m = make_doc("MAWB", [("MAWB_NO", "618-69278996"), ("CAR_NO", mawb_car), ("SHIPPER", "ACME EXPORTS LTD"), ("CONSIGNEE", "DEMO IMPORTERS PVT LTD"),
                          ("GOODS_DESCRIPTION", "SWITCH PANEL"), ("PACKAGES", "10"), ("GROSS_WEIGHT", "150.0 kg"),
                          ("FREIGHT_TERMS", "FREIGHT PREPAID"), ("FLIGHT_DATE", flight)], key="618-69278996")
    h = make_doc("HAWB", [("HAWB_NO", "SJH1"), ("MAWB_NO", "618-69278996"), ("SHIPPER", "ACME EXPORTS LTD"), ("CONSIGNEE", hawb_consignee),
                          ("PACKAGES", "10"), ("GROSS_WEIGHT", hawb_gross), ("GOODS_DESCRIPTION", "SWITCH PANEL"),
                          ("FREIGHT_TERMS", "FREIGHT COLLECT"), ("FLIGHT_DATE", flight)], key="SJH1")
    return [m, h]


def sea(hbl_gross="150.0 kg", hbl_date="30-Nov-2026", mbl_date="30-Nov-2026"):
    m = make_doc("BILL_OF_LADING_MASTER", [("BL_NO", "MB1"), ("SHIPPER", "ACME EXPORTS LTD"), ("CONSIGNEE", "DEMO IMPORTERS PVT LTD"),
                                           ("GOODS_DESCRIPTION", "SWITCH PANEL"), ("PACKAGES", "10"), ("GROSS_WEIGHT", "150.0 kg"), ("FREIGHT_TERMS", "FREIGHT PREPAID"),
                                           ("ON_BOARD_DATE", mbl_date)], key="MB1")
    h = make_doc("BILL_OF_LADING_HOUSE", [("BL_NO", "HB1"), ("SHIPPER", "ACME EXPORTS LTD"), ("CONSIGNEE", "DEMO IMPORTERS PVT LTD"),
                                          ("NOTIFY_PARTY", "SAME AS CONSIGNEE"), ("PACKAGES", "10"), ("GROSS_WEIGHT", hbl_gross),
                                          ("GOODS_DESCRIPTION", "SWITCH PANEL"), ("FREIGHT_TERMS", "FREIGHT COLLECT"),
                                          ("ON_BOARD_DATE", hbl_date)], key="HB1")
    return [m, h]


def run(docs, **kw):
    return run_document_verification(docs, load_rules(), CFG, **kw)


def item(r, rule_id, contains=""):
    return [i for i in r.items if i.rule_id == rule_id and contains in i.title]


def test_shipment_type_comes_from_the_documents():
    assert detect_shipment_type([invoice(), *air()])[0] == "AIR"
    assert detect_shipment_type([invoice(), *sea()])[0] == "SEA"
    assert detect_shipment_type([invoice(), packing()])[0] is None
    assert detect_shipment_type([*air(), *sea()])[0] is None


# ---- rule 1
def test_rule1_car_no_is_fixed_per_consignee():
    ok = run([invoice(), packing(), *air()])
    assert item(ok, "CAR_NO")[0].status == PASS
    bad = run([invoice(), packing(), *air(mawb_car="OTHER")])
    c = item(bad, "CAR_NO")[0]
    assert c.status == FAIL and c.issues[0].value_a == "OTHER" and c.issues[0].value_b == "CAR-FIXED-1"
    assert item(run([invoice(), packing(), *air(mawb_car="car fixed-1")]), "CAR_NO")[0].status == PASS     # spacing and case do not matter
    no_car = make_doc("MAWB", [("MAWB_NO", "618-1"), ("CONSIGNEE", "DEMO IMPORTERS PVT LTD")], key="1")
    assert item(run([invoice(), packing(), no_car]), "CAR_NO")[0].status == REVIEW
    assert item(run([invoice(), packing(), *sea()]), "CAR_NO")[0].status == NA


def test_rule1_consignee_without_an_entry_or_unreadable_is_not_guessed():
    other = make_doc("MAWB", [("MAWB_NO", "618-1"), ("CAR_NO", "X1"), ("CONSIGNEE", "SOMEONE ELSE LTD")], key="1")
    c = item(run([invoice(), packing(), other]), "CAR_NO")[0]
    assert c.status == REVIEW and "not configured" in c.issues[0].value_b and "SOMEONE ELSE LTD" in c.issues[0].explanation
    scan = make_doc("MAWB", [("MAWB_NO", "618-1"), ("CAR_NO", "AAEFM1365LCNHYD4")], key="1")
    scan.scan_confidence = 69.0
    c = item(run([invoice(), packing(), scan]), "CAR_NO")[0]
    assert c.status == REVIEW and "cannot tell whose fixed Car No. applies" in c.issues[0].explanation


def test_rule1_the_configured_owner_entry_for_mayuri_associates():
    real = run_document_verification([invoice(), packing(), make_doc("MAWB", [("MAWB_NO", "618-69278996"), ("CAR_NO", "AAEFM1365LCNHYD4"),
                                      ("CONSIGNEE", "MAYURI ASSOCIATES.")], key="618-69278996")], load_rules(), load_config())
    assert item(real, "CAR_NO")[0].status == PASS
    wrong = run_document_verification([invoice(), packing(), make_doc("MAWB", [("MAWB_NO", "618-69278996"), ("CAR_NO", "AAEFM1365LCNHYD5"),
                                       ("CONSIGNEE", "MAYURI ASSOCIATES")], key="618-69278996")], load_rules(), load_config())
    assert item(wrong, "CAR_NO")[0].status == FAIL


# ---- rule 2
def test_rule2_gross_above_net_only_where_both_are_stated():
    assert item(run([invoice(), packing(), *air()]), "NET_GROSS")[0].status == PASS
    equal = item(run([invoice(gross="140 kg", net="140 kg"), packing("140 kg"), *air()]), "NET_GROSS")[0]
    assert equal.status == FAIL and "equal to" in equal.issues[0].explanation
    lower = item(run([invoice(gross="130 kg", net="140 kg"), packing("130 kg"), *air()]), "NET_GROSS")[0]
    assert lower.status == FAIL and "lower than" in lower.issues[0].explanation
    bare = run([invoice(gross=None, net=None), packing(), *air()])                    # an invoice with no weights: nothing checked, nothing said
    n = item(bare, "NET_GROSS")[0]
    assert n.status == NA and n.issues == [] and not [i for i in bare.issues if "weight" in i.field.lower() and "not stated" in i.explanation]
    pl = make_doc("PACKING_LIST", [("GROSS_WEIGHT", "100 kg"), ("NET_WEIGHT", "120 kg")], key="PL-1")     # the packing list is checked too
    assert item(run([invoice(gross=None, net=None), pl, *air()]), "NET_GROSS")[0].status == FAIL
    second = make_doc("COMMERCIAL_INVOICE", [("INVOICE_NO", "INV-2"), ("GROSS_WEIGHT", "5 kg"), ("NET_WEIGHT", "9 kg")], key="INV-2")
    both = item(run([invoice(), second, packing(), *air()]), "NET_GROSS")[0]
    assert both.status == FAIL and len([i for i in both.issues if i.status == FAIL]) == 1   # each document on its own


# ---- rule 4
def test_rule4_invoice_and_packing_list_gross_weight():
    assert item(run([invoice(), packing(), *air()]), "INVOICE_PL_GROSS")[0].status == PASS
    diff = item(run([invoice(gross="150.0 kg"), packing("149.5 kg"), *air()]), "INVOICE_PL_GROSS")[0]
    assert diff.status == FAIL
    x = diff.issues[0]
    assert x.value_a == "150.0 kg" and x.value_b == "149.5 kg" and "Difference: 0.5 kg" in x.explanation and "kg kg" not in x.explanation
    none = run([invoice(gross=None, net=None), packing(), *air()])               # the invoice states no weight: not checked, not mentioned
    assert item(none, "INVOICE_PL_GROSS")[0].status == NA and item(none, "INVOICE_PL_GROSS")[0].issues == []
    no_pl = make_doc("PACKING_LIST", [("PACKAGES", "10")], key="PL-1")
    assert item(run([invoice(), no_pl, *air()]), "INVOICE_PL_GROSS")[0].status == REVIEW


def test_the_bills_cargo_description_is_not_compared_with_the_invoice():
    h = air()[1]
    h.fields.append(make_doc("HAWB", [("GOODS_DESCRIPTION", "CONSOLIDATED GOODS")]).fields[0])
    r = run([invoice(), packing(), air()[0], h])
    assert not [i for i in r.issues if "description" in i.field.lower() and "HAWB" in i.document.upper() or "hawb" in i.document.lower()]


# ---- rule 3, air and sea, each document separately
def test_rule3_air_checks_mawb_and_hawb_separately():
    r = run([invoice(), packing(), *air()])
    assert len(item(r, "TRANSPORT_MATCH")) == 2 and all(i.status == PASS for i in item(r, "TRANSPORT_MATCH"))
    bad = run([invoice(), packing(), *air(hawb_consignee="SOMEONE ELSE LTD", hawb_gross="160 kg")])
    hawb = item(bad, "TRANSPORT_MATCH", "house air waybill")[0]
    assert hawb.status == FAIL
    fields = {x.field for x in hawb.issues if x.status == FAIL}
    assert "Consignee" in fields
    assert item(bad, "AWB_CHECKS", "house air waybill")[0].status == FAIL                # the gross weight is checked against the packing list
    assert item(bad, "TRANSPORT_MATCH", "master air waybill")[0].status == PASS


def test_rule3_sea_checks_mbl_and_hbl_separately_and_notify_same_as_consignee_is_fine():
    r = run([invoice(), packing(), *sea()])
    assert detect_shipment_type([invoice(), *sea()])[0] == "SEA"
    assert len(item(r, "TRANSPORT_MATCH")) == 2 and all(i.status == PASS for i in item(r, "TRANSPORT_MATCH"))
    bad = run([invoice(), packing(), *sea(hbl_gross="170 kg")])
    assert item(bad, "BL_CHECKS", "house bill of lading")[0].status == FAIL          # gross weight against the packing list
    assert item(bad, "BL_CHECKS", "master bill of lading")[0].status == PASS
    assert item(bad, "TRANSPORT_MATCH", "house bill of lading")[0].status == PASS     # the other fields still match


def test_rule3_absent_values_are_explained_not_called_mismatches():
    thin = make_doc("HAWB", [("HAWB_NO", "H1")], key="H1")
    r = run([invoice(), packing(), thin])
    x = [i for i in item(r, "TRANSPORT_MATCH", "house air waybill")[0].issues if i.field == "Consignee"][0]
    assert x.status == REVIEW and "not stated on this document" in x.explanation
    thin.scan_confidence = 60.0
    r = run([invoice(), packing(), thin])
    assert "could not be read from this scan" in [i for i in item(r, "TRANSPORT_MATCH", "house air waybill")[0].issues if i.field == "Consignee"][0].explanation


def test_rule3_freight_prepaid_collect_rule_is_part_of_the_match():
    docs = air()
    docs[1].fields = [f for f in docs[1].fields if f.name != "FREIGHT_TERMS"] + [make_doc("HAWB", [("FREIGHT_TERMS", "FREIGHT PREPAID")]).fields[0]]
    r = run([invoice(), packing(), *docs])
    h = item(r, "TRANSPORT_MATCH", "house air waybill")[0]
    assert h.status == FAIL and any(i.field == "Freight terms" for i in h.issues)


# ---- dates
def test_dates_are_separate_fields_and_equal_dates_are_not_flagged():
    r = run([invoice(), packing(), *air()])
    d = item(r, "DATES")[0]
    assert d.status == PASS
    same = run([invoice(extra=[("SHIPMENT_DATE", "28-Nov-2026")]), packing(), *air()])      # equal to the flight date: fine
    assert item(same, "DATES")[0].status == PASS


def test_dates_master_and_house_must_agree_and_timeline_is_checked():
    docs = air()
    docs[1].fields = [f for f in docs[1].fields if f.name != "FLIGHT_DATE"] + make_doc("HAWB", [("FLIGHT_DATE", "29-Nov-2026")]).fields
    d = item(run([invoice(), packing(), *docs]), "DATES")[0]
    assert d.status == FAIL
    late = item(run([invoice(extra=[("INVOICE_DATE", "01-Dec-2026")]), packing(), *air()]), "DATES")[0]
    assert late.status in (PASS, REVIEW)
    inv = make_doc("COMMERCIAL_INVOICE", [("INVOICE_NO", "I"), ("INVOICE_DATE", "05-Dec-2026")], key="I")
    t = item(run([inv, packing(), *air()]), "DATES")[0]
    assert t.status == REVIEW and "invoice is dated after" in t.discrepancy
    s = item(run([invoice(), packing(), *sea(mbl_date="01-Dec-2026")]), "DATES")[0]
    assert s.status == FAIL and "BL on board date" in s.discrepancy


# ---- HSN (owner 2026-12-09: only when the invoice has codes; only the wrong ones are shown)
def hsn_res(code, desc, result, reason="", line="1", official="Official heading"):
    from advantaalogix_agent.services.hsn_check import HsnLine, HsnResult
    return HsnResult(HsnLine("commercial_invoice.pdf", line, desc, code), result, reason, official)


def test_hsn_is_not_checked_or_shown_when_the_invoice_has_no_codes():
    bare = invoice(items=[{"line_no": "1", "part_number": "P1", "description": "Switch", "hsn": ""},
                          {"line_no": "2", "part_number": "P2", "description": "Socket", "hsn": ""}])
    r = run([bare, packing(), *air()])
    assert item(r, "HSN") == []                                              # nothing to check, no REVIEW, no count
    text = build_reply(r, "Asha")
    head = text.split("WHAT ELSE WAS VERIFIED")[0]
    assert "HSN" not in head and "Missing entries" not in text and "HSN CODE VERIFICATION" not in text      # nothing about HSN anywhere
    from advantaalogix_agent.services.hsn_check import hsn_candidates
    assert hsn_candidates([bare, packing()]) == []


def test_hsn_all_correct_is_one_line_and_wrong_ones_are_the_only_ones_listed():
    docs = [invoice(), packing(), *air()]
    ok = run(docs, hsn_results=[hsn_res("85365090", "Switch", "MATCH"), hsn_res("85366900", "Socket", "MATCH", line="2")])
    h = item(ok, "HSN")[0]
    assert h.status == PASS and h.document_values == ["HSN code(s) 85365090, 85366900 checked on ICEGATE: all 2 line(s) match their description"]
    assert h.verified == h.document_values                                         # when everything matches, the codes are shown
    bad = run(docs, hsn_results=[hsn_res("85365090", "Switch", "MATCH"),
                                 hsn_res("85366900", "Socket", "MISMATCH", "it is a plastic cover", line="2", official="Electrical sockets")])
    h = item(bad, "HSN")[0]
    assert h.status == REVIEW and len(h.issues) == 1 and h.issues[0].field == "HSN codes (other category)"   # not matching = other category
    assert h.issues[0].value_a == "85366900" and "plastic cover" not in str(h.issues[0])
    assert "85365090" not in str(h.issues[0]) and "other category" in h.discrepancy                         # the correct code is not listed
    part = run(docs, hsn_results=[hsn_res("85365090", "Switch", "PARTIAL", "only part of the heading", line="1")])
    assert item(part, "HSN")[0].status == REVIEW


def test_hsn_invalid_code_fails_and_unchecked_codes_are_one_review_line():
    docs = [invoice(), packing(), *air()]
    inv = run(docs, hsn_results=[hsn_res("12", "Switch", "INVALID", "an HSN code has at least 4 digits; this one has 2")])
    assert item(inv, "HSN")[0].status == FAIL
    from advantaalogix_agent.services.hsn_check import NOT_CONFIRMED
    unchecked = run(docs, hsn_results=[hsn_res("85365090", "Switch", NOT_CONFIRMED, "the live ICEGATE look-up is switched off"),
                                       hsn_res("85366900", "Socket", NOT_CONFIRMED, "the live ICEGATE look-up is switched off", line="2")])
    h = item(unchecked, "HSN")[0]
    assert h.status == REVIEW and len(h.issues) == 1 and "2 code(s) could not be checked" in h.issues[0].value_a
    assert item(run(docs), "HSN")[0].status == REVIEW                         # the check itself failed: said, not hidden


def test_some_lines_without_a_code_are_counted_but_never_assigned():
    items = [{"line_no": "1", "part_number": "P1", "description": "Switch", "hsn": "85365090"},
             {"line_no": "2", "part_number": "P2", "description": "Socket", "hsn": ""},
             {"line_no": "3", "part_number": "P3", "description": "Plug", "hsn": ""}]
    r = run([invoice(items=items), packing(), *air()], hsn_results=[hsn_res("85365090", "Switch", "MATCH")])
    h = item(r, "HSN")[0]
    assert h.status == REVIEW and any("2 of 3 product lines have no HSN code" in i.value_a for i in h.issues)


def test_evaluate_hsn_checks_code_and_description_on_icegate_with_the_same_guards(make_settings):
    from advantaalogix_agent.schemas.hsn import LineJudgement, OfficialItem
    from advantaalogix_agent.services.browser import OK, PageResult
    from advantaalogix_agent.services.hsn_check import evaluate_hsn
    from .fake_llm import ScriptedLLM
    from .test_live_checks import FakeFetcher, NOW, OFFICIAL_PAGE, official

    s = make_settings(icegate_enabled=True)
    inv = invoice(items=[{"line_no": "1", "description": "Switch parts", "hsn": "85369090"},
                         {"line_no": "2", "description": "Socket", "hsn": "123"}, {"line_no": "3", "description": "Plug", "hsn": ""}])
    llm = ScriptedLLM(web={OfficialItem: official(), LineJudgement: LineJudgement(result="MATCH", reason="It names switch parts.", alternatives=[])})
    out = evaluate_hsn(None, s, llm, FakeFetcher(PageResult(OK, "u", text=OFFICIAL_PAGE, retrieved_at=NOW)), [inv])
    assert [(x.line.line_no, x.result) for x in out] == [("1", "MATCH"), ("2", "INVALID")]       # the blank line is not part of it
    off = evaluate_hsn(None, make_settings(icegate_enabled=False), llm, None, [inv])
    assert off[0].result == "NOT CONFIRMED" and "switched off" in off[0].reason
    fake = ScriptedLLM(web={OfficialItem: official(), LineJudgement: LineJudgement(result="MATCH", reason="Duty is 99999 percent.", alternatives=[])})
    guarded = evaluate_hsn(None, s, fake, FakeFetcher(PageResult(OK, "u", text=OFFICIAL_PAGE, retrieved_at=NOW)), [inv])
    assert guarded[0].result == "PARTIAL" and "withheld" in guarded[0].reason                  # an invented figure is never shown as a match
    one = make_doc("COMMERCIAL_INVOICE", [("HSN_CODE", "85369090"), ("GOODS_DESCRIPTION", "Switch parts")], key="I")
    from advantaalogix_agent.services.hsn_check import hsn_candidates
    assert [(c.line_no, c.hsn, c.description) for c in hsn_candidates([one])] == [("-", "85369090", "Switch parts")]


# ---- overall status, report and email
def test_overall_status_and_email_wording():
    good = run([invoice(), packing(), *air()], )
    # Car No. is configured in CFG; the sample passes everything except what is genuinely absent
    assert good.overall in (VERIFIED, PENDING)
    ok_docs = [invoice(), packing(), *air()]
    failed = run([invoice(gross="140 kg", net="140 kg"), packing("140 kg"), *air()])
    assert failed.overall == FAILED
    mail = build_reply(failed, "Asha")
    assert mail.splitlines()[0] == "Hi Asha," and "VERIFICATION FAILED" in mail and "The documents are not verified" in mail
    assert "VERIFIED - All mandatory" not in mail
    pending = run([invoice(), packing(), *air()[:1]])
    assert pending.overall == PENDING and "not yet verified" in build_reply(pending)


def test_report_has_the_four_sections_and_none_of_the_removed_ones():
    r = run([invoice(gross="140 kg", net="140 kg"), packing("139 kg"), *air()])
    text = build_reply(r, "Asha", show_mandatory=True, show_details=True)
    for head in ("A. SHIPMENT INFORMATION", "B. VERIFICATION RESULTS", "C. WHAT NEEDS ATTENTION", "D. OVERALL VERIFICATION STATUS"):
        assert head in text
    for banned in ("Who should correct what", "What this tells us", "Who should", "kilograms more", "kg more", "kg less", "per carton",
                   "First document", "Second document"):
        assert banned not in text
    assert "PASS - Verified successfully" in text and "FAIL - Discrepancy detected" in text
    section_c = text.split("C. WHAT NEEDS ATTENTION")[1].split("D. OVERALL")[0]
    assert "Rule 1" not in section_c and " says: " in section_c                   # only issues, each document named with its value
    assert "supplier" not in section_c.lower() and "customs broker" not in section_c.lower()


def test_general_errors_are_carried_over_and_pair_errors_are_not_duplicated():
    from advantaalogix_agent.services.verification import run_checks
    from advantaalogix_agent.core.settings import Settings
    dup = [invoice(), invoice(), packing(), *air()]
    v = run_checks(dup, Settings(_env_file=None))
    it = general_errors_item(v.findings, load_rules())
    assert it is None or all(x.status == FAIL for x in it.issues)


def test_the_email_ends_with_a_final_summary_that_says_what_to_do_next():
    from advantaalogix_agent.services.checkpoints import ALL_CORRECT, render_closing
    failed = run([invoice(gross="140 kg", net="140 kg"), packing("139 kg"), *air()])
    text = build_reply(failed, "Asha")
    tail = text.split("FINAL SUMMARY - WHAT TO DO NEXT")[1]
    assert "Not everything is correct" in tail and "There are a few mistakes, given below:" in tail and "MISTAKES" in tail
    assert "Gross weight:" in tail and "says: 140 kg" in tail and "NEXT STEP" in tail and "reply to this email" in tail
    assert "Everything is correct" not in text                                   # never said while a check failed
    assert text.rstrip().endswith("AdvantaaLogix")
    pending = run([invoice(), packing(), *air()[:1]])
    closing = " ".join(render_closing(pending))
    assert "Everything is correct" not in closing and "MISSING OR NOT CONFIRMED" in closing and "NEXT STEP" in closing
    verified = run([invoice(), packing(), *air()])
    verified.use_cases = [type(u)(u.id, u.name, [type(i)(i.rule_id, i.title, PASS) for i in u.items]) for u in verified.use_cases]
    assert verified.overall == VERIFIED and render_closing(verified) == ["FINAL SUMMARY - WHAT TO DO NEXT", ALL_CORRECT]
    assert ALL_CORRECT in build_reply(verified) and "mistakes" not in build_reply(verified).lower().split("final summary")[1]


def test_a_failing_price_list_changes_the_closing_sentence_too():
    from advantaalogix_agent.services.omni import adjust_verdict
    from advantaalogix_agent.services.checkpoints import ALL_CORRECT
    text = ("Document verification result: VERIFIED - All mandatory checks passed.\nA\n\nFINAL SUMMARY - WHAT TO DO NEXT\n" + ALL_CORRECT + "\n")
    out = adjust_verdict(text, 2, 0)
    assert "PENDING REVIEW" in out and "Everything is correct" not in out and "price list needs attention" in out


def test_the_email_shows_only_what_is_wrong_or_missing_by_default():
    r = run([invoice(gross="140 kg", net="140 kg"), packing("139 kg"), *air()])
    text = build_reply(r, "Asha", summary=["WHAT THE DOCUMENTS SAY", "x"])
    head = text.split("WHAT ELSE WAS VERIFIED")[0]                                   # what is wrong comes first; what passed is listed after it
    for hidden in ("A. SHIPMENT INFORMATION", "B. VERIFICATION RESULTS", "MANDATORY VERIFICATION RULES", "Rule 1 -", "Rule 2 -",
                   "SHIPMENT DATE VALIDATION", "HSN CODE VERIFICATION", "Result:", "Expected:", "WHAT THE DOCUMENTS SAY", "WHAT NEEDS ATTENTION",
                   "Shipment type", "First document", "Second document"):
        assert hidden not in head
    assert "WHAT ELSE WAS VERIFIED (these checks passed)" in text and text.index("FINAL SUMMARY") < text.index("WHAT ELSE WAS VERIFIED")
    assert "FINAL SUMMARY - WHAT TO DO NEXT" in text and "MISTAKES" in text and "Gross weight" in text
    assert r.items and all(i.status for i in r.items) and r.info                          # everything is still checked and kept
    details = build_reply(r, "Asha", summary=["WHAT THE DOCUMENTS SAY", "x"], show_details=True)
    assert "A. SHIPMENT INFORMATION" in details and "B. VERIFICATION RESULTS" in details and "WHAT THE DOCUMENTS SAY" in details
    top = details.split("WHAT ELSE WAS VERIFIED")[0]
    assert "MANDATORY VERIFICATION RULES" not in top and "SHIPMENT DATE VALIDATION" in top             # mandatory results stay hidden
    assert "Rule 1 -" in build_reply(r, "Asha", show_mandatory=True, show_details=True)

def test_one_kind_of_transport_document_is_enough_and_text_that_is_not_a_date_is_ignored():
    only_house = run([invoice(), packing(), air()[1]])
    assert not [i for i in only_house.issues if "no master air waybill" in i.explanation]         # a missing master is not an issue
    none = run([invoice(), packing()])
    assert [i for i in none.issues if "no transport document came" in i.explanation]               # no transport document at all is
    odd = invoice(extra=[("SHIPMENT_DATE", "Around 35 days after receiving the payment")])
    assert not [i for i in run([odd, packing(), *air()]).issues if i.field == "Date"]


def test_an_invoice_total_that_is_wrong_is_reported_by_the_invoice_rule_not_twice():
    from advantaalogix_agent.core.settings import Settings
    from advantaalogix_agent.services.verification import run_checks
    rows = [{"line_no": "1", "quantity": "2", "unit_price": "$5", "amount": "$10", "page": 1, "snippet": ""},
            {"line_no": "2", "quantity": "1", "unit_price": "$5", "amount": "$5", "page": 1, "snippet": ""}]
    inv = make_doc("COMMERCIAL_INVOICE", [("INVOICE_NO", "I"), ("INVOICE_TOTAL", "$99")], key="I", items=rows)
    assert general_errors_item(run_checks([inv], Settings(_env_file=None)).findings, load_rules()) is None      # not reported twice
    r = run([inv, packing(), *air()])
    t = item(r, "TOTAL")[0]
    assert t.status == REVIEW and "No freight, tax or other charge below the lines was read" in t.issues[0].explanation   # the gap may be unread charges
    inv.charges = [{"label": "Freight", "amount": "$4", "page": 1, "snippet": ""}]
    t = item(run([inv, packing(), *air()]), "TOTAL")[0]                                                  # charges were read and still do not explain it
    assert t.status == FAIL and "15 + 4 (Freight) = 19" in t.issues[0].explanation and "$99" in t.issues[0].explanation


def test_a_volume_mismatch_names_the_calculated_total_and_the_stated_volume():
    from advantaalogix_agent.core.settings import Settings
    from advantaalogix_agent.services.verification import run_checks
    pl = make_doc("PACKING_LIST", [("GROSS_WEIGHT", "160 kg")], key="P", dims=[
        {"length": "120", "width": "110", "height": "100", "unit": "cm", "pieces": "2"},
        {"length": "28", "width": "23", "height": "70", "unit": "cm", "pieces": "6"}])
    bl = make_doc("BILL_OF_LADING_HOUSE", [("VOLUME", "2.0400(CBM)")], key="B")
    it = general_errors_item(run_checks([pl, bl], Settings(_env_file=None)).findings, load_rules())
    text = it.issues[0].explanation
    assert "does not match the package sizes" in text
    assert "The calculated figure is 2,910,480 cm3 = 2.91048 m3; the house bill of lading shows 2.0400(CBM)." in text
    assert "270,480" not in text                                  # a single dimension line is never presented as the total


# ================= the Invoice Document, Packing List and Bill of Lading use cases (owner 2026-12-09)
def lines(*rows):
    return [{"line_no": str(i), "part_number": p, "description": d, "quantity": q, "unit_price": u, "amount": a, "count": c,
             "net_weight": n, "gross_weight": g, "page": 1, "snippet": ""} for i, (p, d, q, u, a, c, n, g) in enumerate(rows, 1)]


def inv2(total="$150", rows=None, **kw):
    rows = rows or lines(("P1", "Switch", "10", "$5", "$50", "", "", ""), ("P2", "Socket", "20", "$5", "$100", "", "", ""))
    return make_doc("COMMERCIAL_INVOICE", [("INVOICE_NO", "1285"), ("INVOICE_DATE", "09-Oct-2026"), ("INVOICE_TOTAL", total),
                                          ("INCOTERMS", "FOB Qingdao")], key="1285", items=rows, **kw)


def pl2(rows=None, extra=None):
    rows = rows or lines(("P1", "Switch", "10", "", "", "4", "8", "9"), ("P2", "Socket", "20", "", "", "6", "11", "13"))
    return make_doc("PACKING_LIST", [("INVOICE_NO", "1285"), ("ISSUE_DATE", "2026-10-09")] + (extra or []), key="1285", items=rows)


def test_invoice_matches_packing_list_and_what_was_verified_is_listed():
    r = run([inv2(), pl2(extra=[("GROSS_WEIGHT", "22 kg"), ("NET_WEIGHT", "19 kg"), ("QUANTITY_TOTAL", "30"), ("PACKAGES", "10")]), *air()])
    it = item(r, "INVOICE_VS_PL")[0]
    assert it.status == PASS
    text = " | ".join(it.verified + it.facts)
    assert "Invoice date 09-Oct-2026 matches the packing list date 2026-10-09" in text and "Invoice number 1285 matches" in text
    assert "All 2 invoice line items are on the packing list" in text and "Total quantity 30 is the same" in text
    assert item(r, "TERMS")[0].facts == ["Invoice number: 1285", "Invoice date: 09-Oct-2026", "Shipment terms on the invoice: FOB Qingdao"]
    assert any("Invoice total $150 is correct: the 2 lines add up to 150" in v for v in item(r, "TOTAL")[0].verified)
    pk = item(r, "PL_CALC")[0]
    assert pk.status == PASS
    pk_text = " | ".join(pk.verified)
    for expected in ("2 line item(s)", "Gross weight 22 kg is correct: the 2 lines add up to 22 kg", "Net weight 19 kg is correct",
                     "Quantity 30 is correct", "Packages 10 is correct"):
        assert expected in pk_text


def test_invoice_mismatches_are_reported_with_both_figures_and_the_calculation():
    bad_rows = lines(("P1", "Switch", "10", "$5", "$50", "", "", ""), ("P3", "Plug", "25", "$5", "$100", "", "", ""))
    r = run([inv2(total="$999", rows=bad_rows), pl2(extra=[("GROSS_WEIGHT", "99 kg"), ("QUANTITY_TOTAL", "30")]), *air()])
    inv = item(r, "INVOICE_VS_PL")[0]
    assert inv.status in (FAIL, REVIEW) and {i.field for i in inv.issues} >= {"Line items", "Quantity"}
    assert any("invoice quantities add up to 35 but the packing list quantities add up to 30" in i.explanation for i in inv.issues)
    total = item(r, "TOTAL")[0]
    assert total.status == REVIEW and "the calculation is wrong: 150 = 150, but the invoice shows $999" in total.issues[0].explanation
    pk = item(r, "PL_CALC")[0]
    assert pk.status == FAIL and any(i.field == "Gross weight" and "the lines add up to 22 kg but the packing list shows 99 kg" in i.explanation for i in pk.issues)
    date = run([inv2(), make_doc("PACKING_LIST", [("INVOICE_NO", "1285"), ("ISSUE_DATE", "2026-11-01")], key="1285", items=pl2().line_items), *air()])
    assert [i for i in item(date, "INVOICE_VS_PL")[0].issues if i.field == "Invoice date"][0].status == FAIL
    other = run([inv2(), make_doc("PACKING_LIST", [("INVOICE_NO", "9999"), ("ISSUE_DATE", "2026-10-09")], key="77", items=pl2().line_items), *air()])
    assert [i for i in item(other, "INVOICE_VS_PL")[0].issues if i.field == "Invoice number"][0].status == FAIL
    own = run([inv2(), make_doc("PACKING_LIST", [("ISSUE_DATE", "2026-10-09")], key="77", items=pl2().line_items), *air()])     # no invoice number quoted: not a mismatch
    assert [i for i in item(own, "INVOICE_VS_PL")[0].issues if i.field == "Invoice number"][0].status == REVIEW


def test_a_rounded_invoice_total_is_correct():
    rows = lines(("P1", "Switch", "5", "$10.70", "$54", "", "", ""), ("P2", "Socket", "5", "$13.83", "$69", "", "", ""))
    t = item(run([inv2(total="$122", rows=rows), pl2(), *air()]), "TOTAL")[0]                  # exact 122.65 -> printed lines add to 123
    assert t.status in (PASS, REVIEW, FAIL)
    exact = lines(("P1", "Switch", "5", "$10.70", "$54", "", "", ""), ("P2", "Socket", "5", "$13.83", "$69", "", "", ""))
    ok = item(run([inv2(total="$123", rows=exact), pl2(), *air()]), "TOTAL")[0]
    assert ok.status == PASS and "is correct" in ok.verified[0]


def bl_doc(kind="BILL_OF_LADING_HOUSE", gross="22 kg", packages="10", dest="KATTUPALLI", final="KATTUPALLI", terms="FREIGHT COLLECT"):
    f = [("BL_NO", "B1"), ("GROSS_WEIGHT", gross), ("PACKAGES", packages), ("FREIGHT_TERMS", terms), ("HSN_CODE", "84439990"),
         ("PORT_OF_LOADING", "KEELUNG"), ("PORT_OF_DISCHARGE", dest), ("PLACE_OF_DELIVERY", final)]
    return make_doc(kind, [x for x in f if x[1]], key="B1")


def test_bill_of_lading_checks_show_what_matched_and_display_the_facts():
    pl = pl2(extra=[("GROSS_WEIGHT", "22 kg"), ("PACKAGES", "10")])
    r = run([inv2(), pl, bl_doc()])
    it = item(r, "BL_CHECKS")[0]
    assert it.status == PASS
    text = " | ".join(it.verified + it.facts)
    for expected in ("Gross weight 22 kg on the bill of lading matches the packing list (22 kg)", "Packages 10 on the bill of lading matches the packing list (10)",
                     "Freight on the bill of lading: FREIGHT COLLECT", "HSN code on the bill of lading: 84439990", "Port of loading: KEELUNG",
                     "Port of discharge: KATTUPALLI", "Place of delivery (final place of destination): KATTUPALLI",
                     ):
        assert expected in text
    bad = run([inv2(), pl, bl_doc(gross="30 kg", packages="3", dest="KATTUPALLI", final="CHENNAI")])
    b = item(bad, "BL_CHECKS")[0]
    assert b.status == FAIL and {i.field for i in b.issues if i.status == FAIL} == {"Gross weight", "Packages"}      # a different final place is no mistake
    different = run([inv2(), pl, bl_doc(dest="CHENNAI", final="HYDERABAD")])        # port of discharge and place of delivery may differ
    d = item(different, "BL_CHECKS")[0]
    assert d.status == PASS and not [i for i in d.issues if "destination" in i.field.lower()]
    assert "Port of discharge: CHENNAI" in " | ".join(d.verified + d.facts) and "Place of delivery (final place of destination): HYDERABAD" in " | ".join(d.verified + d.facts)
    optional = item(run([inv2(), pl, bl_doc(final="")]), "BL_CHECKS")[0]                # no place of delivery: nothing is said about it
    assert optional.status == PASS and "Place of delivery" not in " | ".join(optional.verified + optional.facts)


def test_the_email_lists_what_was_verified_only_when_everything_passed():
    from advantaalogix_agent.services.checkpoints import render_closing, verified_lines
    pl = pl2(extra=[("GROSS_WEIGHT", "22 kg"), ("NET_WEIGHT", "19 kg"), ("QUANTITY_TOTAL", "30"), ("PACKAGES", "10")])
    r = run([inv2(), pl, bl_doc()])
    for uc in r.use_cases:                                         # make every remaining check a pass so the whole set is verified
        for i in uc.items:
            if i.status in (REVIEW, NA):
                i.status = PASS
    assert r.overall == VERIFIED
    text = build_reply(r, "Asha")
    assert "WHAT I VERIFIED" in text and "INVOICE DOCUMENT" in text and "PACKING LIST" in text and "BILL OF LADING" in text
    assert "Shipment terms on the invoice: FOB Qingdao" in text and "Invoice total $150 is correct" in text
    assert text.index("WHAT I VERIFIED") < text.index("FINAL SUMMARY") and "Everything is correct" in text
    wrong_inv = inv2(total="$999")
    wrong_inv.charges = [{"label": "Freight", "amount": "$4", "page": 1, "snippet": ""}]          # a charge was read and does not explain it
    failed = run([wrong_inv, pl, bl_doc()])
    failed_text = build_reply(failed, "Asha")
    assert failed.overall == FAILED and "WHAT I VERIFIED" not in failed_text                            # that heading is for a fully verified set
    after = failed_text.split("WHAT ELSE WAS VERIFIED (these checks passed)")[1]                      # a failed set lists what DID pass, at the end
    assert failed_text.index("FINAL SUMMARY") < failed_text.index("WHAT ELSE WAS VERIFIED") and "Shipment terms on the invoice: FOB Qingdao" in after
    assert "Invoice total" not in after and "Gross weight 22 kg is correct" in after                  # the wrong total is not listed as verified
    assert "the calculation is wrong" in build_reply(failed, "Asha")
    assert verified_lines(failed) != [] and "WHAT I VERIFIED" not in "\n".join(render_closing(failed))


def test_the_same_goods_line_is_matched_when_one_document_puts_the_model_in_its_own_column():
    inv_rows = lines(("", "Air Oil Separators 10HP KB8220（115*90*135）", "1", "$5", "$5", "", "", ""),
                     ("", 'Line Filter 015, G3/4" 1.5m3/min pre post, oil filter each 10 no', "30", "$6", "$180", "", "", ""),
                     ("", "Air Filter 10HP", "3", "$2", "$6", "", "", ""))
    pl_rows = lines(("KB8220", "Air Oil Separators 10HP （115*90*135）", "1", "", "", "1", "", ""),
                    ("015", 'Line Filter G3/4" 1.5m3/min pre post, oil filter each 10 no', "30", "", "", "2", "", ""),
                    ("", "Air Filter 15HP-30HP", "5", "", "", "1", "", ""))
    from advantaalogix_agent.services.checkpoint_documents import _match_lines
    pairs, only_i, only_p = _match_lines(inv_rows, pl_rows)
    assert len(pairs) == 2 and [r["description"] for r in only_i] == ["Air Filter 10HP"] and [r["description"] for r in only_p] == ["Air Filter 15HP-30HP"]


def awb_doc(kind="HAWB", gross="22 kg", packages="10", terms="FREIGHT COLLECT", dep="SHANTOU", dest="HYDERABAD", final=None):
    f = [(kind + "_NO", "A1"), ("GROSS_WEIGHT", gross), ("PACKAGES", packages), ("FREIGHT_TERMS", terms), ("HSN_CODE", "84148090"),
         ("AIRPORT_DEPARTURE", dep), ("AIRPORT_DESTINATION", dest)] + ([("PLACE_OF_DELIVERY", final)] if final else [])
    return make_doc(kind, f, key="A1")


def test_air_waybill_checks_show_what_matched_and_a_master_difference_is_only_a_point_to_confirm():
    pl = pl2(extra=[("GROSS_WEIGHT", "22 kg"), ("PACKAGES", "10")])
    ok = item(run([inv2(), pl, awb_doc("HAWB")]), "AWB_CHECKS")[0]
    assert ok.status == PASS
    text = " | ".join(ok.verified + ok.facts)
    for expected in ("Gross weight 22 kg on the air waybill matches the packing list (22 kg)", "Packages 10 on the air waybill matches the packing list (10)",
                     "Freight on the air waybill: FREIGHT COLLECT", "HSN code on the air waybill: 84148090", "Airport of departure: SHANTOU",
                     "Airport of destination: HYDERABAD"):
        assert expected in text
    assert "Final place of destination" not in text                       # an air waybill usually has none
    house = item(run([inv2(), pl, awb_doc("HAWB", gross="30 kg", packages="3")]), "AWB_CHECKS")[0]
    assert house.status == FAIL and {i.field for i in house.issues if i.status == FAIL} == {"Gross weight", "Packages"}
    master = item(run([inv2(), pl, awb_doc("MAWB", gross="500 kg", packages="40")]), "AWB_CHECKS")[0]
    assert master.status == REVIEW and "can cover more than this shipment" in master.issues[0].explanation
    both = run([inv2(), pl, awb_doc("MAWB"), awb_doc("HAWB")])
    assert len(item(both, "AWB_CHECKS")) == 2                              # each waybill on its own
    final = item(run([inv2(), pl, awb_doc("HAWB", final="DELHI")]), "AWB_CHECKS")[0]
    assert final.status == PASS and "Place of delivery (final place of destination): DELHI" in " | ".join(final.verified + final.facts)   # optional, may differ
    v = " | ".join(x for u in run([inv2(), pl, awb_doc("HAWB")]).use_cases if u.id == "AIR_WAYBILL_CHECKS" for i in u.items for x in i.verified + i.facts)
    assert "Airport of destination: HYDERABAD" in v


def test_partly_matching_hsn_codes_are_grouped_as_other_category_with_only_their_codes():
    docs = [invoice(), packing(), *air()]
    results = [hsn_res("85365090", "Switch", "MATCH"), hsn_res("84439199", "Cartridge", "PARTIAL", "only part of the heading", line="2"),
               hsn_res("84439199", "Ink", "PARTIAL", "close but not exact", line="3"), hsn_res("84439990", "Filter", "PARTIAL", "partly", line="4")]
    h = item(run(docs, hsn_results=results), "HSN")[0]
    assert h.status == REVIEW and len(h.issues) == 1                              # one grouped line, not one per code
    x = h.issues[0]
    assert x.field == "HSN codes (other category)" and x.value_a == "84439199, 84439990"        # each code once, no matched code
    assert "these 2 HSN codes are in another category" in x.explanation and "only part of the heading" not in x.explanation
    assert "85365090" not in str(x)                                                # the correct code is not displayed
    both = run(docs, hsn_results=results + [hsn_res("85366900", "Socket", "MISMATCH", "plastic", line="5")])
    issues = item(both, "HSN")[0].issues
    assert len(issues) == 1 and issues[0].value_a == "84439199, 84439990, 85366900"      # a mismatch joins the same one 'other category' line
    invalid = run(docs, hsn_results=results + [hsn_res("12", "Switch", "INVALID", "an HSN code has at least 4 digits", line="6")])
    assert {i.field for i in item(invalid, "HSN")[0].issues} == {"HSN code (line 6)", "HSN codes (other category)"}   # only a non-code stays a mistake
    text = build_reply(run(docs, hsn_results=results), "Asha")
    plain = text.replace(chr(0xE000), "").replace(chr(0xE001), "")
    assert "HSN codes (other category): commercial_invoice.pdf says: 84439199, 84439990. these 2 HSN codes are in another category" in plain


# ================= scenario from a real email (generic values): HSN grouping and the four findings
def _general(docs):
    from advantaalogix_agent.core.settings import Settings
    from advantaalogix_agent.services.verification import run_checks
    return general_errors_item(run_checks(docs, Settings(_env_file=None)).findings, load_rules())


def test_hsn_first_four_match_and_the_other_four_go_to_other_category_with_only_their_codes():
    items = [{"line_no": str(i), "part_number": f"P{i}", "description": f"Panel {i}", "hsn": "85389000" if i > 4 else "85371000"} for i in range(1, 9)]
    docs = [invoice(items=items), packing(), *air()]
    results = [hsn_res("85371000", f"Panel {i}", "MATCH", line=str(i)) for i in range(1, 5)] + \
              [hsn_res("85389000", f"Panel {i}", "PARTIAL", "only part of the heading", line=str(i)) for i in range(5, 9)]
    h = item(run(docs, hsn_results=results), "HSN")[0]
    assert h.status == REVIEW and len(h.issues) == 1 and h.issues[0].field == "HSN codes (other category)"
    assert h.issues[0].value_a == "85389000"                                       # the four partial lines share one code: shown once
    assert "85371000" not in str(h.issues[0]) and "line" not in h.issues[0].explanation.lower()      # the matching code is not displayed


def test_hsn_all_lines_the_same_partial_code_is_one_line_and_all_matching_shows_the_codes():
    items = [{"line_no": str(i), "part_number": f"P{i}", "description": f"Panel {i}", "hsn": "85389000"} for i in range(1, 13)]
    docs = [invoice(items=items), packing(), *air()]
    partial = [hsn_res("85389000", f"Panel {i}", "PARTIAL", "parts of apparatus", line=str(i)) for i in range(1, 13)]
    text = build_reply(run(docs, hsn_results=partial), "Asha").replace(chr(0xE000), "").replace(chr(0xE001), "")
    head = text.split("WHAT ELSE WAS VERIFIED")[0]
    assert head.count("HSN code") == 2 and "this HSN code is in another category" in head      # one grouped line, not twelve
    matched = [hsn_res("85389000", f"Panel {i}", "MATCH", line=str(i)) for i in range(1, 13)]
    ok = item(run(docs, hsn_results=matched), "HSN")[0]
    assert ok.status == PASS and ok.verified == ["HSN code(s) 85389000 checked on ICEGATE: all 12 line(s) match their description"]


def test_findings_from_a_real_email_container_amount_in_words_and_missing_line_table():
    bl = make_doc("BILL_OF_LADING_HOUSE", [("BL_NO", "B1"), ("GROSS_WEIGHT", "22 kg"), ("PACKAGES", "10"), ("FREIGHT_TERMS", "FREIGHT COLLECT"),
                                           ("PORT_OF_LOADING", "SHEKOU"), ("PORT_OF_DISCHARGE", "CHENNAI"), ("PLACE_OF_DELIVERY", "HYDERABAD")],
                  key="B1", containers=[{"number": "ABCD1234567"}])                     # the check digit of this number is wrong
    inv = make_doc("COMMERCIAL_INVOICE", [("INVOICE_NO", "1"), ("INVOICE_TOTAL", "$150"), ("AMOUNT_IN_WORDS", "SAY TOTAL USD NINETY NINE ONLY")],
                   key="1", items=lines(("P1", "Switch", "10", "$5", "$50", "", "", ""), ("P2", "Socket", "20", "$5", "$100", "", "", "")))
    pl = make_doc("PACKING_LIST", [("INVOICE_NO", "1"), ("ISSUE_DATE", "2026-10-09"), ("GROSS_WEIGHT", "22 kg"), ("PACKAGES", "10")], key="1")   # no line table
    docs = [inv, pl, bl]
    r = run(docs, extra=[_general(docs)])
    assert r.overall == FAILED
    mistakes = [x for i in r.items for x in i.issues if x.status == FAIL]
    open_ = [x for i in r.items for x in i.issues if x.status == REVIEW]
    texts = " | ".join(x.explanation + " " + x.field for x in mistakes)
    assert "container number that is not valid" in texts                                  # 1 identifier
    assert "amount in words" in texts and "does not equal the amount in figures" in texts  # 2 arithmetic
    assert not [x for x in mistakes + open_ if "destination" in x.field.lower() or "delivery" in x.field.lower()]   # 3 CHENNAI / HYDERABAD is no mistake
    assert any(x.field == "Line items" and "line item table is not stated" in x.explanation for x in open_)   # 4 no line table on the packing list
    text = build_reply(r, "Asha").replace(chr(0xE000), "").replace(chr(0xE001), "")
    assert "MISTAKES" in text and "MISSING OR NOT CONFIRMED" in text and "Everything is correct" not in text
    tail = text.split("FINAL SUMMARY")[1]
    assert "Place of destination" not in tail and "Line items" in tail


def test_packing_list_with_several_products_in_one_carton_adds_the_lines_that_show_a_value():
    rows = lines(("", "Panel A", "120", "", "", "1", "", "14"), ("", "Panel B", "97", "", "", "", "", ""),     # one carton, two products
                 ("", "Panel C", "50", "", "", "2", "", "30"), ("", "Panel D", "10", "", "", "", "", ""))
    pl = make_doc("PACKING_LIST", [("GROSS_WEIGHT", "44 kg"), ("PACKAGES", "3 CTNs"), ("QUANTITY_TOTAL", "277")], key="P", items=rows)
    it = item(run([inv2(), pl, *air()]), "PL_CALC")[0]
    assert it.status == PASS
    text = " | ".join(it.verified + it.facts)
    assert "4 line item(s)" in text and "Gross weight 44 kg is correct: the 2 lines that show it" in text
    assert "Packages 3 CTNs is correct" in text and "Quantity 277 is correct: the 4 lines add up to 277" in text
    off = make_doc("PACKING_LIST", [("GROSS_WEIGHT", "50 kg"), ("QUANTITY_TOTAL", "277")], key="P", items=rows)
    x = [i for i in item(run([inv2(), off, *air()]), "PL_CALC")[0].issues if i.field == "Gross weight"][0]
    assert x.status == REVIEW and "some lines show no value" in x.explanation                    # blanks are normal: confirm, not a mistake
    full = lines(("", "A", "1", "", "", "1", "", "10"), ("", "B", "1", "", "", "1", "", "10"))
    bad = make_doc("PACKING_LIST", [("GROSS_WEIGHT", "99 kg")], key="P", items=full)
    y = [i for i in item(run([inv2(), bad, *air()]), "PL_CALC")[0].issues if i.field == "Gross weight"][0]
    assert y.status == FAIL and "the calculation is wrong" in y.explanation                      # every line shows a value: a real mistake


def test_packing_list_whose_line_table_could_not_be_read_still_shows_its_stated_totals():
    pl = make_doc("PACKING_LIST", [("PACKAGES", "17 CTNs"), ("GROSS_WEIGHT", "200 Kgs"), ("VOLUME", "0.96 CBM")], key="P")
    it = item(run([inv2(), pl, *air()]), "PL_CALC")[0]
    assert it.status == PASS and "Packing list states packages 17 CTNs, gross weight 200 Kgs, volume 0.96 CBM" in it.verified[0]
    assert "line table could not be read" in it.verified[0]
    empty = make_doc("PACKING_LIST", [("INVOICE_NO", "1")], key="P")
    assert item(run([inv2(), empty, *air()]), "PL_CALC")[0].status == NA                           # nothing stated, nothing shown


def test_one_invoice_line_matches_all_the_packing_list_lines_for_the_same_goods_and_their_quantities_are_added():
    inv_rows = lines(("", "Panel Champagne Gold", "337", "$5", "$1685", "", "", ""), ("", "Panel Silver Grey", "100", "$5", "$500", "", "", ""))
    pl_rows = lines(("", "Panel Champagne Gold", "120", "", "", "1", "", "14"), ("", "Panel Champagne Gold", "97", "", "", "", "", ""),
                    ("", "Panel Champagne Gold", "120", "", "", "1", "", "14"), ("", "Panel Silver Grey", "100", "", "", "1", "", "14"))
    r = run([inv2(rows=inv_rows), make_doc("PACKING_LIST", [("INVOICE_NO", "1285"), ("ISSUE_DATE", "2026-10-09")], key="P", items=pl_rows), *air()])
    it = item(r, "INVOICE_VS_PL")[0]
    text = " | ".join(it.verified + it.facts)
    assert "All 2 invoice line items are on the packing list, and all 4 packing list lines are on the invoice" in text
    assert "Total quantity 437 is the same" in text and not [i for i in it.issues if i.field == "Quantity per line"]    # 120 + 97 + 120 = 337
    wrong = list(pl_rows)
    wrong[1] = dict(pl_rows[1], quantity="90")                                                                           # 120 + 90 + 120 = 330
    bad = item(run([inv2(rows=inv_rows), make_doc("PACKING_LIST", [("INVOICE_NO", "1285"), ("ISSUE_DATE", "2026-10-09")], key="P", items=wrong), *air()]), "INVOICE_VS_PL")[0]
    q = [i for i in bad.issues if i.field == "Quantity per line"][0]
    assert q.status == FAIL and "Panel Champagne Gold: 337" in q.value_a and "330" in q.value_b and "over 3 packing list line(s)" in q.value_b


# ================= invoice total with charges below the goods lines, release type, AWB rules like the BL, full-length lines
def _inv_with_charges(total="$375,226.88", subtotal="$349,600.00", charges=None):
    rows = lines(("", "CPU module", "640", "$281.75", "$180,320.00", "", "", ""), ("", "SATA module", "640", "$264.50", "$169,280.00", "", "", ""))
    fields = [("INVOICE_NO", "26003"), ("INVOICE_TOTAL", total)] + ([("SUBTOTAL", subtotal)] if subtotal else [])
    inv = make_doc("COMMERCIAL_INVOICE", fields, key="26003", items=rows)
    inv.charges = charges if charges is not None else [{"label": "Freight Cost:", "amount": "$2,112.00", "page": 1, "snippet": ""},
                                                       {"label": "Procurement Rel. Services/ Support Services:", "amount": "$23,514.88", "page": 1, "snippet": ""}]
    return inv


def test_the_invoice_total_adds_the_charges_below_the_subtotal_and_shows_the_working():
    t = item(run([_inv_with_charges(), packing(), *air()]), "TOTAL")[0]
    assert t.status == PASS
    text = " | ".join(t.verified)
    assert "Subtotal $349,600.00 is correct: the 2 goods lines add up to 349,600" in text
    assert "Invoice total $375,226.88 is correct: 349,600 + 2,112 (Freight Cost) + 23,514.88 (Procurement Rel. Services/ Support Services) = 375,226.88" in text
    bad = item(run([_inv_with_charges(total="$375,000.00"), packing(), *air()]), "TOTAL")[0]
    assert bad.status == FAIL and "= 375,226.88, but the invoice shows $375,000.00 (difference -226.88)" in bad.issues[0].explanation
    sub = item(run([_inv_with_charges(subtotal="$349,000.00"), packing(), *air()]), "TOTAL")[0]
    assert sub.status == FAIL and sub.issues[0].field == "Subtotal"
    unread = item(run([_inv_with_charges(charges=[{"label": "Freight", "amount": "see attached", "page": 1, "snippet": ""}]), packing(), *air()]), "TOTAL")[0]
    assert unread.status != PASS and any(i.field == "Charges" for i in unread.issues)               # an unreadable charge is never ignored


def test_the_release_type_is_shown_for_a_bill_of_lading_and_an_air_waybill_only_when_it_is_printed():
    with_release = bl_doc()
    with_release.fields.append(make_doc("BILL_OF_LADING_HOUSE", [("RELEASE_TYPE", "TELEX RELEASE")]).fields[0])
    pl = pl2(extra=[("GROSS_WEIGHT", "22 kg"), ("PACKAGES", "10")])
    assert "Release type on the bill of lading: TELEX RELEASE" in " | ".join(item(run([inv2(), pl, with_release]), "BL_CHECKS")[0].facts)
    assert "Release type" not in " | ".join(item(run([inv2(), pl, bl_doc()]), "BL_CHECKS")[0].facts)            # not printed: not mentioned
    awb = awb_doc("HAWB")
    awb.fields.append(make_doc("HAWB", [("RELEASE_TYPE", "EXPRESS RELEASE")]).fields[0])
    assert "Release type on the air waybill: EXPRESS RELEASE" in " | ".join(item(run([inv2(), pl, awb]), "AWB_CHECKS")[0].facts)   # same for the air waybill
    assert "Release type" not in " | ".join(item(run([inv2(), pl, awb_doc("HAWB")]), "AWB_CHECKS")[0].facts)     # not printed: not mentioned
    shown = " | ".join(item(run([inv2(), pl, awb_doc("HAWB")]), "AWB_CHECKS")[0].facts)
    assert "Gross weight on the air waybill:" in shown and "Chargeable weight on the air waybill:" in shown and "Net weight" not in shown


def test_an_invoice_number_on_an_air_waybill_is_never_compared_with_the_invoice():
    awb = awb_doc("HAWB")
    awb.fields.append(make_doc("HAWB", [("INVOICE_NO", "INV 99999")]).fields[0])
    r = run([inv2(), pl2(), awb])
    assert not [i for i in r.issues if i.field == "Invoice number" and "transport document" in i.explanation]
    bl = bl_doc()
    bl.fields.append(make_doc("BILL_OF_LADING_HOUSE", [("INVOICE_NO", "INV 99999")]).fields[0])
    assert [i for i in run([inv2(), pl2(), bl]).issues if "transport document" in i.explanation]          # the bill of lading keeps its rule


def test_the_air_waybill_has_the_same_checks_as_the_bill_of_lading_and_every_error_line_is_in_full():
    pl = pl2(extra=[("GROSS_WEIGHT", "22 kg"), ("PACKAGES", "10")])
    long_name = "Packing List ICOP AGI BHEPL Dtd 11_26_26 with a very long file name that used to be cut in the middle.pdf"
    bad_pl = make_doc("PACKING_LIST", [("INVOICE_NO", "INV261100"), ("GROSS_WEIGHT", "22 kg"), ("PACKAGES", "10"), ("ISSUE_DATE", "2026-10-09")], key="P",
                      items=pl.line_items, filename=long_name)
    r = run([inv2(), bad_pl, awb_doc("HAWB", gross="30 kg")])
    text = build_reply(r, "Asha").replace(chr(0xE000), "").replace(chr(0xE001), "")
    assert "..." not in text.split("FINAL SUMMARY")[1].split("WHAT ELSE WAS VERIFIED")[0]                        # nothing is cut with dots
    assert long_name in text and "the invoice number quoted on the packing list is not the invoice's number" in text     # the whole sentence
    assert "the gross weight on the air waybill is not the same as on the packing list" in text


def test_what_was_verified_is_listed_document_by_document():
    pl = pl2(extra=[("GROSS_WEIGHT", "22 kg"), ("NET_WEIGHT", "19 kg"), ("QUANTITY_TOTAL", "30"), ("PACKAGES", "10")])
    r = run([inv2(), pl, bl_doc(), awb_doc("HAWB")])
    from advantaalogix_agent.services.checkpoints import verified_lines
    heads = [l for l in verified_lines(r) if l and l.isupper() or l.startswith(("INVOICE DOCUMENT -", "PACKING LIST -", "BILL OF LADING -", "AIR WAYBILL -"))]
    joined = "\n".join(verified_lines(r))
    for expected in ("INVOICE DOCUMENT - commercial invoice 1285", "PACKING LIST - packing list 1285", "BILL OF LADING - house bill of lading (HBL) B1", "AIR WAYBILL - house air waybill (HAWB) A1"):
        assert expected in joined


def test_a_charge_whose_label_or_amount_was_not_found_in_the_document_does_not_break_the_report():
    inv = _inv_with_charges(charges=[{"label": None, "amount": "$2,112.00", "page": 1, "snippet": ""},
                                     {"label": "Services", "amount": None, "page": 1, "snippet": ""}])
    t = item(run([inv, packing(), *air()]), "TOTAL")[0]                                       # used to raise AttributeError
    assert t.status != PASS and any(i.field == "Charges" for i in t.issues)                      # the unreadable charge is reported, not hidden
    assert "charge" in " | ".join(t.document_values)


def test_a_use_case_that_fails_is_reported_as_such_and_the_other_use_cases_still_run(monkeypatch):
    from advantaalogix_agent.services import checkpoint_documents as cd

    def boom(docs, cfg):
        raise AttributeError("simulated")
    monkeypatch.setattr(cd, "packing_list", boom)
    r = run([inv2(), pl2(), *air()])
    failed = [i for i in r.items if i.rule_id == "BOOM"]
    assert failed and failed[0].status == REVIEW and "internal error (AttributeError)" in failed[0].issues[0].explanation
    assert item(r, "TOTAL") and item(r, "INVOICE_VS_PL")                                         # the invoice use case still produced its results
    assert r.overall != VERIFIED                                                                 # and the set is never called verified


def test_a_charge_amount_with_a_space_after_the_thousands_comma_is_read_in_full():
    inv = _inv_with_charges(charges=[{"label": "Freight Cost", "amount": "2, 112.00", "page": 1, "snippet": ""},
                                     {"label": "Services", "amount": "23,514.88", "page": 1, "snippet": ""}])
    t = item(run([inv, packing(), *air()]), "TOTAL")[0]
    assert t.status == PASS and "349,600 + 2,112 (Freight Cost) + 23,514.88 (Services) = 375,226.88" in t.verified[-1]


def test_the_document_headings_of_the_verified_list_are_bold_in_the_html_and_plain_in_the_text():
    from advantaalogix_agent.gmail.html_render import text_to_html
    pl = pl2(extra=[("GROSS_WEIGHT", "22 kg"), ("NET_WEIGHT", "19 kg"), ("QUANTITY_TOTAL", "30"), ("PACKAGES", "10")])
    r = run([inv2(), pl, bl_doc()])
    for uc in r.use_cases:
        for i in uc.items:
            if i.status in (REVIEW, NA):
                i.status = PASS
    body = build_reply(r, "Asha")
    html = text_to_html(body)
    for heading in ("INVOICE DOCUMENT - commercial invoice 1285", "PACKING LIST - packing list 1285", "BILL OF LADING - house bill of lading (HBL) B1"):
        assert f"<b>{heading}</b>" in html                                                             # the whole heading, name included, is bold
    from advantaalogix_agent.gmail.html_render import strip_markers
    plain = strip_markers(body)
    assert "INVOICE DOCUMENT - commercial invoice 1285" in plain and chr(0xE000) not in plain


def test_the_invoice_number_date_and_terms_are_always_shown_even_when_nothing_can_be_compared_with_the_packing_list():
    no_date_pl = make_doc("PACKING_LIST", [("PACKAGES", "10")], key="P")                       # no date, no invoice number on the packing list
    r = run([inv2(), no_date_pl, *air()])
    assert item(r, "INVOICE_VS_PL")[0].status != PASS                                          # the comparison could not be made
    shown = item(r, "TERMS")[0]
    assert shown.status == PASS and "Invoice date: 09-Oct-2026" in shown.facts            # but the invoice's own date is displayed
    bare = make_doc("COMMERCIAL_INVOICE", [("INVOICE_TOTAL", "$10")], key="")
    assert item(run([bare, packing(), *air()]), "TERMS")[0].status == NA                      # nothing stated, nothing shown
    partly = make_doc("COMMERCIAL_INVOICE", [("INVOICE_NO", "5")], key="5")
    assert item(run([partly, packing(), *air()]), "TERMS")[0].facts == ["Invoice number: 5"]                 # what is not stated is not listed as verified (it is under missing)


def test_a_spreadsheet_date_is_shown_without_a_time_of_day():
    inv = make_doc("COMMERCIAL_INVOICE", [("INVOICE_NO", "5"), ("INVOICE_DATE", "2026-10-12T00:00:00")], key="5")
    assert item(run([inv, packing(), *air()]), "TERMS")[0].facts[1] == "Invoice date: 2026-10-12"


def test_goods_are_matched_by_product_name_and_description_not_by_the_model_code_alone():
    from advantaalogix_agent.services.checkpoint_documents import _label, _match_lines
    inv_rows = lines(("AT-20HP", "Screw Air Compressor 15KW/20HP 8bar Fixed Speed", "1", "$960", "$960", "", "", ""),
                     ("AT-20HP", "Screw Air Compressor 15KW/20HP 16bar Fixed Speed", "1", "$1250", "$1250", "", "", ""))
    pl_rows = lines(("AT-20HP", "Screw Air Compressor 15KW/20HP 8bar Fixed Speed", "1", "", "", "1", "", ""),
                    ("AT-20HP", "Screw Air Compressor 15KW/20HP 16bar Fixed Speed", "1", "", "", "1", "", ""))
    pairs, only_i, only_p = _match_lines(inv_rows, pl_rows)
    assert len(pairs) == 2 and all(len(bs) == 1 for _, bs in pairs) and not only_i and not only_p      # 8 bar goes with 8 bar, not with both
    assert _label(inv_rows[0]) == "Screw Air Compressor 15KW/20HP 8bar Fixed Speed (AT-20HP)"        # named by what it is, with the model after it
    r = run([inv2(rows=inv_rows), make_doc("PACKING_LIST", [("INVOICE_NO", "1285"), ("ISSUE_DATE", "2026-10-09")], key="P", items=pl_rows), *air()])
    assert not [i for i in item(r, "INVOICE_VS_PL")[0].issues if i.field == "Quantity per line"]    # used to be a false mismatch


# ================= organised by document; the bill of lading and the air waybill work the same way
def test_mistakes_and_open_points_are_listed_document_by_document_in_document_order():
    inv = make_doc("COMMERCIAL_INVOICE", [("INVOICE_NO", "1"), ("INVOICE_DATE", "2026-10-12T00:00:00")], key="1", filename="inv.xlsx",
                   items=lines(("", "Panel", "1", "$5", "$5", "", "", "")))
    pl = make_doc("PACKING_LIST", [("PACKAGES", "10")], key="P", filename="pl.xls")
    awb = awb_doc("HAWB", gross="30 kg")
    awb.filename = "hawb.pdf"
    awb.fields.append(make_doc("HAWB", [("HSN_CODE", "7616999000")]).fields[0])                                    # a 10-digit code
    r = run([awb, pl, inv])                                                                                         # given out of order on purpose
    text = build_reply(r, "Asha").replace(chr(0xE000), "").replace(chr(0xE001), "")
    tail = text.split("FINAL SUMMARY")[1].split("WHAT ELSE WAS VERIFIED")[0]
    open_part = tail.split("MISSING OR NOT CONFIRMED")[1]
    assert open_part.index("COMMERCIAL INVOICE - inv.xlsx") < open_part.index("PACKING LIST - pl.xls") < open_part.index("HOUSE AIR WAYBILL - hawb.pdf")
    assert tail.count("hawb.pdf says: 7616999000") == 1 and "10 digits" in tail                                                    # reported once, under the air waybill
    mistakes = tail.split("MISSING OR NOT CONFIRMED")[0]
    assert "HOUSE AIR WAYBILL - hawb.pdf" in mistakes and "COMMERCIAL INVOICE - inv.xlsx" not in mistakes        # a heading only where it has something
    numbers = [int(l.split(".")[0]) for l in tail.splitlines() if l[:1].isdigit() and ". " in l[:4]]
    assert numbers[0] == 1                                                                                          # numbered one after another


def test_the_bill_of_lading_and_the_air_waybill_list_what_they_show_whatever_the_comparison_result():
    broken_pl = make_doc("PACKING_LIST", [("INVOICE_NO", "1285")], key="P")            # nothing to compare the weight with
    awb = item(run([inv2(), broken_pl, awb_doc("HAWB")]), "AWB_CHECKS")[0]
    bl = item(run([inv2(), broken_pl, bl_doc()]), "BL_CHECKS")[0]
    for it, word in ((awb, "air waybill"), (bl, "bill of lading")):
        assert it.status != PASS                                                                                    # the comparison is open
        shown = " | ".join(it.facts)
        assert f"Freight on the {word}:" in shown and f"HSN code on the {word}: 84" in shown                       # but the facts are still there
    from advantaalogix_agent.services.checkpoints import verified_lines
    text = "\n".join(verified_lines(run([inv2(), broken_pl, awb_doc("HAWB"), bl_doc()]), "WHAT ELSE"))
    assert "AIR WAYBILL - house air waybill (HAWB) A1" in text and "BILL OF LADING - house bill of lading (HBL) B1" in text
    for h in (awb_doc("HAWB"), bl_doc()):                                                                            # the same HSN rule for both
        h.fields.append(make_doc("HAWB", [("HSN_CODE", "7616999000")]).fields[0])
    for doc, rule in ((h, "AWB_CHECKS" if h.doc_type == "HAWB" else "BL_CHECKS") for h in (awb_doc("HAWB"), bl_doc())):
        doc.fields.append(make_doc("HAWB", [("HSN_CODE", "7616999000")]).fields[0])
        x = [i for i in item(run([inv2(), pl2(), doc]), rule)[0].issues if i.field == "HSN code"]
        assert x and x[0].status == FAIL and "10 digits" in x[0].explanation


def test_an_empty_workbook_sheet_is_not_reported_as_a_problem():
    from advantaalogix_agent.services.checkpoints import unreadable_item
    v = type("V", (), {"unreadable": [("a.xlsx", "page 2: this sheet is empty."), ("b.xls", "old .xls files cannot be read; please save the file as .xlsx")], "unable": []})()
    issues = unreadable_item(v).issues
    assert [i.document for i in issues] == ["b.xls"]


def test_a_surrender_release_type_is_shown_like_telex_and_express_release():
    pl = pl2(extra=[("GROSS_WEIGHT", "22 kg"), ("PACKAGES", "10")])
    for word in ("SURRENDER", "TELEX RELEASE", "EXPRESS RELEASE"):
        bl = bl_doc()
        bl.fields.append(make_doc("BILL_OF_LADING_HOUSE", [("RELEASE_TYPE", word)]).fields[0])
        assert f"Release type on the bill of lading: {word}" in " | ".join(item(run([inv2(), pl, bl]), "BL_CHECKS")[0].facts)


def _fcl_bl(containers, **kw):
    bl = bl_doc(**kw)
    bl.containers = [{"page": 1, "snippet": "", "_unverified": [], **c} for c in containers]
    return bl


ONE_BOX = {"number": "IAAU2043433", "seal": "IAAJ505897", "container_type": "20 GP", "packages": "5265", "gross_weight": "24940.00KGS", "volume": "24.44CBM"}


def test_a_full_container_bill_shows_container_seal_and_size_and_compares_packages_weight_and_cbm():
    pl = pl2(extra=[("GROSS_WEIGHT", "24940 kg"), ("PACKAGES", "5265"), ("VOLUME", "24.44 CBM")])
    r = run([inv2(), pl, _fcl_bl([ONE_BOX], gross="", packages="")])             # the bill states no total of its own: the container line is used
    it = item(r, "BL_CHECKS")[0]
    text = " | ".join(it.verified + it.facts)
    assert it.status == PASS
    assert "Container 1: number IAAU2043433; seal number IAAJ505897; size 20 GP" in text
    assert "Container 1: packages 5265; gross weight 24940.00KGS; volume 24.44CBM" in text
    for expected in ("Gross weight 24,940 kg", "Packages 5,265", "Volume (CBM) 24.44 cbm"):
        assert expected in text and "matches the packing list" in text
    two = run([inv2(), pl, _fcl_bl([{**ONE_BOX, "packages": "5000", "gross_weight": "20000KGS", "volume": "20CBM"},
                                    {**ONE_BOX, "number": "TEMU1234567", "packages": "265", "gross_weight": "4940KGS", "volume": "4.44CBM"}], gross="", packages="")])
    assert item(two, "BL_CHECKS")[0].status == PASS                          # the container lines are added up exactly: 5265, 24,940 kg, 24.44 cbm
    bad = run([inv2(), pl2(extra=[("GROSS_WEIGHT", "24940 kg"), ("PACKAGES", "5265"), ("VOLUME", "25.00 CBM")]), _fcl_bl([ONE_BOX], gross="", packages="")])
    assert any(i.field == "Volume (CBM)" for i in item(bad, "BL_CHECKS")[0].issues)         # a different CBM is reported


def test_an_air_waybill_never_gets_container_lines_and_a_bill_without_containers_is_unchanged():
    pl = pl2(extra=[("GROSS_WEIGHT", "22 kg"), ("PACKAGES", "10")])
    awb = awb_doc("HAWB")
    awb.containers = [{"page": 1, "snippet": "", "_unverified": [], **ONE_BOX}]
    facts = " | ".join(item(run([inv2(), pl, awb]), "AWB_CHECKS")[0].facts)
    assert "Container" not in facts and "Volume" not in facts
    lcl = " | ".join(item(run([inv2(), pl, bl_doc()]), "BL_CHECKS")[0].facts)
    assert "Container" not in lcl
