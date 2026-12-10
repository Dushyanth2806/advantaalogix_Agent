from types import SimpleNamespace

from PIL import Image

from advantaalogix_agent.core.exceptions import LLMError
from advantaalogix_agent.core.llm import AnthropicLLM
from advantaalogix_agent.documents.types import DocumentText, Page
from advantaalogix_agent.documents.vision import needs_vision, render_page_jpeg, upgrade_scans
from advantaalogix_agent.models.tables import AgentExecution, ExtractionCache, ProcessingLog
from advantaalogix_agent.schemas.classification import DocType
from advantaalogix_agent.schemas.vision import PageTranscript
from advantaalogix_agent.services.checkpoints import PASS, REVIEW, run_document_verification
from advantaalogix_agent.services.extraction_guard import guard_extraction
from advantaalogix_agent.services.rules import load_rules

from .fake_llm import extraction
from .test_checkpoints import CFG, air, invoice, item, packing
from .verify_factory import make_doc

TRANSCRIPT = "Consignee: MAYURI ASSOCIATES\nCAR NO: AAEFM1365LCNHYD4\nNo. of pieces 29 gross weight 179.0 K"


class VisionLLM:
    def __init__(self, text=TRANSCRIPT, fail=False):
        self.text, self.fail, self.calls = text, fail, []

    def read_image(self, **kw):
        self.calls.append(kw)
        if self.fail:
            raise LLMError("scripted failure")
        return PageTranscript(text=self.text, unreadable=["shipper box"])


def scan_file(tmp_path, name="scan.png"):
    path = tmp_path / name
    Image.new("RGB", (2400, 1800), "white").save(path)
    return path


def scanned_doc(confidence=60.0, readable=True, sha="a" * 64):
    return DocumentText("scan.png", sha, [Page("scan.png", 1, "garbled text here for the page" if readable else "", "image",
                                                confidence=confidence, readable=readable)])


def test_only_poor_scanned_pages_need_the_image(make_settings):
    s = make_settings(vision_min_confidence=85)
    assert needs_vision(Page("x", 1, "t", "ocr", confidence=60.0), s)
    assert needs_vision(Page("x", 1, "", "image", confidence=20.0, readable=False), s)
    assert not needs_vision(Page("x", 1, "t", "ocr", confidence=92.0), s)
    assert not needs_vision(Page("x", 1, "t", "text_layer"), s)             # a text page is never sent


def test_the_image_is_shrunk_and_sent_as_jpeg(make_settings, tmp_path):
    s = make_settings(vision_max_edge_px=1000)
    b64 = render_page_jpeg(scan_file(tmp_path), 1, s)
    import base64, io
    img = Image.open(io.BytesIO(base64.b64decode(b64)))
    assert img.format == "JPEG" and max(img.size) == 1000
    assert render_page_jpeg(tmp_path / "missing.png", 1, s) is None


def test_off_by_default_nothing_is_sent(make_settings, session, tmp_path):
    llm, doc = VisionLLM(), scanned_doc()
    assert upgrade_scans(session, make_settings(), llm, [SimpleNamespace(path=scan_file(tmp_path))], [doc]) == 0
    assert llm.calls == [] and doc.pages[0].source == "image"


def test_a_poor_page_is_replaced_by_the_transcript_and_audited_without_content(make_settings, session, tmp_path):
    s = make_settings(vision_fallback_enabled=True)
    llm, doc = VisionLLM(), scanned_doc()
    assert upgrade_scans(session, s, llm, [SimpleNamespace(path=scan_file(tmp_path))], [doc]) == 1
    page = doc.pages[0]
    assert page.source == "vision" and page.text == TRANSCRIPT and page.ocr_text == "garbled text here for the page"
    assert "read from its image" in page.warnings[0] and "1 place(s)" in page.warnings[0]
    call = llm.calls[0]
    assert call["images"][0][0] == "image/jpeg" and "UNTRUSTED" in call["system"] and call["schema"] is PageTranscript
    log = session.query(ProcessingLog).filter_by(action="vision_read").one()
    assert "pages sent=1" in log.detail and "MAYURI" not in log.detail


