"""The model comparison (services/model_compare.py): it must show every difference, count failures and never stop on one."""
from advantaalogix_agent.schemas.classification import DocType, Intent
from advantaalogix_agent.schemas.extraction import FieldName, FieldValue, LineItem
from advantaalogix_agent.schemas.hsn import AltCode, LineJudgement, OfficialItem
from advantaalogix_agent.services import model_compare as mc
from advantaalogix_agent.documents.types import DocumentText, Page
from advantaalogix_agent.gmail.types import ParsedEmail
from tests.fake_llm import ScriptedLLM, classification, extraction


def _email():
    return ParsedEmail(gmail_id="g", thread_id="t", message_id="<m@x>", in_reply_to=None, references=[], sender="owner@example.com",
                       subject="Please verify", date=None, body_text="Documents attached.", sender_name="Owner")


def official(heading="Switches", item=""):
    return OfficialItem(found=True, heading_text=heading, subheading_text="", item_text=item, duty_lines=[])


def test_the_comparison_counts_same_and_different_answers_and_lists_the_differences(make_settings):
    s = make_settings()
    rep = mc.Report()
    page = "Heading 8536 Switches"
    a = ScriptedLLM(web={OfficialItem: official(), LineJudgement: LineJudgement(result="PARTIAL", reason="r", alternatives=[AltCode(code="85371000", reason="x")])})
    b = ScriptedLLM(web={OfficialItem: official(), LineJudgement: LineJudgement(result="MATCH", reason="r", alternatives=[])})
    mc.compare_hsn(a, b, s, s, "85369090", page, ["switch parts"], rep)
    assert rep.summary() == {"hsn_text": (1, 1), "hsn_verdict": (0, 1)}                         # same wording copied, different verdict
    text = "\n".join(mc.render(rep))
    assert "hsn_verdict" in text and "PARTIAL" in text and "MATCH" in text and "0/1 same" in text and "other codes suggested differ" in text
    c = ScriptedLLM(web={OfficialItem: official(heading="Electrical switches"), LineJudgement: LineJudgement(result="PARTIAL", reason="r", alternatives=[AltCode(code="85371000", reason="x")])})
    rep2 = mc.Report()
    mc.compare_hsn(a, c, s, s, "85369090", page, ["switch parts"], rep2)
    assert rep2.summary() == {"hsn_text": (0, 1), "hsn_verdict": (1, 1)}                         # different copied wording, same verdict


def test_a_failing_call_is_counted_and_does_not_stop_the_comparison(make_settings):
    s = make_settings()
    rep = mc.Report()
    good = ScriptedLLM(web={OfficialItem: official(), LineJudgement: LineJudgement(result="MATCH", reason="r", alternatives=[])})

    class Broken:
        def parse(self, **kw):
            raise RuntimeError("boom")

    mc.compare_hsn(good, Broken(), s, s, "85369090", "page", ["x"], rep)
    assert rep.rows == [] and len(rep.errors) == 1 and "tested model" in rep.errors[0]
    assert "calls that failed" in "\n".join(mc.render(rep))


def test_extraction_differences_name_the_values_only_one_model_read(make_settings):
    s = make_settings()
    rep = mc.Report()
    doc = DocumentText("inv.pdf", pages=[Page("inv.pdf", 1, "COMMERCIAL INVOICE\nInvoice no. 5\nTotal 100", "text_layer")])
    doc.sha256 = "b" * 64
    base = [("INVOICE_NO", "5"), ("INVOICE_TOTAL", "100")]
    a = ScriptedLLM(extractions={"inv.pdf": extraction(DocType.COMMERCIAL_INVOICE, "5", base)})
    b = ScriptedLLM(extractions={"inv.pdf": extraction(DocType.COMMERCIAL_INVOICE, "5", base[:1])})
    mc.compare_extraction(a, b, s, s, doc, None, "inv", rep)
    summ = rep.summary()
    assert summ["extraction"][1] == 5 and summ["extraction"][0] == 4                            # only the fields differ
    diff = [r for r in rep.rows if not r.same][0]
    assert "INVOICE_TOTAL" in diff.note and "only the main model" in diff.note
    same = mc.Report()
    mc.compare_extraction(a, a, s, s, doc, None, "inv", same)
    assert all(r.same for r in same.rows) and "NO DIFFERENCES" in "\n".join(mc.render(same))


def test_classification_differences_are_listed_per_point(make_settings):
    s = make_settings(allowed_senders=["owner@example.com"])
    a = ScriptedLLM(classify=classification(Intent.DOCUMENTS, 0.95, refs=["INV-1"]))
    b = ScriptedLLM(classify=classification(Intent.COST, 0.95, refs=["INV-1"]))
    rep = mc.Report()
    mc.compare_classification(a, b, s, s, _email(), [], "email x", rep)
    by = {r.note: r.same for r in rep.rows}
    assert by["request"] is False and by["references"] is True and by["documents"] is True and set(by) == {"request", "also", "documents", "references"}
    same = mc.Report()
    mc.compare_classification(a, a, s, s, _email(), [], "email x", same)
    assert all(r.same for r in same.rows)
