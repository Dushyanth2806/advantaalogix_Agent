"""Phase 6: the exact cost engine. All figures are invented; nothing here is a real rate."""
import dataclasses
import datetime as dt
from fractions import Fraction

import pytest

from advantaalogix_agent.agents.cost_extractor import strip_quotes
from advantaalogix_agent.services.cost_engine import (Cont, CostInput, Dim, Exch, Fact, Rate, basis_kind, calculate,
                                                      detect_mode, parse_date, parse_slab, verify)
from advantaalogix_agent.services.cost_report import cost_text

TODAY = dt.date(2026, 12, 7)
SRC = "this email, the email text"


def R(idx, desc, rate="", cur="USD", basis="", section="Freight", message=1, **kw):
    return Rate(idx=idx, description=desc, rate=rate, currency=cur, basis=basis, section=section, message=message,
                source=SRC, **kw)


def F(name, value, message=1):
    return Fact(name, value, message, 1, SRC)


def D(l, w, h, pieces="1", unit="cm", message=1, page=1):
    return Dim(l, w, h, unit, pieces, message, page, SRC)


def make(rates, facts=(), dims=(), conts=(), exch=(), corpus="air freight FOB"):
    return CostInput(facts=list(facts), rates=list(rates), dims=list(dims), containers=list(conts),
                     exchanges=list(exch), corpus=corpus, today=TODAY)


AIR_FACTS = [F("GROSS_WEIGHT", "100 kg")]
AIR_DIMS = [D("50", "50", "50", "2")]


def run(inp):
    res = calculate(inp)
    assert verify(res) == [], verify(res)
    return res


def only(res):
    assert len(res.scenarios) == 1
    return res.scenarios[0]


# ------------------------------------------------------------------ mode
@pytest.mark.parametrize("corpus,expected", [
    ("air freight from Shanghai, FOB", "AIR-FOB"),
    ("AWB attached, Incoterm EXW", "AIR-EXW"),
    ("2 x 40HC containers by sea, FOB Shanghai", "SEA-FCL-FOB"),
    ("ocean freight LCL 3 CBM EX WORKS", "SEA-LCL-EXW"),
    ("sea freight, 5 cartons, 2.1 CBM, FOB", "SEA-LCL-FOB"),
])
def test_mode_is_found_from_the_words(corpus, expected):
    mode, how, questions = detect_mode("", {}, corpus, has_containers="container" in corpus.lower(),
                                       has_volume_cargo="CBM" in corpus or "cartons" in corpus)
    assert mode == expected and questions == []


def test_mode_unknown_asks_the_sender():
    mode, _, questions = detect_mode("", {}, "please quote", False, False)
    assert mode == "UNKNOWN-ANY" and len(questions) >= 2
    mode, _, questions = detect_mode("", {}, "by air or by sea, FOB", False, False)
    assert mode == "UNKNOWN-FOB" and any("air or by sea" in q for q in questions)
    mode, _, questions = detect_mode("", {}, "air freight CIF", False, False)
    assert mode == "AIR-ANY" and any("not EXW or FOB" in q for q in questions)


def test_container_count_beats_missing_fcl_word_and_lcl_word_beats_containers():
    assert detect_mode("", {}, "sea FOB 1 x 20GP", True, False)[0] == "SEA-FCL-FOB"
    assert detect_mode("", {}, "sea FOB LCL 1 x 20GP", True, False)[0] == "SEA-LCL-FOB"


# ------------------------------------------------------------------ air
def test_air_chargeable_weight_and_totals_are_exact():
    res = run(make([R(1, "Air freight", "5", basis="per kg"), R(2, "AWB fee", "25", basis="per shipment")],
                   AIR_FACTS, AIR_DIMS))
    sc = only(res)
    assert sc.mode == "AIR-FOB" and sc.state == "FULL"
    assert sc.totals == {"USD": Fraction(525)}
    assert any("volumetric weight = 250,000 / 6,000 = 41.666666... (exactly 125/3) kg" in w for w in sc.quantity_working)
    assert any("the larger of the two = 100 kg" in w for w in sc.quantity_working)


