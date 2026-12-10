"""The short verification reply: Claude words verified findings, Python guards every sentence. Values are invented."""
from email import message_from_bytes, policy

import pytest
from sqlalchemy.orm import sessionmaker

from advantaalogix_agent.core.settings import Settings
from advantaalogix_agent.gmail.mock_gateway import MockGateway
from advantaalogix_agent.schemas.classification import DocType, DocumentGuess, EmailClassification, Intent, IntentScore
from advantaalogix_agent.schemas.short_summary import IssueSentence, ShortSummary
from advantaalogix_agent.services.report import build_report
from advantaalogix_agent.services.rules import load_rules
from advantaalogix_agent.services.short_reply import build_short_reply, sentence_ok
from advantaalogix_agent.services.verification import run_checks
from advantaalogix_agent.services.workflow import run_cycle
from advantaalogix_agent.services.doc_verify import VerificationOutcome

from .eml_factory import AGENT, OWNER, make_eml
from .fake_llm import ScriptedLLM
from .test_documents_route import HAWB_LINES, INVOICE_LINES, hawb_extraction, invoice_extraction, pdf, put
from .verify_factory import make_doc

RULES = load_rules()


def outcome_for(*docs):
    result = run_checks(list(docs), Settings(_env_file=None))
    report = build_report(result, RULES, "SC-1", 1)
    return VerificationOutcome(report, "", "", result, None, 1)


def weights():
    return [make_doc("COMMERCIAL_INVOICE", [("INVOICE_NO", "I-1"), ("GROSS_WEIGHT", "136.34 kg")], key="I1", filename="inv.pdf"),
            make_doc("HAWB", [("HAWB_NO", "H-1"), ("GROSS_WEIGHT", "137.0 kg")], key="H-1", filename="hawb.pdf")]


# ---------------- the guard ----------------
ALLOWED = "Gross weight is not the same on all documents commercial invoice 136.34 kg house air waybill 137.0 kg"


def test_a_sentence_using_only_the_findings_numbers_passes():
    assert sentence_ok("The invoice says 136.34 kg but the house air waybill says 137.0 kg.", ALLOWED)


@pytest.mark.parametrize("bad", [
    "The invoice says 136.34 kg but the waybill says 138.0 kg.",            # an invented figure
    "The weight differs by 0.66 kg.",                                        # a figure Claude calculated
    "See https://example.com for details 137.0.",                            # a link
    "Write to someone@example.com about 137.0.",                             # an address
    "", "word " * 80])
def test_invented_numbers_links_addresses_and_rambling_are_rejected(bad):
    assert not sentence_ok(bad, ALLOWED)


# ---------------- the reply ----------------
def test_claude_sentences_that_pass_the_guard_are_used():
    llm = ScriptedLLM(summary=ShortSummary(issues=[IssueSentence(
        finding_id=1, sentence="The invoice shows 136.34 kg while the house air waybill shows 137.0 kg, so one of them needs correcting.")]))
    text = build_short_reply(None, Settings(_env_file=None), llm, outcome_for(*weights()), RULES, "dushyanth kumar")
    assert text.startswith("Hi Dushyanth,\n")
    assert "1. The invoice shows 136.34 kg while the house air waybill shows 137.0 kg, so one of them needs correcting." in text
    assert "TICK-OFF" not in text and "Working:" not in text and text.rstrip().endswith("Regards,\nAdvantaaLogix")


def test_a_sentence_with_an_invented_number_is_replaced_by_fixed_wording():
    llm = ScriptedLLM(summary=ShortSummary(issues=[IssueSentence(
        finding_id=1, sentence="The weights differ by 0.66 kg between the invoice and the waybill.")]))
    text = build_short_reply(None, Settings(_env_file=None), llm, outcome_for(*weights()), RULES)
    assert "0.66" not in text and "Gross weight is not the same on all documents." in text
    assert "commercial invoice: 136.34 kg" in text and "house air waybill: 137.0 kg" in text


def test_claude_failure_still_gives_a_complete_reply():
    text = build_short_reply(None, Settings(_env_file=None), ScriptedLLM(summary=None), outcome_for(*weights()), RULES)
    assert "What needs fixing:" in text and "Gross weight is not the same on all documents." in text


def test_no_claude_client_gives_fixed_wording_and_a_plain_greeting():
    text = build_short_reply(None, Settings(_env_file=None), None, outcome_for(*weights()), RULES, "")
    assert text.startswith("Hello,\n") and "Gross weight is not the same" in text


def test_a_display_name_that_is_not_a_name_is_not_used_in_the_greeting():
    text = build_short_reply(None, Settings(_env_file=None), None, outcome_for(*weights()), RULES, "<script>x</script> 123")
    assert text.startswith("Hi Script,\n") or text.startswith("Hello,\n")
    assert "<" not in text.split("\n")[0]


def test_removed_sections_are_not_in_the_reply():
    text = build_short_reply(None, Settings(_env_file=None), None, outcome_for(*weights()), RULES)
    assert "Who should correct what" not in text and "What this tells us" not in text


