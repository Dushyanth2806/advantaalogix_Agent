import pytest

from advantaalogix_agent.documents.types import Page
from advantaalogix_agent.models.enums import UseCase
from advantaalogix_agent.schemas.classification import (DocType, DocumentGuess, EmailClassification, Intent,
                                                        IntentScore)
from advantaalogix_agent.services.guard import check_value, literal_in_source
from advantaalogix_agent.services.routing import decide


def page(text, **kw):
    return Page("doc.pdf", kw.pop("number", 1), text, kw.pop("source", "text_layer"), **kw)


# ---------------- guard ----------------
@pytest.mark.parametrize("value,text,expected", [
    ("074 0572 0783", "MAWB 074-05720783 dated 20/07/2026", True),       # spacing and punctuation differ
    ("kernex microsystems", "Consignee: KERNEX   MICROSYSTEMS (INDIA)", True),
    ("EUR 769,637.00", "Amount: EUR 769,637.00", True),
    ("EUR 769,637.00", "Amount: EUR 20,154.40", False),
    ("INV-99812", "Invoice number INV-9981", False),                     # not a prefix match of a longer id
    ("", "anything", False),
    ("16", "Packages: 16", True),
    ("16", "Container 1678", False),                                     # short values need whole-word match
    ("940800", "invoice 9408001", False),                                # not inside a longer number
    ("36.61", "rate 136.61", False),
    ("36.61", "rate 36,61 per unit", True),                              # decimal comma is only a punctuation change
])
def test_literal_in_source(value, text, expected):
    assert literal_in_source(value, [text]) is expected


def test_guard_rejects_values_not_in_source_and_uncertain_ocr():
    clean = [page("Invoice 940800 total 20,154.40")]
    assert check_value("940800", clean).ok
    r = check_value("940801", clean)
    assert not r.ok and r.reason == "not_in_source"
    scan = [page("Total 769,637 and rate 36.61", source="ocr", uncertain_numbers=("36.61",))]
    assert check_value("769,637", scan).ok
    r = check_value("36.61", scan)
    assert not r.ok and r.reason == "uncertain_ocr"          # present, but the OCR was unsure: never verified


def test_guard_ignores_unreadable_pages():
    assert not check_value("940800", [page("", readable=False)]).ok


# ---------------- routing ----------------
def cls(intents, refs=(), customer=None, docs=(), needs_human=False, reason="", summary="s"):
    return EmailClassification(intents=[IntentScore(intent=i, confidence=c) for i, c in intents],
                               shipment_references=list(refs), customer_name=customer, documents=list(docs),
                               summary=summary, needs_human=needs_human, human_reason=reason)


PAGES = [page("Subject: Docs for HAWB ISCMH459062 from KEUS AUTOMATION PVT. LTD. invoice LTD2026")]


def test_clear_high_confidence_goes_to_module(make_settings):
    d = decide(cls([(Intent.DOCUMENTS, 0.93)]), make_settings(), PAGES, 0)
    assert (d.route, d.use_case, d.reasons) == ("MODULE", UseCase.DOCUMENTS, [])


@pytest.mark.parametrize("intents,reason_part", [
    ([(Intent.COST, 0.4)], "not sure enough"),
    ([(Intent.UNCLEAR, 0.9)], "could not work out"),
    ([], "could not work out"),
    ([(Intent.COST, 0.9), (Intent.DOCUMENTS, 0.6)], "more than one thing"),
])
def test_unsure_or_mixed_requests_go_to_a_person(make_settings, intents, reason_part):
    d = decide(cls(intents), make_settings(), PAGES, 0)
    assert d.route == "HUMAN" and any(reason_part in r for r in d.reasons)


def test_weak_second_intent_does_not_block(make_settings):
    d = decide(cls([(Intent.COST, 0.92), (Intent.SERVICE, 0.2)]), make_settings(), PAGES, 0)
    assert d.route == "MODULE" and d.use_case is UseCase.COST


def test_claude_asking_for_a_person_is_respected(make_settings):
    d = decide(cls([(Intent.COST, 0.95)], needs_human=True, reason="two shipments mixed"), make_settings(), PAGES, 0)
    assert d.route == "HUMAN" and d.reasons == ["the request needs a person to look at it"]
    assert d.claude_reason == "two shipments mixed"          # kept for the audit log, not for the reply


def test_funds_is_on_hold(make_settings):
    d = decide(cls([(Intent.FUNDS, 0.97)]), make_settings(), PAGES, 0)
    assert d.route == "HOLD" and d.use_case is UseCase.FUNDS and "not switched on" in d.reasons[0]


def test_thresholds_are_config(make_settings):
    strict = make_settings(classification_min_confidence=0.95)
    assert decide(cls([(Intent.COST, 0.9)]), strict, PAGES, 0).route == "HUMAN"
    lax = make_settings(classification_min_confidence=0.5)
    assert decide(cls([(Intent.COST, 0.55)]), lax, PAGES, 0).route == "MODULE"


def test_invented_identifiers_and_customer_are_dropped(make_settings):
    docs = [DocumentGuess(attachment_index=1, doc_type=DocType.HAWB, confidence=0.9,
                          references=["ISCMH459062", "ZZ-NOT-THERE"])]
    d = decide(cls([(Intent.DOCUMENTS, 0.9)], refs=["LTD2026", "MADE-UP-1"], customer="Imaginary Corp",
                   docs=docs), make_settings(), PAGES, 1)
    assert sorted(d.references) == ["ISCMH459062", "LTD2026"]
    assert sorted(d.dropped_references) == ["MADE-UP-1", "ZZ-NOT-THERE"]
    assert d.customer_name is None
    ok = decide(cls([(Intent.DOCUMENTS, 0.9)], customer="KEUS AUTOMATION PVT. LTD."), make_settings(), PAGES, 0)
    assert ok.customer_name == "KEUS AUTOMATION PVT. LTD."


def test_document_types_low_confidence_other_and_bad_index_ignored(make_settings):
    docs = [DocumentGuess(attachment_index=1, doc_type=DocType.PACKING_LIST, confidence=0.9, references=[]),
            DocumentGuess(attachment_index=2, doc_type=DocType.MAWB, confidence=0.3, references=[]),
            DocumentGuess(attachment_index=9, doc_type=DocType.HAWB, confidence=0.99, references=[]),
            DocumentGuess(attachment_index=1, doc_type=DocType.HAWB, confidence=0.99, references=[])]
    d = decide(cls([(Intent.DOCUMENTS, 0.9)], docs=docs), make_settings(), PAGES, 2)
    assert d.doc_types == {1: DocType.PACKING_LIST, 2: DocType.OTHER}


def test_garbage_confidences_are_clamped(make_settings):
    d = decide(cls([(Intent.COST, 7.0), (Intent.SALES, -3.0)]), make_settings(), PAGES, 0)
    assert d.confidence == 1.0 and d.route == "MODULE"
