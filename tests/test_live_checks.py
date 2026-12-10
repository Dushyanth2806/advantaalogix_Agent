"""Phase 10: carrier tracking and ICEGATE HSN check, with a fake browser (the tests never touch the web)."""
import datetime as dt

import pytest

from advantaalogix_agent.schemas.hsn import AltCode, LineJudgement, OfficialItem
from advantaalogix_agent.schemas.tracking import TrackingRead
from advantaalogix_agent.services import browser
from advantaalogix_agent.services.browser import BLOCKED, FAILED, OK, PageResult, detect_block, with_retry
from advantaalogix_agent.services.docdata import DocData, DocField
from advantaalogix_agent.services.hsn_check import run_hsn
from advantaalogix_agent.services.live_checks import add_sections, live_sections
from advantaalogix_agent.services.replies import SIGNATURE
from advantaalogix_agent.services.tracking import collect_refs, run_tracking

from .fake_llm import ScriptedLLM

NOW = dt.datetime(2026, 12, 7, 10, 15, tzinfo=dt.timezone.utc)
PAGE = ("Tracking result\nBill of lading ABCD12345\nStatus: Loaded on vessel\nLatest event: 05-Dec-2026 Loaded\n"
        "Vessel: SEA STAR\nVoyage: 045E\nPort of loading: Shenzhen\nPort of discharge: Chennai\nETA 20-Dec-2026\n"
        "Container MSKU1234565")


class FakeFetcher:
    def __init__(self, result=None):
        self.calls = []
        self.result = result or PageResult(OK, "u", text=PAGE, retrieved_at=NOW)

    def lookup(self, url, reference):
        self.calls.append((url, reference))
        return self.result


def f(name, value):
    return DocField(name=name, value=value, page=1, snippet=value)


def bill(carrier="Maersk Line", bl="ABCD12345", **extra):
    fields = [f("CARRIER", carrier), f("BL_NO", bl), f("VESSEL", "SEA STAR"), f("VOYAGE_NO", "045E"),
              f("PORT_OF_LOADING", "Shenzhen"), f("PORT_OF_DISCHARGE", "Chennai"), f("ETA", "20-Dec-2026")]
    fields = [x for x in fields if x.value]
    return DocData(filename="bl.pdf", doc_type="BILL_OF_LADING", fields=fields, containers=[{"number": "MSKU1234565"}], **extra)


def read(**kw):
    base = dict(found=True, reference_shown="ABCD12345", status="Loaded on vessel", last_event="05-Dec-2026 Loaded",
                vessel="SEA STAR", voyage="045E", origin_port="Shenzhen", destination_port="Chennai", eta="20-Dec-2026",
                container_numbers=["MSKU1234565"])
    base.update(kw)
    return TrackingRead(**base)


@pytest.fixture
def settings(make_settings):
    return make_settings(tracking_enabled=True, icegate_enabled=True)


def track(settings, data, tr=None, fetcher=None):
    fetcher = fetcher or FakeFetcher()
    llm = ScriptedLLM(web={TrackingRead: tr or read()})
    return run_tracking(None, settings, llm, fetcher, data), fetcher


def text(section):
    return "\n".join(section.lines)


# ---------- browser rules ----------
def test_a_captcha_or_login_page_is_detected_and_a_normal_page_is_not():
    assert "security check" in detect_block("Please tick: I am not a robot")
    assert detect_block("Please log in to continue")
    assert detect_block("Access Denied")
    assert detect_block(PAGE) == ""


def test_a_failed_load_is_tried_once_more_and_a_block_is_never_retried():
    calls = []

    def fail():
        calls.append(1)
        return PageResult(FAILED, "u", reason="x")
    assert with_retry(fail, "u").attempts == 2 and len(calls) == 2
    calls.clear()

    def block():
        calls.append(1)
        return PageResult(BLOCKED, "u", reason="captcha")
    assert with_retry(block, "u").outcome == BLOCKED and len(calls) == 1


def test_no_browser_is_made_when_both_look_ups_are_off(make_settings):
    assert browser.make_fetcher(make_settings()) is None


