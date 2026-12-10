"""'What the documents say': Claude's wording is used only when every number and name is in the document's values."""
from advantaalogix_agent.schemas.doc_summary import DocBullets, DocSummary
from advantaalogix_agent.services.doc_summary import line_ok, summary_lines, facts_for
from advantaalogix_agent.services.docdata import DocData, DocField
from advantaalogix_agent.services.rules import load_rules
from .fake_llm import ScriptedLLM


def awb():
    f = lambda n, v: DocField(n, v, 1, v, 0.9)
    return DocData(filename="a.pdf", doc_type="MAWB", fields=[
        f("MAWB_NO", "312-93428661"), f("SHIPPER", "ISCM China Co., Ltd., Shenzhen"), f("CONSIGNEE", "Mayuri Associates, Hyderabad"),
        f("AIRPORT_DEPARTURE", "Kunming (KMG)"), f("AIRPORT_DESTINATION", "Hyderabad (HYD)"), f("GROSS_WEIGHT", "137.0 kg"),
        f("PACKAGES", "16")])


def run(llm, settings):
    return summary_lines(None, settings, llm, [awb()], load_rules())


def test_facts_are_only_what_the_document_holds(make_settings):
    labels = [k for k, _ in facts_for(awb())]
    assert "Master air waybill number" in labels and "Gross weight" in labels and "Invoice total" not in labels


def test_checked_wording_is_used(make_settings):
    st = make_settings()
    good = DocSummary(documents=[DocBullets(doc_id=1, lines=["Route: Kunming (KMG) to Hyderabad (HYD)", "Cargo: 16 pieces, 137.0 kg gross"])])
    out = run(ScriptedLLM(), st) if False else None
    llm = ScriptedLLM(); llm.docsum = good
    text = "\n".join(run(llm, st))
    assert "Route: Kunming (KMG) to Hyderabad (HYD)" in text and "Cargo: 16 pieces, 137.0 kg gross" in text


def test_an_invented_number_or_place_sends_the_plain_lines_instead(make_settings):
    st = make_settings()
    for bad in ("Cargo: 16 pieces, 200.0 kg chargeable", "Route: Kunming to Kolkata to Hyderabad"):
        llm = ScriptedLLM(); llm.docsum = DocSummary(documents=[DocBullets(doc_id=1, lines=[bad])])
        text = "\n".join(run(llm, st))
        assert "200.0" not in text and "Kolkata" not in text and "Gross weight: 137.0 kg" in text


def test_claude_failure_gives_the_plain_lines_and_links_are_rejected(make_settings):
    st = make_settings()
    text = "\n".join(run(ScriptedLLM(), st))                      # docsum None = Claude fails
    assert text.startswith("What the documents say:") and "Shipper: ISCM China Co., Ltd., Shenzhen" in text
    assert not line_ok("Shipper: see https://x.com", "Shipper ISCM")
