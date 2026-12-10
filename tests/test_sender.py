import datetime as dt

import pytest
from sqlalchemy import select

from advantaalogix_agent.core.settings import CustomerRecipientRule
from advantaalogix_agent.gmail.mock_gateway import DryRunGateway, MockGateway
from advantaalogix_agent.gmail.sender import RecipientKind, send_reply
from advantaalogix_agent.models.base import utc_now
from advantaalogix_agent.models.enums import ApprovalStatus, EmailStatus
from advantaalogix_agent.models.status import transition
from advantaalogix_agent.models.tables import Approval, EmailRecord, OutgoingMessage

from .eml_factory import AGENT, OWNER


@pytest.fixture
def settings(make_settings):
    # customer mail is OFF by default (owner decision); these tests switch it on to test the approval check
    return make_settings(allowed_senders=OWNER, agent_mailbox=AGENT,
                         customer_recipient_rule=CustomerRecipientRule.APPROVER_SUPPLIED)


@pytest.fixture
def gw(tmp_path):
    return MockGateway(tmp_path)


def send(session, gw, settings, to=OWNER, thread="t1", **kw):
    return send_reply(session, gw, settings, to_address=to, original_subject="Docs", body_text="Hello",
                      thread_id=thread, **kw)


def test_sent_only_when_gmail_returns_an_id(session, gw, settings):
    r = send(session, gw, settings)
    assert r.outcome == "SENT" and r.gmail_message_id == "mock-sent-0001" and r.sent
    row = session.scalars(select(OutgoingMessage)).one()
    assert row.outcome == "SENT" and row.to_address == OWNER and row.gmail_message_id == "mock-sent-0001"


def test_no_permission_means_draft_prepared_never_sent(session, gw, settings):
    gw.allow_send = False
    r = send(session, gw, settings)
    assert r.outcome == "DRAFT_PREPARED" and not r.sent and len(gw.drafts) == 1 and gw.sent == []


def test_gateway_failure_is_blocked_not_crash(session, settings):
    class Broken(MockGateway):
        def send(self, *a, **k):
            raise RuntimeError("network down")
        def create_draft(self, *a, **k):
            raise RuntimeError("network down")
    r = send(session, Broken("."), settings)
    assert r.outcome == "BLOCKED" and "RuntimeError" in r.reason


@pytest.mark.parametrize("to", ["stranger@evil.example", "a@x.com, owner@example.com", "owner@example.com\r\nBcc: x@y.z",
                                "", "no-at-sign", AGENT])
def test_recipient_rechecked_at_send(session, gw, settings, to):
    r = send(session, gw, settings, to=to)
    assert r.outcome == "BLOCKED" and gw.sent == [] and gw.drafts == []


def test_domain_allowlist_entries_work(session, gw, make_settings):
    s = make_settings(allowed_senders="@corp.example", agent_mailbox=AGENT)
    assert send(session, gw, s, to="anyone@corp.example").sent
    assert send(session, gw, s, to="anyone@other.example", thread="t2").outcome == "BLOCKED"


def test_dry_run_sends_nothing_and_says_so(session, tmp_path, settings):
    printed = []
    inner = MockGateway(tmp_path)
    r = send(session, DryRunGateway(inner, printed.append), settings)
    assert r.outcome == "DRY_RUN" and not r.sent and inner.sent == [] and inner.drafts == []
    assert "REPLY NOT SENT" in printed[0] and "Hello" in printed[0]


def test_second_reply_in_same_thread_within_24h_is_blocked(session, gw, settings):
    assert send(session, gw, settings).sent
    r = send(session, gw, settings)
    assert r.outcome == "BLOCKED" and "24 hours" in r.reason
    assert len(gw.sent) == 1
    assert send(session, gw, settings, thread="other-thread").sent       # different thread is fine