# ---------- tracking ----------
def test_one_carrier_site_only_is_opened_and_status_has_the_retrieval_time(settings):
    sec, fetcher = track(settings, [bill()])
    assert fetcher.calls == [("https://www.maersk.com/tracking/parcel", "ABCD12345")]
    t = text(sec)
    assert sec.state == "DONE" and "07-Dec-2026 10:15 UTC" in t and "Status from the carrier page: Loaded on vessel" in t
    assert "- BL or booking number: Match" in t and "- Container numbers: Match" in t and "- Vessel: Match" in t
    assert "- Arrival date (ETA): Match" in t


def test_a_disagreement_with_the_documents_is_shown_with_both_values(settings):
    page = PAGE + " Vessel: OCEAN QUEEN ETA 25-Dec-2026 Container MSKU7654321"
    sec, _ = track(settings, [bill()], tr=read(vessel="OCEAN QUEEN", eta="25-Dec-2026", container_numbers=["MSKU7654321"]),
                   fetcher=FakeFetcher(PageResult(OK, "u", text=page, retrieved_at=NOW)))
    t = text(sec)
    assert "- Vessel: Mismatch - documents: SEA STAR (in bl.pdf); carrier page: OCEAN QUEEN" in t
    assert "- Arrival date (ETA): Mismatch" in t
    assert "Not on the carrier page: MSKU1234565" in t and "Not in the documents: MSKU7654321" in t


def test_a_value_claude_invents_that_is_not_on_the_page_is_dropped(settings):
    sec, _ = track(settings, [bill()], tr=read(vessel="GHOST SHIP", status="Delivered to consignee"))
    t = text(sec)
    assert "GHOST SHIP" not in t.split("Compared")[0] and "was not clearly on the carrier page" in t
    assert "Delivered" not in t.split("Compared")[0] or "is not used" in t
    assert "- Vessel: Not found on the carrier page" in t


def test_no_carrier_named_means_no_site_is_opened_and_the_sender_is_asked(settings):
    sec, fetcher = track(settings, [bill(carrier="")])
    assert fetcher.calls == [] and sec.state == "NEEDS_CARRIER" and "Please tell me which carrier" in text(sec)


def test_two_carriers_named_means_no_site_is_opened(settings):
    d = bill()
    d.fields.append(f("CARRIER", "CMA CGM"))
    sec, fetcher = track(settings, [d])
    assert fetcher.calls == [] and "more than one carrier (Maersk, CMA CGM)" in text(sec)


def test_documents_that_disagree_on_the_bl_number_are_reported_not_chosen(settings):
    other = bill(bl="ZZZZ99999")
    other.filename = "other.pdf"
    sec, fetcher = track(settings, [bill(), other])
    assert fetcher.calls == [] and sec.state == "DISAGREE"
    assert "ABCD12345 (in bl.pdf); ZZZZ99999 (in other.pdf)" in text(sec)


def test_indigo_is_unable_to_verify_with_the_link_and_nothing_is_opened(settings):
    sec, fetcher = track(settings, [bill(carrier="IndiGo Cargo")])
    t = text(sec)
    assert fetcher.calls == [] and sec.state == "UNABLE" and "Unable to verify" in t and "https://cargo.goindigo.in" in t


def test_a_security_block_stops_with_the_link_and_no_status(settings):
    sec, _ = track(settings, [bill()], fetcher=FakeFetcher(PageResult(BLOCKED, "u", reason="the page asked for a security check")))
    t = text(sec)
    assert sec.state == "BLOCKED" and "I stopped" in t and "do not get past security checks" in t and "Status from" not in t


def test_a_page_that_never_loads_is_reported_with_the_link(settings):
    sec, _ = track(settings, [bill()], fetcher=FakeFetcher(PageResult(FAILED, "u", reason="timeout", attempts=2)))
    assert sec.state == "FAILED" and "after 2 tries" in text(sec) and "https://www.maersk.com" in text(sec)


def test_a_page_with_no_result_says_not_found_and_invents_no_status(settings):
    sec, _ = track(settings, [bill()], tr=read(found=False, status="", last_event=""))
    assert sec.state == "NOT_FOUND" and "Not found" in text(sec) and "Status from" not in text(sec)