def test_volumetric_weight_wins_and_a_non_ending_total_is_shown_exactly_not_rounded():
    res = run(make([R(1, "Air freight", "7", basis="per kg")], [F("GROSS_WEIGHT", "10 kg")], [D("100", "100", "100")]))
    sc = only(res)
    assert sc.totals["USD"] == Fraction(7) * Fraction(500, 3) == Fraction(3500, 3)
    text = cost_text(res)
    assert "exactly 3,500/3" in text and "1,166.666666..." in text


def test_stated_divisor_is_used_and_the_default_is_flagged_when_not_stated():
    res = run(make([R(1, "Air freight", "1", basis="per kg")], [F("GROSS_WEIGHT", "10 kg"), F("VOLUMETRIC_DIVISOR", "5000")],
                   [D("100", "100", "100")]))
    assert only(res).totals["USD"] == Fraction(200)
    assert not any(f.kind == "ASSUMPTION" and "divisor" in f.text for f in only(res).flags)
    res = run(make([R(1, "Air freight", "1", basis="per kg")], [F("GROSS_WEIGHT", "10 kg")], [D("100", "100", "100")]))
    assert any(f.kind == "ASSUMPTION" and "divisor" in f.text for f in only(res).flags)


def test_missing_weight_or_sizes_are_asked_and_nothing_per_kg_is_added():
    res = run(make([R(1, "Air freight", "5", basis="per kg"), R(2, "AWB fee", "25", basis="per shipment")], [], []))
    sc = only(res)
    assert sc.state == "PARTIAL" and sc.totals == {"USD": Fraction(25)}
    assert "gross weight" in sc.missing_facts and any("package sizes" in m for m in sc.missing_facts)
    kg = [ln for ln in sc.lines if ln.description == "Air freight"][0]
    assert kg.state == "NOT_COMPUTED"


def test_weight_without_unit_is_not_guessed():
    res = run(make([R(1, "Air freight", "5", basis="per kg")], [F("GROSS_WEIGHT", "100")], AIR_DIMS))
    assert any("unit of the gross weight" in m for m in only(res).missing_facts)


def test_slab_is_chosen_from_the_chargeable_weight_and_minimum_applies():
    slabs = [R(1, "Air freight", "6", basis="per kg", slab="-45"), R(2, "Air freight", "5", basis="per kg", slab="+45"),
             R(3, "Air freight", "4.5", basis="per kg", slab="+100"), R(4, "Air freight", "90", basis="per shipment", slab="Min")]
    sc = only(run(make(slabs, [F("GROSS_WEIGHT", "120 kg")], AIR_DIMS)))
    assert sc.totals == {"USD": Fraction(540)}                 # 120 x 4.5
    sc = only(run(make(slabs, [F("GROSS_WEIGHT", "30 kg")], [D("10", "10", "10")])))
    assert sc.totals == {"USD": Fraction(180)}                 # 30 x 6
    sc = only(run(make(slabs, [F("GROSS_WEIGHT", "10 kg")], [D("10", "10", "10")])))
    assert sc.totals == {"USD": Fraction(90)} and sc.included[0].minimum_applied


def test_no_slab_covers_the_weight():
    sc = only(run(make([R(1, "Air freight", "5", basis="per kg", slab="+45")], [F("GROSS_WEIGHT", "20 kg")],
                       [D("10", "10", "10")])))
    assert sc.included == [] and sc.state == "CANNOT"
    assert "no weight slab" in sc.lines[0].note


def test_slab_parsing():
    assert parse_slab("+45 kg")[1:] == (Fraction(45), None, False)
    assert parse_slab("-45")[1:] == (Fraction(0), Fraction(45), False)
    assert parse_slab("100-300")[1:] == (Fraction(100), Fraction(300), True)
    assert parse_slab("Min")[0] == "MIN" and parse_slab("whatever") is None


