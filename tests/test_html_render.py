from email import message_from_bytes, policy

from advantaalogix_agent.gmail.html_render import text_to_html
from advantaalogix_agent.gmail.mime_builder import build_reply

TEXT = ("NOT READY YET: I still need a catalogue.\n\nDOCUMENTS RECEIVED\n- Invoice: a<b>.pdf\n\nWhat to send:\n"
        "1. Please send it\n   Source: https://dgft.gov.in/x?a=1&b=2\n\nOPTION: Air\n----------\nline\n\nRegards,\nAdvantaaLogix\n")

REPORT = ("A. SHIPMENT INFORMATION\n- Shipment type: Air\n- Invoice number: INV-1\n\nB. VERIFICATION RESULTS\n"
          "Rule 1 - x\n  Result: FAIL - Discrepancy detected\n  Expected: y\n\nC. WHAT NEEDS ATTENTION\n"
          "1. a.pdf - Gross weight [REVIEW REQUIRED]\n   First document: 1\n   Second document: 2\n"
          "2. b.pdf - Net weight [FAIL]\n   Second document: 3\n\nD. OVERALL VERIFICATION STATUS\n"
          "VERIFICATION FAILED - One or more discrepancies detected.\n")


def test_headings_are_bold_and_everything_is_escaped():
    h = text_to_html(TEXT)
    assert "<b>DOCUMENTS RECEIVED</b>" in h and "<b>OPTION: Air</b>" in h and "<b>What to send:</b>" in h
    assert "background" not in h
    assert "NOT READY YET: I still need a catalogue." in h and "<b>NOT READY" not in h
    assert "a&lt;b&gt;.pdf" in h and "<b>.pdf" not in h and "----------" not in h
    assert '<a href="https://dgft.gov.in/x?a=1&amp;b=2">' in h and "Regards,<br>AdvantaaLogix" in h


def test_structure_is_real_html_so_outlook_yahoo_and_company_mail_show_it_in_order():
    h = text_to_html(TEXT)
    assert "pre-wrap" not in h and "white-space" not in h                  # Outlook ignores it and shows one paragraph
    assert "<ul" in h and "<li" in h and "<ol" in h and "<br>" in h and "<p style" in h
    assert 'Invoice: a&lt;b&gt;.pdf</li>' in h
    assert "color:#222" not in h and "charset=utf-8" in h                  # no forced colour (dark mode), declared charset


def test_report_status_words_are_coloured_and_lists_keep_their_order():
    h = text_to_html(REPORT)
    for head in ("A. SHIPMENT INFORMATION", "B. VERIFICATION RESULTS", "C. WHAT NEEDS ATTENTION", "D. OVERALL VERIFICATION STATUS"):
        assert f"<b>{head}</b>" in h
    assert '<b style="color:#c62828">FAIL</b>' in h and '<b style="color:#b26a00">REVIEW REQUIRED</b>' in h
    assert '<b style="color:#c62828">VERIFICATION FAILED</b>' in h
    assert h.index("<ul") < h.index("Rule 1") < h.index("<ol")               # bullets, then the rule, then the numbered issues
    assert "First document: 1<br>" in h.replace("&nbsp;", "")               # continuation lines stay inside their item


def test_a_reply_without_html_gets_both_parts():
    msg = message_from_bytes(build_reply(from_address="a@x.com", to_address="b@x.com", original_subject="s",
                                         body_text=TEXT, body_html=text_to_html(TEXT)), policy=policy.default)
    assert msg.get_body(("plain",)).get_content().startswith("NOT READY YET") and "<html" in msg.get_body(("html",)).get_content()


def test_script_in_the_text_stays_inert():
    h = text_to_html("<script>alert(1)</script>\nHello")
    assert "<script>" not in h and "&lt;script&gt;" in h


def test_bold_marks_make_the_error_text_bold_in_html_and_vanish_from_plain_text():
    from advantaalogix_agent.gmail.html_render import BOLD_OFF, BOLD_ON, strip_markers
    line = f"1. {BOLD_ON}Gross weight:{BOLD_OFF} a.pdf says: 5 kg. {BOLD_ON}the weights are not the same.{BOLD_OFF}"
    h = text_to_html("MISTAKES" + chr(10) + line)
    assert "<b>Gross weight:</b> a.pdf says: 5 kg. <b>the weights are not the same.</b>" in h and BOLD_ON not in h and BOLD_OFF not in h
    assert "background" not in h and "<b>a.pdf" not in h                     # bold only, never a highlighter; the file name is not bold
    assert strip_markers(line) == "1. Gross weight: a.pdf says: 5 kg. the weights are not the same."
    assert "<b>x</b>" not in text_to_html("a <b>x</b>") and "&lt;b&gt;x&lt;/b&gt;" in text_to_html("a <b>x</b>")   # typed tags stay inert