def test_reply_allowed_again_after_the_person_writes_again(session, gw, settings):
    assert send(session, gw, settings).sent
    session.scalars(select(OutgoingMessage)).one().created_at = utc_now() - dt.timedelta(seconds=5)
    session.add(EmailRecord(gmail_id="g-new", message_id="<new@x>", thread_id="t1", sender=OWNER))
    session.flush()
    assert send(session, gw, settings).sent


def test_ignored_or_duplicate_messages_do_not_reopen_the_thread(session, gw, settings):
    assert send(session, gw, settings).sent
    for n, status in enumerate((EmailStatus.IGNORED, EmailStatus.DUPLICATE)):
        rec = EmailRecord(gmail_id=f"g{n}", thread_id="t1", sender=OWNER)
        session.add(rec)
        transition(session, rec, status, actor="agent")
    assert send(session, gw, settings).outcome == "BLOCKED"


def test_thread_limit_expires_and_is_configurable(session, gw, make_settings):
    s = make_settings(allowed_senders=OWNER, agent_mailbox=AGENT, thread_reply_limit_hours=24)
    assert send(session, gw, s).sent
    old = session.scalars(select(OutgoingMessage)).one()
    old.created_at = utc_now() - dt.timedelta(hours=25)
    session.flush()
    assert send(session, gw, s).sent
    off = make_settings(allowed_senders=OWNER, agent_mailbox=AGENT, thread_reply_limit_hours=0)
    assert send(session, gw, off).sent and send(session, gw, off).sent


_codes = iter(f"AL-APR-{n:06d}" for n in range(1, 1000))


def _approval(session, status=None, kind="QUOTATION"):
    a = Approval(code=next(_codes), kind=kind, ref_type="Quotation", ref_id=1)
    session.add(a)
    session.flush()
    if status:
        transition(session, a, status, actor="sunitha")
    return a


def test_customer_mail_needs_a_recorded_approval(session, gw, settings):
    cust = "customer@client.example"
    kw = dict(to=cust, recipient_kind=RecipientKind.CUSTOMER)
    assert send(session, gw, settings, **kw).outcome == "BLOCKED"                              # none
    assert send(session, gw, settings, approval_id=_approval(session).id, **kw).outcome == "BLOCKED"   # still OPEN
    rej = _approval(session, ApprovalStatus.REJECTED)
    assert send(session, gw, settings, approval_id=rej.id, **kw).outcome == "BLOCKED"
    assert gw.sent == []
    ok = _approval(session, ApprovalStatus.APPROVED)
    assert send(session, gw, settings, approval_id=ok.id, **kw).sent


def test_approval_of_another_kind_does_not_release_a_quotation(session, gw, settings):
    a = _approval(session, ApprovalStatus.APPROVED, kind="DOCUMENT_CLEARANCE")
    r = send(session, gw, settings, to="customer@client.example", recipient_kind=RecipientKind.CUSTOMER,
             approval_id=a.id)
    assert r.outcome == "BLOCKED"


def test_customer_sending_can_be_disabled_in_config(session, gw, make_settings):
    s = make_settings(allowed_senders=OWNER, agent_mailbox=AGENT,
                      customer_recipient_rule=CustomerRecipientRule.DISABLED)
    a = _approval(session, ApprovalStatus.APPROVED)
    r = send(session, gw, s, to="customer@client.example", recipient_kind=RecipientKind.CUSTOMER, approval_id=a.id)
    assert r.outcome == "BLOCKED" and "disabled" in r.reason


def test_customers_are_never_mailed_by_default(session, gw, make_settings):
    s = make_settings(allowed_senders=OWNER, agent_mailbox=AGENT)       # default config
    a = _approval(session, ApprovalStatus.APPROVED)
    r = send(session, gw, s, to="customer@client.example", recipient_kind=RecipientKind.CUSTOMER, approval_id=a.id)
    assert r.outcome == "BLOCKED" and "disabled" in r.reason and gw.sent == []