# ------------------------------------------------------------------ EXW / FOB
def test_exw_without_origin_charges_is_partial_and_names_them():
    sc = only(run(make([R(1, "Air freight", "5", basis="per kg")], AIR_FACTS, AIR_DIMS, corpus="air freight EXW")))
    assert sc.mode == "AIR-EXW" and sc.state == "PARTIAL"
    assert len(sc.missing_charges) == 2
    assert any("transportation" in m for m in sc.missing_charges) and any("clearance" in m for m in sc.missing_charges)


def test_exw_with_origin_charges_is_included_and_full():
    rates = [R(1, "Air freight", "5", basis="per kg"),
             R(2, "Pickup", "100", basis="per shipment", section="Origin", role="ORIGIN_TRANSPORT"),
             R(3, "Export clearance", "50", basis="per shipment", section="Origin", role="ORIGIN_CLEARANCE")]
    sc = only(run(make(rates, AIR_FACTS, AIR_DIMS, corpus="air freight EXW")))
    assert sc.state == "FULL" and sc.totals == {"USD": Fraction(650)}


def test_fob_never_adds_origin_charges():
    rates = [R(1, "Air freight", "5", basis="per kg"), R(2, "Pickup", "100", basis="per shipment", section="Origin")]
    sc = only(run(make(rates, AIR_FACTS, AIR_DIMS)))
    assert sc.totals == {"USD": Fraction(500)}
    assert [ln for ln in sc.lines if ln.description == "Pickup"][0].state == "EXCLUDED"
    assert any("FOB" in f.text for f in sc.flags)


# ------------------------------------------------------------------ sea
def test_fcl_multiplies_by_the_number_of_containers_and_sizes_are_matched():
    conts = [Cont("2", "40HC", 1, 1, SRC), Cont("1", "20GP", 1, 1, SRC)]
    rates = [R(1, "Ocean freight 40", "1200", basis="per 40' container"), R(2, "Ocean freight 20", "700", basis="per 20' container"),
             R(3, "THC", "50", basis="per container", section="Destination")]
    sc = only(run(make(rates, [], [], conts, corpus="sea freight FOB full container")))
    assert sc.mode == "SEA-FCL-FOB" and sc.totals == {"USD": Fraction(2400 + 700 + 150)}


def test_fcl_without_container_count_is_asked():
    sc = only(run(make([R(1, "Ocean freight", "1200", basis="per container")], [], [], [],
                       corpus="sea freight FCL FOB")))
    assert "number and type of containers" in sc.missing_facts and sc.included == []


def test_fcl_size_not_in_email_is_not_calculated():
    sc = only(run(make([R(1, "Ocean freight", "700", basis="per 20' container")], [], [], [Cont("1", "40HC", 1, 1, SRC)],
                       corpus="sea freight FCL FOB")))
    assert sc.lines[0].state == "NOT_COMPUTED" and "no 20 foot container" in sc.lines[0].note


def test_lcl_uses_the_larger_of_volume_and_weight_with_a_minimum_of_one():
    rates = [R(1, "Ocean freight", "80", basis="per W/M")]
    sc = only(run(make(rates, [F("GROSS_WEIGHT", "1800 kg"), F("VOLUME", "2.5 CBM")], [], [], corpus="sea freight LCL FOB")))
    assert sc.totals == {"USD": Fraction(200)}
    sc = only(run(make(rates, [F("GROSS_WEIGHT", "100 kg"), F("VOLUME", "0.4 CBM")], [], [], corpus="sea freight LCL FOB")))
    assert sc.totals == {"USD": Fraction(80)}               # minimum 1 W/M
    sc = only(run(make(rates, [F("GROSS_WEIGHT", "100 kg"), F("VOLUME", "0.4 CBM"), F("LCL_MINIMUM", "2")], [], [],
                       corpus="sea freight LCL FOB")))
    assert sc.totals == {"USD": Fraction(160)}               # the email's own minimum


