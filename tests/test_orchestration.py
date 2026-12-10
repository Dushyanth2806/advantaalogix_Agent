"""Phase 11: tracking requests by email, and one mailbox with several kinds of email, including a failure."""
import datetime as dt
import email
import email.policy

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from advantaalogix_agent.core.exceptions import TransientError
from advantaalogix_agent.gmail.mock_gateway import MockGateway
from advantaalogix_agent.models.enums import EmailStatus, UseCase
from advantaalogix_agent.models.tables import EmailRecord, ServiceRequest
from advantaalogix_agent.schemas.classification import Intent
from advantaalogix_agent.schemas.service import CustomerAsk, ServiceExtraction
from advantaalogix_agent.schemas.track_request import TrackRequestExtraction
from advantaalogix_agent.schemas.tracking import TrackingRead
from advantaalogix_agent.services import workflow
from advantaalogix_agent.services.browser import OK, PageResult
from advantaalogix_agent.services.workflow import run_cycle

from .eml_factory import AGENT, OWNER, make_eml
from .fake_llm import ScriptedLLM, classification
from .test_sales_flow import ex as sales_ex

NOW = dt.datetime(2026, 12, 7, 10, 15, tzinfo=dt.timezone.utc)
PAGE = "Bill of lading ABCD12345 Status: Loaded on vessel Vessel: SEA STAR Container MSKU1234565"


class FakeFetcher:
    def __init__(self):
        self.calls = []

    def lookup(self, url, reference):
        self.calls.append((url, reference))
        return PageResult(OK, url, text=PAGE, retrieved_at=NOW)


@pytest.fixture
def settings(make_settings, tmp_path):
    return make_settings(allowed_senders=OWNER, agent_mailbox=AGENT, data_dir=tmp_path / "data", tracking_enabled=True)


@pytest.fixture
def factory(session):
    return sessionmaker(bind=session.get_bind(), expire_on_commit=False)


@pytest.fixture
def box(tmp_path):
    d = tmp_path / "mail"
    d.mkdir()
    return d


@pytest.fixture
def fetcher(monkeypatch):
    f = FakeFetcher()
    monkeypatch.setattr(workflow, "make_fetcher", lambda settings: f)
    return f


def put(box, name, subject, body, mid):
    (box / f"{name}.eml").write_bytes(make_eml(message_id=mid, subject=subject, body=body))


def text_of(raw):
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    return msg, msg.get_body(preferencelist=("plain",)).get_content()


def req(**kw):
    base = dict(carrier="Maersk", bl_numbers=["ABCD12345"], booking_numbers=[], container_numbers=["MSKU1234565"], air_waybills=[])
    base.update(kw)
    return TrackRequestExtraction(**base)


READ = TrackingRead(found=True, reference_shown="ABCD12345", status="Loaded on vessel", last_event="", vessel="SEA STAR",
                    voyage="", origin_port="", destination_port="", eta="", container_numbers=["MSKU1234565"])
BODY = "Please track BL ABCD12345 with Maersk, container MSKU1234565. Where is it now?"


def run(factory, settings, box, **llm):
    gw = MockGateway(box)
    out = run_cycle(factory, gw, settings, ScriptedLLM(classify=llm.pop("classify", classification(Intent.TRACKING)),
                                                       web={TrackingRead: READ}, **llm))
    return gw, out


def test_a_tracking_request_opens_only_that_carrier_and_replies_to_the_sender_only(factory, settings, box, fetcher):
    put(box, "a", "Track please", BODY, "<a@x>")
    gw, out = run(factory, settings, box, track_request=req())
    assert fetcher.calls == [("https://www.maersk.com/tracking/parcel", "ABCD12345")]
    msg, text = text_of(gw.sent[-1][0])
    assert msg["To"] == OWNER and msg["Cc"] is None and out[0].reply == "SENT"
    assert "Status from the carrier page: Loaded on vessel" in text and "07-Dec-2026 10:15 UTC" in text
    assert "Nothing was sent to the customer" in text and text.rstrip().endswith("Regards,\nAdvantaaLogix")
    with factory() as s:
        assert s.scalars(select(EmailRecord)).one().use_case is UseCase.TRACKING


def test_a_number_claude_invents_is_dropped_and_no_site_is_opened(factory, settings, box, fetcher):
    put(box, "a", "Track please", BODY, "<a@x>")
    gw, _ = run(factory, settings, box, track_request=req(bl_numbers=["ZZZZ99999"], container_numbers=["TEMU7654321"]))
    text = text_of(gw.sent[-1][0])[1]
    assert fetcher.calls == [] and "I could not find a bill of lading" in text and "'ZZZZ99999' (BL number) is not clearly written" in text


def test_no_carrier_in_the_email_means_the_sender_is_asked(factory, settings, box, fetcher):
    put(box, "a", "Track please", "Where is BL ABCD12345?", "<a@x>")
    gw, _ = run(factory, settings, box, track_request=req(carrier="", container_numbers=[]))
    assert fetcher.calls == [] and "Please tell me which carrier it is" in text_of(gw.sent[-1][0])[1]


def test_one_mailbox_with_three_kinds_of_email_and_one_failure(factory, settings, box, fetcher):
    put(box, "1", "Track please", BODY, "<t@x>")
    put(box, "2", "Fwd: enquiry", "SALESMAIL We want to ship 12 pallets of electronic goods from Shenzhen to Chennai by sea freight", "<s@x>")
    put(box, "3", "Customer", "SERVICEMAIL Priya wants booking BK-4471 moved", "<c@x>")
    put(box, "4", "Broken", "BOOMMAIL something", "<b@x>")

    def classify(user):
        if "BOOMMAIL" in user:
            raise TransientError("Claude temporarily unavailable")
        return classification(Intent.TRACKING if "BL ABCD12345" in user else Intent.SALES if "SALESMAIL" in user else Intent.SERVICE)

    service = ServiceExtraction(category="Booking", summary="The customer wants booking BK-4471 moved.", customer_name="", customer_email="",
                                references=[], asks=[], deadlines=[], suggested_reply="", needs_person_reason="")
    sales = sales_ex(source_snippet="We want to ship 12 pallets of electronic goods from Shenzhen to Chennai by sea freight",
                     customer_name="", contact_name="", contact_email="", goods="electronic goods", needs=[], quantity="",
                     ready_date="", incoterm="", transport_mode="sea freight", origin="Shenzhen", destination="Chennai")
    gw, out = run(factory, settings, box, classify=classify, track_request=req(), service=service, sales=sales)
    assert len(out) == 4 and sorted(o.outcome for o in out).count("failed") == 1
    bodies = [text_of(raw)[1] for raw, *_ in gw.sent]
    assert any("Status from the carrier page" in b for b in bodies)
    assert any("I have noted this sales enquiry" in b for b in bodies)
    assert any("I have noted this customer request" in b for b in bodies)
    assert any("something went wrong inside the agent" in b for b in bodies)      # the failure notice
    with factory() as s:
        states = sorted(r.status.value for r in s.scalars(select(EmailRecord)))
        assert states.count(EmailStatus.FAILED.value) == 1 and states.count(EmailStatus.PROCESSED.value) == 3
    # a second run does not process anything again and sends nothing more
    before = len(gw.sent)
    again = run_cycle(factory, gw, settings, ScriptedLLM(classify=classify))
    assert again == [] and len(gw.sent) == before
