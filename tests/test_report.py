"""Golden tests for the report text: structure, completeness of every finding, labels, readability."""
import re

import pytest

from advantaalogix_agent.core.settings import Settings
from advantaalogix_agent.models.enums import Rating, Severity
from advantaalogix_agent.services.findings import (NORMAL_LABEL, diff_findings, finding_from_dict, finding_to_dict)
from advantaalogix_agent.services.report import build_report, render_html, render_text
from advantaalogix_agent.services.rules import load_rules
from advantaalogix_agent.services.verification import run_checks

from .golden_sets import set_a, set_b, set_c

S = Settings(_env_file=None)
RULES = load_rules()
SECTION_ORDER = ["WHAT I CHECKED", "ERRORS THAT MUST BE FIXED", "POINTS TO CONFIRM", "SMALL CORRECTIONS",
                 "DOCUMENTS STILL NEEDED", "TICK-OFF LIST", "WHAT HAPPENS NEXT"]


def report_for(docs, diff=None, ref="SC-000007", version=1):
    v = run_checks(docs, S)
    r = build_report(v, RULES, ref, version, diff=diff)
    return v, r, render_text(r), render_html(r)


@pytest.fixture(scope="module")
def b():
    return report_for(set_b())


@pytest.fixture(scope="module")
def a():
    return report_for(set_a())


@pytest.fixture(scope="module")
def c():
    return report_for(set_c())


def test_verdict_is_the_first_line_and_the_case_reference_is_the_last_before_the_sign_off(b):
    v, r, text, html = b
    lines = text.splitlines()
    assert lines[0].startswith("VERDICT: Needs correction: ")
    assert lines[-4] == "Case reference: SC-000007. Version 1." and lines[-2:] == ["Regards,", "AdvantaaLogix"]
    assert text.rstrip().endswith("Regards,\nAdvantaaLogix") and "emoji" not in text


def test_verdict_counts_are_right(b, c):
    v, r, *_ = b
    errors = [f for f in v.findings if f.is_error and f.severity is not Severity.MINOR]
    assert r.verdict.startswith(f"Needs correction: {len(errors)} errors to fix, ")
    assert "points to confirm" in r.verdict and "small correction" in r.verdict and "still needed" in r.verdict
    assert c[1].verdict.startswith("Needs correction: 3 errors to fix, ") and "2 documents still needed" in c[1].verdict
    assert "has no GSTIN" in c[2] and "has no Importer Exporter Code" in c[2]    # the two missing tax numbers on the house bill


def test_sections_come_in_the_fixed_order(b):
    titles = [ln for ln in b[2].splitlines() if ln and ln.isupper() or ln.startswith(("POINTS TO CONFIRM", "SMALL CORRECTIONS", "TICK-OFF"))]
    found = [t for t in SECTION_ORDER for line in titles if line.startswith(t)]
    positions = [b[2].index(t) for t in SECTION_ORDER]
    assert positions == sorted(positions) and len(found) == len(SECTION_ORDER)


def test_every_finding_appears_with_where_both_values_why_and_action(b):
    v, r, text, html = b
    for f in v.findings:
        if f.is_error and f.severity is Severity.MINOR:                       # small corrections are listed by their content
            assert (f.observations and f.observations[0].value in text) or f.title in text, f.title
        else:
            assert f.title in text, f.title
    payment = text[text.index("ERROR 1 - The payment does not match the invoice."):]
    block = payment[: payment.index("ERROR 2")]
    assert "Where: payment advice, page 1, payment amount; commercial invoice, page 1, invoice total" in block
    assert '- payment advice (page 1, payment amount) (payment.pdf)' not in block                      # no stray text
    assert '"EUR 769637,00"' in block and '"EUR 20,154.40"' in block                                    # both values as written
    assert "Working: the payment equals the whole purchase order PO77001 (769,637)" in block
    assert "Why it matters: the bank record and the invoice will not reconcile" in block
    assert "What to do: The person responsible for payments should confirm" in block


def test_most_serious_error_comes_first(b):
    assert b[2].index("ERROR 1 - The payment does not match") < b[2].index("ERROR 2")


def test_usually_normal_items_carry_the_label_and_the_usual_reason(a):
    text = a[2]
    block = text[text.index("POINT 1"):]
    assert NORMAL_LABEL + "." in block
    assert "Usual reason: the master waybill usually names the consolidator or agent as consignee" in text
    for f in a[0].findings:
        if f.is_normal:
            title_at = text.index(f.title)
            assert NORMAL_LABEL in text[title_at: title_at + 2000]
    # and such items are never listed among the errors
    errors_part = text[text.index("ERRORS THAT MUST BE FIXED"): text.index("POINTS TO CONFIRM")]
    assert NORMAL_LABEL not in errors_part and "Usual reason" not in errors_part


def test_undecidable_items_are_labelled_as_such_with_the_exact_working(a):
    text = a[2]
    at = text.index("The chargeable weight cannot be reproduced exactly")
    block = text[at: at + 1800]
    assert "Cannot be decided from the documents - please confirm." in block
    assert "200.586666... (exactly 15,044/75) kg" in block and "airline's rounding rule is not known" in block


def test_small_corrections_list_wrong_and_correct_text(a, c):
    assert "Technical write-up, page 1: 'Lightning' should read 'Lighting'." in a[2]
    assert "House bill of lading, page 1: 'TELENGANA' should read 'TELANGANA'." in c[2]


def test_documents_still_needed_and_the_tick_off_list(c):
    text = c[2]
    needed = text[text.index("DOCUMENTS STILL NEEDED"): text.index("WHAT HAPPENS NEXT")]
    assert "- Commercial invoice: it is needed to finish checking" in needed and "- Packing list:" in needed
    assert "Send the corrected or missing documents as a reply to this email" in text


