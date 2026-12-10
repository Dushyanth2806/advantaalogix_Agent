from decimal import Decimal

import pytest
from pydantic import ValidationError

from advantaalogix_agent.core.settings import ApprovalKind, CustomerRecipientRule


def test_defaults_are_safe(make_settings):
    s = make_settings()
    assert s.allowed_senders == []
    assert s.rate_source == "EMAIL"
    # owner decision 2026-12-05: no approvals, replies go to the sender, never to customers
    assert s.auto_send_routine_replies is True
    assert not any([s.approval_required_cost, s.approval_required_documents,
                    s.approval_required_sales, s.approval_required_service])
    assert s.default_volumetric_divisor == Decimal("6000")
    assert s.thread_reply_limit_hours == 24
    assert s.customer_recipient_rule is CustomerRecipientRule.DISABLED


def test_env_map_and_comma_lists(make_settings, monkeypatch):
    monkeypatch.setenv("ALLOWED_SENDERS", " Owner@Example.com , @advantaalogix.com ")
    monkeypatch.setenv("REMINDER_DAYS", "14,3,7,7")
    monkeypatch.setenv("POLL_INTERVAL_SECONDS", "30")
    s = make_settings()
    assert s.allowed_senders == ["owner@example.com", "@advantaalogix.com"]
    assert s.reminder_days == [3, 7, 14]
    assert s.poll_interval_seconds == 30


def test_only_email_rate_source_is_accepted(make_settings):
    with pytest.raises(ValidationError):
        make_settings(rate_source="DATABASE")


@pytest.mark.parametrize("bad", {"approval_expiry_hours": 0, "poll_interval_seconds": 0,
                                 "default_volumetric_divisor": Decimal("0")}.items())
def test_invalid_numbers_rejected(make_settings, bad):
    with pytest.raises(ValidationError):
        make_settings(**{bad[0]: bad[1]})


def test_sender_allowlist_exact_and_domain(make_settings):
    s = make_settings(allowed_senders="a@x.com,@corp.com")
    assert s.is_sender_allowed("A@X.com")
    assert s.is_sender_allowed("anyone@corp.com")
    assert not s.is_sender_allowed("anyone@evilcorp.com")
    assert not s.is_sender_allowed("b@x.com")
    assert not s.is_sender_allowed("")
    assert not s.is_sender_allowed("not-an-address")


def test_empty_allowlist_allows_nobody(make_settings):
    assert not make_settings().is_sender_allowed("a@x.com")


def test_approver_check_and_test_override(make_settings):
    s = make_settings(approver_quotation="boss@x.com", allowed_senders="owner@x.com")
    assert s.is_approver(ApprovalKind.QUOTATION, "BOSS@x.com") == (True, False)
    assert s.is_approver(ApprovalKind.QUOTATION, "owner@x.com") == (False, False)
    assert s.is_approver(ApprovalKind.DOCUMENT_CLEARANCE, "boss@x.com") == (False, False)

    t = make_settings(approver_quotation="boss@x.com", allowed_senders="owner@x.com",
                      test_mode_approver_override=True)
    assert t.is_approver(ApprovalKind.DOCUMENT_CLEARANCE, "owner@x.com") == (True, True)
    # the override never lets a non-allowlisted sender approve
    assert t.is_approver(ApprovalKind.QUOTATION, "stranger@x.com") == (False, False)


def test_secrets_not_in_repr(make_settings):
    s = make_settings(anthropic_api_key="sk-ant-secret-value-123", gmail_token_json='{"refresh_token":"1//abc"}')
    text = repr(s) + str(s)
    assert "sk-ant-secret-value-123" not in text
    assert "1//abc" not in text
    assert s.anthropic_api_key.get_secret_value() == "sk-ant-secret-value-123"