def test_lcl_volume_from_package_sizes():
    sc = only(run(make([R(1, "Ocean freight", "10", basis="per CBM")], [F("GROSS_WEIGHT", "200 kg")], [D("100", "100", "100", "3")],
                       corpus="sea freight LCL FOB")))
    assert sc.totals == {"USD": Fraction(30)}                # 3 pieces of 1 CBM


# ------------------------------------------------------------------ never invent, never silently correct
def test_a_charge_without_a_rate_is_missing_and_never_added():
    sc = only(run(make([R(1, "Air freight", "5", basis="per kg"), R(2, "Delivery order")], AIR_FACTS, AIR_DIMS)))
    assert sc.state == "PARTIAL" and sc.totals == {"USD": Fraction(500)}
    assert any("Delivery order" in m for m in sc.missing_charges)


def test_detention_and_duty_are_at_actuals_and_out_of_the_total():
    rates = [R(1, "Air freight", "5", basis="per kg"), R(2, "Detention"), R(3, "Customs duty"),
             R(4, "Storage", "10", basis="per day")]
    sc = only(run(make(rates, AIR_FACTS, AIR_DIMS)))
    assert sc.totals == {"USD": Fraction(500)}
    states = {ln.description: ln.state for ln in sc.lines}
    assert states["Detention"] == states["Customs duty"] == states["Storage"] == "AT_ACTUALS"
    assert "Customs" in [ln for ln in sc.lines if ln.description == "Customs duty"][0].note
    assert sc.state == "FULL"


def test_unverified_rate_is_not_used_and_is_reported():
    bad = R(2, "AWB fee", "25", basis="per shipment", verified=False, unverified_reason="'25' is not clearly written in the email")
    res = run(make([R(1, "Air freight", "5", basis="per kg"), bad], AIR_FACTS, AIR_DIMS))
    sc = only(res)
    assert sc.totals == {"USD": Fraction(500)} and sc.state == "PARTIAL"
    assert any(f.kind == "UNVERIFIED" for f in res.flags)


def test_rate_without_currency_or_basis_is_not_calculated():
    sc = only(run(make([R(1, "Air freight", "5", cur="", basis="per kg"), R(2, "AWB fee", "25", basis="")], AIR_FACTS, AIR_DIMS)))
    assert sc.included == []
    assert "currency" in sc.lines[0].note and "per" in sc.lines[1].note


def test_percentage_rate_needs_a_stated_value():
    rates = [R(1, "Air freight", "5", basis="per kg"), R(2, "Insurance", "0.5", basis="% of insured value")]
    sc = only(run(make(rates, AIR_FACTS, AIR_DIMS)))
    assert [ln for ln in sc.lines if ln.description == "Insurance"][0].state == "NOT_COMPUTED"
    sc = only(run(make(rates, AIR_FACTS + [F("INSURED_VALUE", "USD 10,000")], AIR_DIMS)))
    assert sc.totals == {"USD": Fraction(550)}


# ------------------------------------------------------------------ revisions, duplicates, conflicts
def test_later_message_revises_a_rate_and_the_change_is_reported():
    rates = [R(1, "Air freight", "5", basis="per kg", message=1), R(2, "Air freight", "6", basis="per kg", message=2)]
    res = run(make(rates, [F("GROSS_WEIGHT", "100 kg", 1)], [D("50", "50", "50", "2", message=1)]))
    assert only(res).totals == {"USD": Fraction(600)}
    assert any(f.kind == "REVISED" and "5" in f.text and "6" in f.text for f in res.flags)


def test_same_rate_repeated_is_counted_once():
    rates = [R(1, "Air freight", "5", basis="per kg"), R(2, "Air freight", "5", basis="per kg")]
    res = run(make(rates, AIR_FACTS, AIR_DIMS))
    assert only(res).totals == {"USD": Fraction(500)}
    assert any(f.kind == "DUPLICATE" for f in res.flags)


def test_different_rates_in_the_same_message_are_a_conflict_and_not_calculated():
    rates = [R(1, "Air freight", "5", basis="per kg"), R(2, "Air freight", "6", basis="per kg")]
    res = run(make(rates, AIR_FACTS, AIR_DIMS))
    assert only(res).included == [] and any(f.kind == "CONFLICT" for f in res.flags)


