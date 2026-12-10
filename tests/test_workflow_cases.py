import pytest
from .stubs import sales_module_waits  # noqa: F401
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from advantaalogix_agent.gmail.mock_gateway import MockGateway
from advantaalogix_agent.models.tables import (CaseReference, Document, EmailRecord, ProcessingLog,
                                               ShipmentCase)
from advantaalogix_agent.schemas.classification import (DocType, DocumentGuess, EmailClassification, Intent,
                                                        IntentScore)
from advantaalogix_agent.services.cases import link_references
from advantaalogix_agent.services.workflow import run_cycle

from .doc_factory import text_pdf
from .eml_factory import AGENT, OWNER, make_eml


class FakeLLM:
    def __init__(self, *results):
        self.results, self.calls = list(results), 0

    def parse(self, **kw):
        self.calls += 1
        return self.results[min(self.calls - 1, len(self.results) - 1)]


def cls(intent=Intent.SALES, conf=0.95, refs=(), docs=()):      # SALES waits for its module (Phase 8); DOCUMENTS and COST run their modules
    return EmailClassification(intents=[IntentScore(intent=intent, confidence=conf)], shipment_references=list(refs),
                               customer_name=None, documents=list(docs), summary="s", needs_human=False,
                               human_reason="")


@pytest.fixture
def settings(make_settings, tmp_path):
    return make_settings(allowed_senders=OWNER, agent_mailbox=AGENT, data_dir=tmp_path / "data")


@pytest.fixture
def factory(session):
    return sessionmaker(bind=session.get_bind(), expire_on_commit=False)


@pytest.fixture
def box(tmp_path):
    d = tmp_path / "mail"
    d.mkdir()
    return d


def pdf(tmp_path, name, line):
    return text_pdf(tmp_path / name, [[line, "More readable text so the page is not treated as a scan."]]).read_bytes()


def put(box, name, raw):
    (box / f"{name}.eml").write_bytes(raw)


def doc_guess(index=1, kind=DocType.HAWB):
    return DocumentGuess(attachment_index=index, doc_type=kind, confidence=0.95, references=[])


def test_clear_request_with_identifiers_creates_a_case_and_registers_the_document(factory, settings, box, tmp_path):
    put(box, "a", make_eml(message_id="<a@x>", body="Documents for HAWB ISCMH459062 attached.",
                           attachments=[("hawb.pdf", pdf(tmp_path, "h.pdf", "HAWB ISCMH459062 shipper consignee"))]))
    out = run_cycle(factory, MockGateway(box), settings, FakeLLM(cls(refs=["ISCMH459062"], docs=[doc_guess()])))
    assert out[0].outcome == "new" and out[0].reply is None
    with factory() as s:
        rec = s.scalars(select(EmailRecord)).one()
        case = s.get(ShipmentCase, rec.case_id)
        assert case is not None and case.reference_code == f"SC-{case.id:06d}"
        assert [r.value for r in s.scalars(select(CaseReference))] == ["ISCMH459062"]
        doc = s.scalars(select(Document)).one()
        assert (doc.case_id, doc.doc_type, doc.version_no) == (case.id, "HAWB", 1)
        notes = " ".join(str(l.detail) for l in s.scalars(select(ProcessingLog)))
        assert f"case {case.reference_code} (new)" in notes


def test_a_second_email_with_the_same_reference_joins_the_same_case(factory, settings, box, tmp_path):
    put(box, "a", make_eml(message_id="<a@x>", body="HAWB ISCMH459062 documents.",
                           attachments=[("hawb.pdf", pdf(tmp_path, "h.pdf", "HAWB ISCMH459062 first"))]))
    put(box, "b", make_eml(message_id="<b@x>", subject="More", body="Invoice for ISCMH459062 and LTD-2026-77.",
                           attachments=[("inv.pdf", pdf(tmp_path, "i.pdf", "INVOICE LTD-2026-77 total"))]))
    llm = FakeLLM(cls(refs=["ISCMH459062"], docs=[doc_guess()]),
                  cls(refs=["ISCMH459062", "LTD-2026-77"], docs=[doc_guess(1, DocType.COMMERCIAL_INVOICE)]))
    run_cycle(factory, MockGateway(box), settings, llm)
    with factory() as s:
        recs = s.scalars(select(EmailRecord).order_by(EmailRecord.id)).all()
        assert len({r.case_id for r in recs}) == 1 and recs[0].case_id is not None
        assert len(s.scalars(select(ShipmentCase)).all()) == 1
        assert sorted(r.value for r in s.scalars(select(CaseReference))) == ["ISCMH459062", "LTD-2026-77"]
        assert sorted(d.doc_type for d in s.scalars(select(Document))) == ["COMMERCIAL_INVOICE", "HAWB"]


def test_the_same_file_sent_again_is_not_registered_twice(factory, settings, box, tmp_path):
    same = pdf(tmp_path, "h.pdf", "HAWB ISCMH459062 identical file")
    put(box, "a", make_eml(message_id="<a@x>", subject="One", body="HAWB ISCMH459062 first mail.",
                           attachments=[("hawb.pdf", same)]))
    put(box, "b", make_eml(message_id="<b@x>", subject="Two", body="Resending HAWB ISCMH459062 again, different text.",
                           attachments=[("hawb_copy.pdf", same)]))
    run_cycle(factory, MockGateway(box), settings, FakeLLM(cls(refs=["ISCMH459062"], docs=[doc_guess()])))
    with factory() as s:
        assert len(s.scalars(select(Document)).all()) == 1


def test_unclear_requests_are_not_grouped_into_cases(factory, settings, box):
    put(box, "a", make_eml(message_id="<a@x>", body="Something about ISCMH459062."))
    run_cycle(factory, MockGateway(box), settings, FakeLLM(cls(Intent.UNCLEAR, 0.9, refs=["ISCMH459062"])))
    with factory() as s:
        assert s.scalars(select(ShipmentCase)).all() == [] and s.scalars(select(EmailRecord)).one().case_id is None


def test_no_identifiers_means_no_case_yet(factory, settings, box, tmp_path):
    put(box, "a", make_eml(message_id="<a@x>", body="Please check the attached.",
                           attachments=[("d.pdf", pdf(tmp_path, "d.pdf", "A document with no reference at all"))]))
    run_cycle(factory, MockGateway(box), settings, FakeLLM(cls(refs=[], docs=[doc_guess()])))
    with factory() as s:
        assert s.scalars(select(ShipmentCase)).all() == []
        assert s.scalars(select(Document)).one().case_id is None


def test_references_pointing_at_two_cases_are_left_for_a_person(factory, settings, box, tmp_path):
    with factory() as s:
        link_references(s, ["ISCMH459062"])
        link_references(s, ["LTD-2026-77"])
        s.commit()
    put(box, "a", make_eml(message_id="<a@x>", body="Both ISCMH459062 and LTD-2026-77 are mentioned here.",
                           attachments=[("d.pdf", pdf(tmp_path, "d.pdf", "Some readable text for the page here"))]))
    run_cycle(factory, MockGateway(box), settings, FakeLLM(cls(refs=["ISCMH459062", "LTD-2026-77"], docs=[doc_guess()])))
    with factory() as s:
        assert s.scalars(select(EmailRecord)).one().case_id is None
        assert len(s.scalars(select(ShipmentCase)).all()) == 2                 # nothing merged
        notes = " ".join(str(l.detail) for l in s.scalars(select(ProcessingLog)))
        assert "several cases" in notes and "not linked" in notes


@pytest.fixture(autouse=True)
def _sales_waits(sales_module_waits):
    return None
