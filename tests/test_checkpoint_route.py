"""End to end: the Document Verification checkpoint is the default reply for shipping documents."""
import pytest
from sqlalchemy import select

from advantaalogix_agent.gmail.mock_gateway import MockGateway
from advantaalogix_agent.models.tables import ProcessingLog
from advantaalogix_agent.services.workflow import run_cycle

from .eml_factory import AGENT, OWNER, make_eml
from .fake_llm import ScriptedLLM, classification
from .test_documents_route import (INVOICE_LINES, HAWB_LINES, box, body_of, factory, hawb_extraction,  # noqa: F401
                                   invoice_extraction, pdf, put)


@pytest.fixture
def settings(make_settings, tmp_path):
    return make_settings(allowed_senders=OWNER, agent_mailbox=AGENT, data_dir=tmp_path / "data")      # checkpoints on (default)


def test_the_default_reply_is_the_checkpoint_report_without_the_removed_sections(factory, settings, box, tmp_path):
    put(box, "a1", make_eml(message_id="<c1@x>", subject="Docs", body="Please verify.",
                            attachments=[("invoice.pdf", pdf(tmp_path, "i.pdf", INVOICE_LINES)),
                                         ("hawb.pdf", pdf(tmp_path, "h.pdf", HAWB_LINES))]))
    llm = ScriptedLLM(classification(refs=["INV-500"]), {"invoice.pdf": invoice_extraction(), "hawb.pdf": hawb_extraction()})
    gw = MockGateway(box)
    out = run_cycle(factory, gw, settings, llm)
    assert out[0].reply == "SENT" and len(gw.sent) == 1
    msg, text, html = body_of(gw.sent[0])
    assert msg["To"] == OWNER and msg["Cc"] is None
    assert "FINAL SUMMARY - WHAT TO DO NEXT" in text and "MISSING OR NOT CONFIRMED" in text and "NEXT STEP" in text
    for hidden in ("A. SHIPMENT INFORMATION", "B. VERIFICATION RESULTS", "MANDATORY VERIFICATION RULES", "Rule 1 -", "Shipment type",
                   "First document", "Second document"):
        assert hidden not in text.split("WHAT ELSE WAS VERIFIED")[0]                       # only what is wrong or missing is shown (passed checks come last)
    assert "PENDING REVIEW" in text and "not yet verified" in text           # no packing list came: the gross weight could not be matched
    from advantaalogix_agent.gmail.html_render import BOLD_OFF, BOLD_ON
    assert BOLD_ON not in text and BOLD_OFF not in text and chr(0xE000) not in text                 # no marks in the plain text
    mistakes = html.split("MISSING OR NOT CONFIRMED")[1].split("</ol>")[0]
    assert "<b>" in mistakes and "background" not in html                                          # the error text is bold in the HTML
    assert "Who should correct what" not in text and "What this tells us" not in text
    assert text.rstrip().endswith("AdvantaaLogix")
    assert "VERIFIED - All mandatory" not in text
    with factory() as s:                          # the audit trail holds each result, without document values
        rows = s.scalars(select(ProcessingLog).where(ProcessingLog.object_type == "Checkpoint")).all()
        assert any(r.action == "DOCUMENT_VERIFICATION" and "overall=PENDING REVIEW" in r.detail for r in rows)
        assert any(r.action == "MANDATORY_RULES:CAR_NO" for r in rows)
        assert not any("DEMO IMPORTERS" in (r.detail or "") for r in rows)