def test_weight_that_differs_inside_one_message_is_a_conflict():
    res = run(make([R(1, "Air freight", "5", basis="per kg")], [F("GROSS_WEIGHT", "100 kg"), F("GROSS_WEIGHT", "110 kg")], AIR_DIMS))
    assert any(f.kind == "CONFLICT" and "Gross weight" in f.text for f in res.flags)
    assert any("gross weight" in m for m in only(res).missing_facts)


def test_package_sizes_in_body_and_attachment_count_once_but_disagreement_is_a_conflict():
    same = [D("50", "50", "50", "2", page=1), D("50", "50", "50", "2", page=2)]
    res = run(make([R(1, "Air freight", "5", basis="per kg")], AIR_FACTS, same))
    assert only(res).totals == {"USD": Fraction(500)} and any(f.kind == "DUPLICATE" for f in only(res).flags)
    different = [D("50", "50", "50", "2", page=1), D("60", "50", "50", "2", page=2)]
    res = run(make([R(1, "Air freight", "5", basis="per kg")], AIR_FACTS, different))
    assert any(f.kind == "CONFLICT" for f in only(res).flags) and only(res).included == []


def test_a_fact_revised_in_a_later_message_uses_the_later_one():
    res = run(make([R(1, "Air freight", "1", basis="per kg")], [F("GROSS_WEIGHT", "100 kg", 1), F("GROSS_WEIGHT", "200 kg", 2)],
                   [D("10", "10", "10", message=2)]))
    assert only(res).totals == {"USD": Fraction(200)}
    assert any(f.kind == "REVISED" and "Gross weight" in f.text for f in res.flags)


# ------------------------------------------------------------------ currency, GST, validity
def test_currencies_are_kept_separate_without_an_exchange_rate():
    rates = [R(1, "Air freight", "5", basis="per kg"), R(2, "Pickup", "10,000", cur="INR", basis="per shipment")]
    sc = only(run(make(rates, AIR_FACTS, AIR_DIMS)))
    assert sc.totals == {"USD": Fraction(500), "INR": Fraction(10000)} and sc.grand_total is None
    assert any(f.kind == "CURRENCY" for f in sc.flags)


def test_exchange_rate_in_the_email_gives_a_combined_total_and_shows_the_rate():
    rates = [R(1, "Air freight", "5", basis="per kg"), R(2, "Pickup", "10,000", cur="INR", basis="per shipment")]
    sc = only(run(make(rates, AIR_FACTS, AIR_DIMS, exch=[Exch("USD", "INR", "83.5", 1, 1, SRC)])))
    assert sc.grand_total == ("INR", Fraction(10000) + Fraction(500) * Fraction("83.5"))
    assert any("83.5" in c for c in sc.converted)


def test_gst_only_at_the_stated_rate_on_the_lines_marked_taxable():
    rates = [R(1, "Air freight", "5", basis="per kg", taxable="yes"), R(2, "AWB fee", "25", basis="per shipment")]
    sc = only(run(make(rates, AIR_FACTS + [F("GST_RATE", "18%")], AIR_DIMS)))
    assert sc.gst[0].amount == Fraction(500) * 18 / 100 and sc.gst[0].taxable_base == 500
    assert any(f.kind == "TAX" and "AWB fee" in f.text for f in sc.flags)
    assert "GST is not added to: AWB fee" in sc.gst_note


def test_no_gst_rate_means_gst_as_applicable_and_not_added():
    sc = only(run(make([R(1, "Air freight", "5", basis="per kg", taxable="yes")], AIR_FACTS, AIR_DIMS)))
    assert sc.gst == [] and "as applicable" in sc.gst_note