def test_tracking_switched_off_says_so_and_gives_the_link(make_settings):
    sec = run_tracking(None, make_settings(), ScriptedLLM(), None, [bill()])
    assert sec.state == "NOT_RUN" and "live tracking is switched off" in text(sec)


def test_nothing_is_added_when_the_documents_have_no_reference(settings):
    assert run_tracking(None, settings, ScriptedLLM(), FakeFetcher(), [DocData(filename="x", doc_type="PACKING_LIST")]) is None


def test_an_invalid_air_waybill_is_not_used_as_a_reference():
    d = DocData(filename="a", doc_type="MAWB", fields=[f("MAWB_NO", "123-45678901")])
    assert collect_refs([d]).awb == []


# ---------- HSN / ICEGATE ----------
OFFICIAL_PAGE = ("Tariff 85369090\nElectrical apparatus for switching or protecting electrical circuits\n"
                 "Other apparatus\nParts of switches\nBasic Customs Duty 10%")


def invoice(rows):
    return DocData(filename="inv.pdf", doc_type="COMMERCIAL_INVOICE", line_items=rows)


def official(**kw):
    base = dict(found=True, heading_text="Electrical apparatus for switching or protecting electrical circuits",
                subheading_text="Other apparatus", item_text="Parts of switches", duty_lines=["Basic Customs Duty 10%"])
    base.update(kw)
    return OfficialItem(**base)


def hsn(settings, rows, off=None, judge=None, fetcher=None):
    llm = ScriptedLLM(web={OfficialItem: off or official(),
                           LineJudgement: judge or LineJudgement(result="MATCH", reason="The description names switch parts.", alternatives=[])})
    fetcher = fetcher or FakeFetcher(PageResult(OK, "u", text=OFFICIAL_PAGE, retrieved_at=NOW))
    return "\n".join(run_hsn(None, settings, llm, fetcher, [invoice(rows)])), fetcher, llm


ROW = {"line_no": "1", "description": "Switch parts", "hsn": "85369090"}


def test_a_matching_line_is_reported_with_official_text_source_time_and_duty(settings):
    t, fetcher, _ = hsn(settings, [ROW])
    assert fetcher.calls == [("https://www.icegate.gov.in/Webappl/Trade-Guide-on-Imports", "85369090")]
    assert "Result: MATCH" in t and "source: ICEGATE / CBIC, read 07-Dec-2026 10:15 UTC" in t
    assert "Duty shown by ICEGATE (as in its table: unit, rate of duty, import policy): Basic Customs Duty 10%" in t
    assert t.rstrip().endswith("must be confirmed by the customs broker before filing.")


def test_mismatch_and_partial_are_always_reported_with_what_to_do(settings):
    t, _, _ = hsn(settings, [ROW], judge=LineJudgement(result="MISMATCH", reason="It is a plastic enclosure.",
                                                       alternatives=[AltCode(code="39269099", reason="plastics article")]))
    assert "Result: MISMATCH" in t and "Alternative codes to consider (for the broker to check, not official): 39269099" in t
    assert "the supplier or customs broker must confirm code 85369090 (MISMATCH)" in t


def test_a_line_with_no_hsn_or_a_bad_hsn_is_missing_and_not_looked_up(settings):
    t, fetcher, _ = hsn(settings, [{"line_no": "1", "description": "Cable", "hsn": ""},
                                   {"line_no": "2", "description": "Plug", "hsn": "85x1"}])
    assert fetcher.calls == [] and t.count("Result: MISSING") == 2 and "No HSN code is written" in t and "not valid" in t


def test_the_same_code_is_looked_up_once(settings):
    t, fetcher, _ = hsn(settings, [ROW, dict(ROW, line_no="2", description="Switch parts, large")])
    assert len(fetcher.calls) == 1 and t.count("Result: MATCH") == 2


def test_when_icegate_cannot_run_no_line_is_confirmed_and_nothing_is_guessed(make_settings):
    t, fetcher, llm = hsn(make_settings(), [ROW])
    assert "Result: NOT CONFIRMED" in t and "switched off" in t and "MATCH" not in t.split("Summary:")[1].split("A line")[0]
    assert fetcher.calls == [] and llm.web_calls == []