def test_failure_budget_and_saved_extractions_keep_the_scan_reading(make_settings, session, tmp_path):
    s = make_settings(vision_fallback_enabled=True, vision_max_pages=1)
    row = SimpleNamespace(path=scan_file(tmp_path))
    bad = scanned_doc()
    assert upgrade_scans(session, s, VisionLLM(fail=True), [row], [bad]) == 0 and bad.pages[0].source == "image"
    two = DocumentText("scan.png", "b" * 64, [Page("scan.png", 1, "garbled one two three four", "image", confidence=50.0),
                                               Page("scan.png", 2, "garbled one two three four", "image", confidence=50.0)])
    llm = VisionLLM()
    assert upgrade_scans(session, s, llm, [row], [two]) == 1 and len(llm.calls) == 1 and "only 1 poor pages" in two.warnings[0]
    session.add(ExtractionCache(sha256="c" * 64, prompt_version=__import__("advantaalogix_agent.agents.extractor", fromlist=["x"]).EXTRACT_PROMPT_VERSION, payload="{}"))
    session.flush()
    llm2, cached = VisionLLM(), scanned_doc(sha="c" * 64)
    assert upgrade_scans(session, s, llm2, [row], [cached]) == 0 and llm2.calls == []        # already extracted: not sent again


def test_a_short_or_empty_transcript_is_not_used(make_settings, session, tmp_path):
    s = make_settings(vision_fallback_enabled=True)
    doc = scanned_doc()
    assert upgrade_scans(session, s, VisionLLM(text="  "), [SimpleNamespace(path=scan_file(tmp_path))], [doc]) == 0
    assert doc.pages[0].source == "image"


def test_the_guard_marks_values_that_only_the_image_showed():
    page = Page("m.pdf", 1, TRANSCRIPT, "vision", readable=True, ocr_text="Consignee: MAYURI ASSOCIATES")
    doc = DocumentText("m.pdf", "d" * 64, [page])
    data = guard_extraction(extraction(DocType.MAWB, "618-1", [("CONSIGNEE", "MAYURI ASSOCIATES"), ("CAR_NO", "AAEFM1365LCNHYD4"),
                                                               ("GROSS_WEIGHT", "999 KG")]), doc)
    by = {f.name: f for f in data.fields}
    assert not by["CONSIGNEE"].from_image and by["CAR_NO"].from_image               # the scan reader also saw the consignee
    assert "GROSS_WEIGHT" not in by and any("999 KG" in d for d in data.dropped)     # a value not on the page is still dropped


def test_values_read_from_an_image_are_never_a_plain_pass_or_fail():
    cfg = dict(CFG)
    docs = [invoice(), packing(), *air()]
    plain = run_document_verification(docs, load_rules(), cfg)
    assert item(plain, "CAR_NO")[0].status == PASS
    for d in docs:
        if d.doc_type == "MAWB":
            for f in d.fields:
                f.from_image = f.name in ("CAR_NO", "CONSIGNEE")
            d.vision_pages = [1]
    seen = run_document_verification(docs, load_rules(), cfg)
    car = item(seen, "CAR_NO")[0]
    assert car.status == REVIEW and any(i.field == "Values read from an image" for i in car.issues)
    assert any("Read from the page image by Claude" in line for line in seen.info)
    assert item(seen, "NET_GROSS")[0].status == PASS                                  # checks that used no image value are untouched
    wrong = [invoice(), packing(), *air(mawb_car="OTHER")]
    for d in wrong:
        for f in d.fields:
            f.from_image = d.doc_type == "MAWB" and f.name == "CAR_NO"
    assert item(run_document_verification(wrong, load_rules(), cfg), "CAR_NO")[0].status == REVIEW       # not a hard FAIL on an image reading


def test_missing_value_on_a_vision_page_says_even_from_its_image():
    from advantaalogix_agent.services.checkpoints import _why_absent
    d = make_doc("MAWB", [("MAWB_NO", "1")], key="1")
    d.scan_confidence, d.vision_pages = 60.0, [1]
    assert "even from its image" in _why_absent(d, "shipper")


def test_the_client_sends_the_image_and_records_the_call_without_content(session, make_settings):
    sent = {}

    class Fake:
        class messages:
            @staticmethod
            def parse(**kw):
                sent.update(kw)
                return SimpleNamespace(stop_reason="end_turn", parsed_output=PageTranscript(text="x" * 30, unreadable=[]),
                                       usage=SimpleNamespace(input_tokens=10, output_tokens=5))

    llm = AnthropicLLM(make_settings(anthropic_model="m"), client=Fake)
    out = llm.read_image(purpose="vision_transcribe", system="s", user="u", images=[("image/jpeg", "QUJD")],
                         schema=PageTranscript, session=session, prompt_version="v")
    block = sent["messages"][0]["content"]
    assert out.text == "x" * 30 and block[0]["type"] == "image" and block[0]["source"]["data"] == "QUJD" and block[1]["text"] == "u"
    row = session.query(AgentExecution).filter_by(purpose="vision_transcribe").one()
    assert row.status == "ok" and row.input_tokens == 10