def test_expired_validity_is_flagged_and_a_future_one_is_not():
    rates = [R(1, "Air freight", "5", basis="per kg", validity="valid till 30/11/2026")]
    assert any(f.kind == "EXPIRED" for f in only(run(make(rates, AIR_FACTS, AIR_DIMS))).flags)
    rates = [R(1, "Air freight", "5", basis="per kg", validity="valid till 31 Dec 2026")]
    sc = only(run(make(rates, AIR_FACTS, AIR_DIMS)))
    assert not any(f.kind == "EXPIRED" for f in sc.flags) and sc.validity_text == ["valid till 31 Dec 2026"]
    assert parse_date("Dec 31, 2026") == dt.date(2026, 12, 31) and parse_date("2026-12-31") == dt.date(2026, 12, 31)
    assert parse_date("soon") is None


# ------------------------------------------------------------------ several modes, unknown mode
def test_options_are_calculated_separately():
    rates = [R(1, "Air freight", "5", basis="per kg", option="Air"),
             R(2, "Ocean freight", "80", basis="per W/M", option="Sea LCL")]
    inp = make(rates, [F("GROSS_WEIGHT", "100 kg"), F("VOLUME", "2 CBM")], AIR_DIMS, corpus="FOB Option Air and Option Sea LCL")
    res = run(inp)
    names = {s.name: s for s in res.scenarios}
    assert names["Air"].mode == "AIR-FOB" and names["Air"].totals == {"USD": Fraction(500)}
    assert names["Sea LCL"].mode == "SEA-LCL-FOB" and names["Sea LCL"].totals == {"USD": Fraction(160)}


def test_unknown_type_still_adds_the_charges_that_need_no_quantity_and_asks():
    res = run(make([R(1, "Documentation", "50", basis="per shipment"), R(2, "Freight", "5", basis="per kg")],
                   [], [], corpus="please quote this"))
    sc = only(res)
    assert sc.mode == "UNKNOWN-ANY" and sc.totals == {"USD": Fraction(50)} and res.state == "PARTIAL" and sc.questions
    assert [ln.state for ln in sc.lines] == ["CALCULATED", "NOT_COMPUTED"]
    assert any("type of shipment" in m for m in sc.missing_facts)


def test_terms_not_stated_adds_every_listed_charge_including_origin_and_says_so():
    rates = [R(1, "Ocean freight", "1000", basis="per 40' container"),
             R(2, "Pickup", "200", basis="per shipment", section="Origin")]
    sc = only(run(make(rates, [], [], [Cont("1", "40HC", 1, 1, SRC)], corpus="2 x 40HC by sea")))
    assert sc.mode == "SEA-FCL-ANY" and sc.totals == {"USD": Fraction(1200)}
    assert any("EXW (ex works) or FOB" in q for q in sc.questions) and not sc.missing_charges


def test_fob_still_removes_origin_charges_when_stated():
    rates = [R(1, "Pickup", "200", basis="per shipment", section="Origin"), R(2, "Docs", "50", basis="per shipment")]
    sc = only(run(make(rates, [], [], [], corpus="sea FOB LCL 2 CBM")))
    assert sc.totals == {"USD": Fraction(50)}


def test_the_default_currency_is_used_and_said_when_none_is_written():
    inp = make([R(1, "Docs", "50", cur="", basis="per shipment"), R(2, "Handling", "30", cur="USD", basis="per shipment")],
               [], [], corpus="sea FOB LCL")
    inp.default_currency = "INR"
    sc = only(run(inp))
    assert sc.totals == {"INR": Fraction(50), "USD": Fraction(30)}
    assert any(f.kind == "ASSUMPTION" and "INR" in f.text for f in sc.flags)
    assert "INR" in cost_text(run(inp))


def test_without_a_default_currency_an_unwritten_currency_is_not_calculated():
    sc = only(run(make([R(1, "Docs", "50", cur="", basis="per shipment")], [], [], corpus="sea FOB LCL")))
    assert sc.included == [] and "currency" in sc.lines[0].note


def test_no_rates_at_all_is_reported():
    res = run(make([], AIR_FACTS, AIR_DIMS))
    assert res.state == "CANNOT" and any("no rates" in f.text for f in res.flags)