def test_a_blocked_icegate_page_is_reported_as_not_confirmed(settings):
    t, _, _ = hsn(settings, [ROW], fetcher=FakeFetcher(PageResult(BLOCKED, "u", reason="the page asked for a security check")))
    assert "Result: NOT CONFIRMED" in t and "security check" in t


def test_a_code_icegate_does_not_know_is_not_replaced_by_a_guess(settings):
    t, _, llm = hsn(settings, [ROW], off=official(found=False))
    assert "could not be confirmed on ICEGATE. I have not guessed a replacement" in t and "LineJudgement" not in llm.web_calls


def test_official_wording_that_is_not_on_the_page_is_dropped(settings):
    t, _, _ = hsn(settings, [ROW], off=official(heading_text="Invented heading", subheading_text="", item_text=""))
    assert "Invented heading" not in t and "Result: NOT CONFIRMED" in t


def test_a_match_whose_reason_has_an_invented_figure_is_downgraded(settings):
    t, _, _ = hsn(settings, [ROW], judge=LineJudgement(result="MATCH", reason="Duty is 99999 percent.", alternatives=[]))
    assert "Result: PARTIAL" in t and "withheld" in t


def test_a_result_word_claude_makes_up_becomes_partial(settings):
    t, _, _ = hsn(settings, [ROW], judge=LineJudgement(result="PERFECT", reason="ok", alternatives=[]))
    assert "Result: PARTIAL" in t


def test_documents_without_hsn_lines_add_nothing(settings):
    assert run_hsn(None, settings, ScriptedLLM(), None, [DocData(filename="pl.pdf", doc_type="PACKING_LIST",
                                                                  line_items=[{"description": "x", "hsn": ""}])]) is None


# ---------- glue ----------
def test_sections_go_before_the_sign_off_in_text_and_html(settings):
    body = "Report line.\n\n" + SIGNATURE + "\n"
    html_body = "<html><body><p>Report</p><p>Regards,<br>AdvantaaLogix</p></body></html>"
    t, h = add_sections(body, html_body, ["Shipment tracking\nA & B"])
    assert t.index("Shipment tracking") < t.index("Regards,") and t.rstrip().endswith("AdvantaaLogix")
    assert "A &amp; B" in h and h.index("Shipment tracking") < h.index("Regards,")


def test_one_section_failing_does_not_stop_the_other(settings, session):
    class Boom:
        def lookup(self, url, reference):
            raise RuntimeError("x")
    llm = ScriptedLLM(web={})
    out = live_sections(session, settings, llm, Boom(), [bill(), invoice([ROW])])
    assert any("internal error" in s for s in out) and len(out) == 2


def test_the_carrier_is_found_from_the_flight_number_prefix_and_the_report_says_so(settings):
    d = DocData(filename="mawb.pdf", doc_type="MAWB", fields=[f("MAWB_NO", "312 KMG 93428661"), f("FLIGHT_NO", "6E9654")])
    sec, fetcher = track(settings, [d])
    t = text(sec)
    assert fetcher.calls == [] and sec.state == "UNABLE" and "Carrier: IndiGo Cargo (taken from the flight number 6E9654)" in t
    assert "Air waybill number: 31293428661 - Unable to verify" in t and "https://cargo.goindigo.in" in t


def test_a_flight_prefix_of_another_airline_does_not_pick_indigo(settings):
    d = DocData(filename="mawb.pdf", doc_type="MAWB", fields=[f("MAWB_NO", "312 KMG 93428661"), f("FLIGHT_NO", "EK9654")])
    sec, _ = track(settings, [d])
    assert sec.state == "NEEDS_CARRIER"


def test_a_heading_that_is_the_start_of_the_declared_code_is_not_an_invented_figure(settings):
    t, _, _ = hsn(settings, [ROW], judge=LineJudgement(result="MATCH", reason="It fits heading 8536 and subheading 853690.", alternatives=[]))
    assert "Result: MATCH" in t


def test_the_withheld_figure_is_named(settings):
    t, _, _ = hsn(settings, [ROW], judge=LineJudgement(result="MATCH", reason="Duty is 99999 percent.", alternatives=[]))
    assert "(99999)" in t