def test_tick_off_list_has_one_line_per_correction_with_who_corrects(b):
    text = b[2]
    ticks = text[text.index("TICK-OFF LIST"): text.index("WHAT HAPPENS NEXT")]
    lines = [ln for ln in ticks.splitlines() if re.match(r"\d+\. \[ \]", ln)]
    assert lines and all("corrected by" in ln or "to be checked and confirmed" in ln for ln in lines)
    assert any("current text 'DEMO MICOSYSTEMS (INDIA) LTD.'" in ln and "commercial invoice - page 1 - buyer" in ln for ln in lines)
    assert not any("current text 'DEMO MICROSYSTEMS (INDIA) LTD.'" in ln for ln in lines)   # a document that is right is not listed


def test_a_clean_set_gets_a_clean_report():
    from .verify_factory import make_doc
    ok = [make_doc("COMMERCIAL_INVOICE", [("INVOICE_NO", "I1"), ("INVOICE_DATE", "04-Nov-2026"), ("SELLER", "ACME LTD"),
                                          ("BUYER", "DEMO LTD"), ("INVOICE_TOTAL", "USD 10.00"), ("CURRENCY", "USD")], key="I1")]
    v, r, text, html = report_for(ok)
    assert text.startswith("VERDICT: No serious errors found.") or text.startswith("VERDICT: No errors found.")
    assert "Nothing more is needed" in text or "Send the corrected" in text


# ---------------- the re-check report ----------------
def test_recheck_report_says_what_is_fixed_still_open_and_new():
    first = run_checks(set_b(), S)
    docs = set_b()
    invoice = docs[1]
    invoice.line_items = invoice.line_items[:1]                                     # the supplier re-issues it with one line
    invoice.version_no = 2
    docs[0].fields.append(type(docs[0].fields[0])("PO_DATE", "01-Dec-2026", 1, "PO date: 01-Dec-2026", 0.9, False))
    second = run_checks(docs, S)
    diff = diff_findings(first.findings, second.findings)
    assert [f.title for f in diff.fixed] == ["Two or more lines on the commercial invoice are identical"]
    assert any("payment does not match" in f.title for f in diff.still_open)
    assert any("name" in f.title for f in diff.still_open)                           # the name still differs somewhere
    assert any("purchase order is dated after the invoice" in f.title for f in diff.new)
    assert any("total is not the sum of its lines" in f.title for f in diff.new)     # removing a line broke the total
    r = build_report(second, RULES, "SC-000007", 2, diff=diff)
    text = render_text(r)
    assert text.startswith(f"VERDICT: 1 of {1 + len(diff.still_open)} earlier errors fixed, "
                           f"{len(diff.still_open)} still open, 2 new problems found.")
    assert "FIXED SINCE THE LAST CHECK" in text and "STILL OPEN" in text and "NEW PROBLEMS FOUND" in text
    assert text.index("FIXED SINCE") < text.index("STILL OPEN") < text.index("NEW PROBLEMS FOUND")
    assert "Version 2." in text and text.rstrip().endswith("AdvantaaLogix")


def test_findings_survive_saving_and_loading():
    v = run_checks(set_b(), S)
    for f in v.findings:
        assert finding_from_dict(finding_to_dict(f)) == f


def test_diff_ignores_findings_that_are_not_errors():
    v = run_checks(set_a(), S)
    d = diff_findings(v.findings, v.findings)
    assert d.fixed == [] and d.new == [] and all(f.is_error for f in d.still_open)


# ---------------- html ----------------
def test_html_has_a_table_for_side_by_side_values_and_escapes_document_text(b):
    html = b[3]
    assert "<table" in html and "<th>Document</th><th>Where</th><th>As written</th>" in html and html.count("<h3>") >= 6
    from .verify_factory import make_doc
    evil = make_doc("COMMERCIAL_INVOICE", [("BUYER", "<script>alert(1)</script> LTD")], key="X1")
    other = make_doc("HAWB", [("CONSIGNEE", "DEMO LTD")])
    out = render_html(build_report(run_checks([evil, other], S), RULES, "SC-1", 1))
    assert "<script>" not in out and "&lt;script&gt;" in out


# ---------------- readability ----------------
BANNED = {"N/A", "TBD", "ASAP", "FYI", "PLS", "KINDLY REVERT", "DISCREPANCY DETECTED", "AMOUNT DISCREPANCY"}
MAX_WORDS = 45


def _own_words(text: str) -> list[str]:
    """Our own sentences: drop quoted document text, working lines and exact-difference lines."""
    keep = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith(("Working:", "Exact differences:", "Earlier version said:", "- ")) or re.match(r"\d+\. \[ \]", s):
            continue
        keep.append(re.sub(r"(\"[^\"]*\"|'[^']*')", "", s))
    return keep


@pytest.mark.parametrize("name", ["a", "b", "c"])
def test_readability_sentence_length_and_banned_words(name, request):
    text = request.getfixturevalue(name)[2]
    for line in _own_words(text):
        for sentence in re.split(r"(?<=[.!?])\s+", line):
            assert len(sentence.split()) <= MAX_WORDS, sentence
    upper = text.upper()
    assert not [w for w in BANNED if w in upper]


def test_no_unexplained_abbreviations_in_our_own_wording(b):
    own = "\n".join(_own_words(b[2]))
    for abbreviation in ("HAWB", "MAWB", "CTH", "CI NO", "PL NO", "CHGS", "WT/VAL"):
        assert abbreviation not in own