# ------------------------------------------------------------------ the independent check
def test_independent_check_catches_a_wrong_line_total_and_a_wrong_sum():
    res = calculate(make([R(1, "Air freight", "5", basis="per kg")], AIR_FACTS, AIR_DIMS))
    assert verify(res) == []
    sc = res.scenarios[0]
    sc.lines[0].total = Fraction(501)
    assert any("larger of quantity x rate" in p for p in verify(res))
    sc.lines[0].total = Fraction(500)
    sc.totals["USD"] = Fraction(499)
    assert any("does not equal the sum" in p for p in verify(res))


def test_independent_check_catches_a_double_counted_line_and_an_origin_line_in_fob():
    res = calculate(make([R(1, "Air freight", "5", basis="per kg")], AIR_FACTS, AIR_DIMS))
    sc = res.scenarios[0]
    sc.lines.append(dataclasses.replace(sc.lines[0]))
    sc.totals["USD"] = Fraction(1000)
    assert any("counted twice" in p for p in verify(res))
    sc.lines.pop()
    sc.lines[0].section = "Origin"
    assert any("origin charge inside an FOB total" in p for p in verify(res))


# ------------------------------------------------------------------ the reply text
def test_reply_is_plain_verdict_first_shows_working_source_and_never_claims_approval():
    res = run(make([R(1, "Air freight", "5", basis="per kg", validity="valid till 31 Dec 2026"),
                    R(2, "Delivery order")], AIR_FACTS + [F("CUSTOMER", "Example Traders")], AIR_DIMS))
    text = cost_text(res)
    assert text.splitlines()[0].startswith("This is a partial cost calculation")
    assert "100 kg chargeable weight x USD 5.00 = USD 500.00 -> USD 500.00" in text
    assert "Source: this email, the email text" in text
    assert "Customer: Example Traders" in text and "Packages: Not found" in text
    assert "Missing charge: Delivery order" in text
    assert "These rates apply only to this shipment" in text
    assert "Nobody has approved it" in text and "approved by" not in text.lower()
    assert text.rstrip().endswith("Regards,\nAdvantaaLogix")
    assert not any(ch in text for ch in "😀✅❌")


def test_indian_grouping_for_rupees_and_western_for_other_currencies():
    res = run(make([R(1, "Pickup", "250000", cur="INR", basis="per shipment"), R(2, "Air freight", "250000", basis="per shipment")],
                   AIR_FACTS, AIR_DIMS))
    text = cost_text(res)
    assert "INR 2,50,000" in text and "USD 250,000" in text


def test_quoted_text_is_stripped_so_our_own_earlier_reply_is_not_read_as_rates():
    body = "Please use 6 per kg.\n\n> Air freight USD 5 per kg\nOn Fri, 4 Dec 2026, Agent wrote:\nAir freight USD 5 per kg"
    assert strip_quotes(body) == "Please use 6 per kg."


@pytest.mark.parametrize("basis,kind", [("per kg", "KG"), ("per 40' container", "CONTAINER"), ("per CBM", "CBM"),
                                        ("per W/M", "WM"), ("per shipment", "SHIPMENT"), ("per AWB", "SHIPMENT"),
                                        ("per BL", "SHIPMENT"), ("per carton", "PACKAGE"), ("", "UNKNOWN"),
                                        ("% of value", "PERCENT")])
def test_basis_words(basis, kind):
    assert basis_kind(basis)[0] == kind


def test_a_comma_that_could_mean_thousands_or_a_decimal_is_not_guessed():
    sc = only(run(make([R(1, "Pickup", "1,000", basis="per shipment")], AIR_FACTS, AIR_DIMS)))
    assert sc.included == [] and "two ways" in sc.lines[0].note


def test_money_is_shown_with_two_decimals_but_never_rounded():
    res = run(make([R(1, "Air freight", "4.355", basis="per kg")], [F("GROSS_WEIGHT", "100 kg")], [D("10", "10", "10")]))
    text = cost_text(res)
    assert "USD 435.50" in text and "USD 4.355" in text            # padded zero; the 3-decimal rate is kept in full


