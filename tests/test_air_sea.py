"""Air or sea from the documents: AWB means air, BL means sea; weak words never cause a question when a document decides."""
from advantaalogix_agent.services.cost_engine import detect_mode

WORKBOOK = "File: Packing list air.xlsx\nSheet: Shipping mark of sea\nCBM 1.2\nPort of loading"


def mode(corpus, hint=""):
    return detect_mode("", {}, corpus, False, True, hint)


def test_weak_words_both_present_and_nothing_else_asks():
    m, how, q = mode(WORKBOOK)
    assert m == "UNKNOWN-ANY" and any("air or by sea" in x for x in q)


def test_case_documents_decide_when_the_email_only_has_weak_words():
    m, how, q = mode(WORKBOOK, "AIR")
    assert not any("air or by sea" in x for x in q) and "by air (an air waybill is on file for this shipment)" in how


def test_awb_beats_weak_sea_words():
    m, how, q = mode(WORKBOOK + "\nMAWB 123-45678901")
    assert any(h.startswith("by air") for h in how) and not any("air or by sea" in x for x in q)


def test_bl_means_sea():
    m, how, q = mode("B/L no. XYZ123 attached, packing list air")
    assert any(h.startswith("by sea") for h in how)


def test_both_decisive_groups_still_ask():
    m, how, q = mode("HAWB 1 and also Bill of Lading 2")
    assert any("air or by sea" in x for x in q)