def test_what_was_left_out_is_stated_not_hidden():
    from advantaalogix_agent.models.enums import Rating, Severity
    from advantaalogix_agent.services.findings import Finding
    out = outcome_for(*weights())
    out.verification.findings += [
        Finding(key="K1", check="SPELLING", group="g", title="Spelling", rating=Rating.MISMATCH, severity=Severity.MINOR),
        Finding(key="K2", check="SPELLING", group="g", title="Spelling two", rating=Rating.MISMATCH, severity=Severity.MINOR),
        Finding(key="K3", check="PAIR", group="g", title="Normal thing", rating=Rating.USUALLY_NORMAL_PLEASE_CONFIRM,
                severity=Severity.MINOR, normal_reason="usual")]
    text = build_short_reply(None, Settings(_env_file=None), None, out, RULES)
    minor = len([f for f in out.verification.findings if f.is_error and f.severity is Severity.MINOR])
    normal = len([f for f in out.verification.findings if f.is_normal])
    assert minor >= 2 and normal >= 1
    assert f"Left out of this summary: {minor} small spelling or formatting corrections and {normal} point" in text
    assert "Spelling two" not in text and "Normal thing" not in text


def test_rate_quotation_is_named_as_not_compared():
    quote = make_doc("RATE_QUOTATION", [], filename="rates.xlsx")
    text = build_short_reply(None, Settings(_env_file=None), None, outcome_for(*weights(), quote), RULES)
    assert "Not compared: rate quotation (rates.xlsx)" in text


def test_hsn_is_mentioned_only_when_a_line_is_missing_or_mismatched():
    sections_bad = ["HSN check of the goods lines in a.pdf: 2 line(s) checked.\n\nSummary: 1 MISSING, 1 PARTIAL."]
    sections_ok = ["HSN check of the goods lines in a.pdf: 2 line(s) checked.\n\nSummary: 2 PARTIAL."]
    o = outcome_for(*weights())
    assert "HSN codes: 1 MISSING, 1 PARTIAL." in build_short_reply(None, Settings(_env_file=None), None, o, RULES, "", sections_bad)
    assert "HSN codes" not in build_short_reply(None, Settings(_env_file=None), None, o, RULES, "", sections_ok)


# ---------------- through the mailbox ----------------
@pytest.fixture
def box(tmp_path):
    d = tmp_path / "mail"
    d.mkdir()
    return d


@pytest.fixture
def factory(session):
    return sessionmaker(bind=session.get_bind(), expire_on_commit=False)


def _classify(intent, conf=0.95, docs=()):
    return EmailClassification(intents=[IntentScore(intent=intent, confidence=conf)], shipment_references=[], customer_name=None,
                               documents=list(docs), summary="s", needs_human=intent is Intent.UNCLEAR, human_reason="")


def test_the_mailbox_reply_is_the_short_summary_when_the_style_is_short(factory, make_settings, box, tmp_path):
    settings = make_settings(allowed_senders=OWNER, agent_mailbox=AGENT, data_dir=tmp_path / "data",
                             verification_reply_style="short", checkpoints_enabled=False)
    put(box, "a", make_eml(message_id="<s1@x>", subject="docs", body="please check", attachments=[
        ("invoice.pdf", pdf(tmp_path, "i.pdf", INVOICE_LINES)), ("hawb.pdf", pdf(tmp_path, "h.pdf", HAWB_LINES))]))
    llm = ScriptedLLM(classify=_classify(Intent.DOCUMENTS), extractions={"invoice.pdf": invoice_extraction(), "hawb.pdf": hawb_extraction()})
    gw = MockGateway(box)
    out = run_cycle(factory, gw, settings, llm)
    assert out[0].reply == "SENT"
    body = message_from_bytes(gw.sent[0][0], policy=policy.default).get_body(("plain",)).get_content()
    assert "WHAT I CHECKED" not in body and "TICK-OFF LIST" not in body and "Documents checked:" in body
    assert body.rstrip().endswith("Regards,\nAdvantaaLogix") and len(llm.summary_calls) == 1


def test_no_assumed_request_note_and_the_documents_are_summarised_before_the_check_result(factory, make_settings, box, tmp_path):
    settings = make_settings(allowed_senders=OWNER, agent_mailbox=AGENT, data_dir=tmp_path / "data",
                             verification_reply_style="short", checkpoints_enabled=False)
    put(box, "a", make_eml(message_id="<s2@x>", subject="docs", body="see attached", attachments=[
        ("invoice.pdf", pdf(tmp_path, "i.pdf", INVOICE_LINES)), ("hawb.pdf", pdf(tmp_path, "h.pdf", HAWB_LINES))]))
    docs = [DocumentGuess(attachment_index=1, doc_type=DocType.COMMERCIAL_INVOICE, confidence=0.95, references=[]),
            DocumentGuess(attachment_index=2, doc_type=DocType.HAWB, confidence=0.95, references=[])]
    llm = ScriptedLLM(classify=_classify(Intent.UNCLEAR, 0.9, docs), extractions={"invoice.pdf": invoice_extraction(), "hawb.pdf": hawb_extraction()})
    gw = MockGateway(box)
    run_cycle(factory, gw, settings, llm)
    body = message_from_bytes(gw.sent[0][0], policy=policy.default).get_body(("plain",)).get_content()
    lines = body.split("\n\n")
    assert lines[0] in ("Hello,", "Hi Test,") or lines[0].startswith(("Hello", "Hi "))
    assert lines[1] == "Thank you for sending the documents." and "You did not say what you needed" not in body
    assert "What the documents say:" in body and body.index("What the documents say:") < body.index("Check result:")