def test_thousands_comma_is_settled_by_the_inr_currency_or_the_emails_dot_style():
    sc = only(run(make([R(1, "Delivery order", "3,500", cur="Rs", basis="per shipment")], AIR_FACTS, AIR_DIMS)))
    assert sc.totals == {"INR": Fraction(3500)} and "read as" in sc.lines[0].note
    # USD with a comma: unresolved unless the email writes decimals with a point
    sc = only(run(make([R(1, "Pickup", "1,000", basis="per shipment")], AIR_FACTS, AIR_DIMS, corpus="air freight FOB")))
    assert sc.included == []
    sc = only(run(make([R(1, "Pickup", "1,000", basis="per shipment"), R(2, "Air freight", "4.35", basis="per kg")],
                       AIR_FACTS, AIR_DIMS, corpus="air freight FOB rate 4.35 per kg")))
    assert sc.totals == {"USD": Fraction(1000) + Fraction(435)}


def test_a_validity_range_is_judged_by_its_end_date_and_a_start_date_alone_is_not_an_expiry():
    from advantaalogix_agent.services.cost_engine import validity_end
    assert validity_end("Valid from 01/12/2026 to 15/12/2026") == dt.date(2026, 12, 15)
    assert validity_end("Valid from 01/12/2026") is None
    assert validity_end("valid till 31 Dec 2026") == dt.date(2026, 12, 31)
    rates = [R(1, "Air freight", "5", basis="per kg", validity="01/12/2026 to 15/12/2026")]
    sc = only(run(make(rates, AIR_FACTS + [F("VALIDITY", "Valid from 01/12/2026 to 15/12/2026")], AIR_DIMS)))
    assert not any(f.kind == "EXPIRED" for f in sc.flags) and len(sc.validity_text) == 1       # the same dates once
    sc = only(run(make([R(1, "Air freight", "5", basis="per kg", validity="Valid from 01/12/2026 to 05/12/2026")],
                       AIR_FACTS, AIR_DIMS)))
    assert any(f.kind == "EXPIRED" and "05-Dec-2026" in f.text for f in sc.flags)


def test_the_reply_lists_only_sources_that_were_actually_used():
    bad = R(2, "AWB fee", "25", basis="per shipment", verified=False, unverified_reason="not written")
    bad.source = "this email, not found"
    res = run(make([R(1, "Air freight", "5", basis="per kg"), bad], AIR_FACTS, AIR_DIMS))
    assert "not found" not in " ".join(res.sources)


def test_full_container_rate_with_no_unit_is_taken_as_per_container_and_says_so():
    rates = [R(1, "Ocean Freight", "3300", cur="USD", basis=""), R(2, "THC", "300", cur="USD", basis="")]
    inp = make(rates, conts=[Cont("2", "40HC", 1, 1, SRC)], corpus="by sea FCL FOB 2 x 40HC")
    sc = only(run(inp))
    assert sc.totals == {"USD": Fraction(2 * 3300 + 2 * 300)}
    assert any("taken as per container" in f.text for f in sc.flags)
    assert all("taken as per container" in ln.working for ln in sc.included)


def test_no_unit_is_still_not_guessed_when_it_is_not_a_full_container():
    rates = [R(1, "Handling", "300", cur="USD", basis="")]
    sc = only(run(make(rates, AIR_FACTS, AIR_DIMS)))
    assert sc.totals == {} or sc.included == []
    assert any("does not say what the rate is per" in ln.note for ln in sc.lines)


def test_charges_held_back_for_the_same_reason_are_explained_once():
    rates = [R(1, "THC", "300", cur="USD", basis=""), R(2, "Seal fee", "11", cur="USD", basis=""),
             R(3, "Agency", "60", cur="USD", basis="")]
    text = cost_text(run(make(rates, AIR_FACTS, AIR_DIMS)))
    assert text.count("does not say what the rate is per") == 1 and "This applies to 3 charges:" in text
    assert "THC" in text and "Seal fee" in text and "Agency" in text
