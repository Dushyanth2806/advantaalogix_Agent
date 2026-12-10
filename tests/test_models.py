import datetime as dt
from decimal import Decimal

import pytest
from sqlalchemy.exc import IntegrityError

from advantaalogix_agent.models.base import Base
from advantaalogix_agent.models.tables import EmailRecord, ExtractedField, Quotation, QuotationLine


def test_expected_tables_exist_and_funds_tables_do_not():
    names = set(Base.metadata.tables)
    expected = {"email_record", "attachment", "document", "extracted_field", "shipment_case",
                "comparison_result", "correction_request", "approval", "quotation", "quotation_line",
                "rate_source", "customer", "contact", "booking", "opportunity", "followup",
                "service_request", "reminder_job", "processing_log", "agent_execution", "app_state"}
    assert expected <= names
    assert not {"bank_statement", "transaction", "match"} & names  # funds is on hold


def test_decimal_round_trip_is_exact(session):
    q = Quotation(reference_code="Q-D")
    session.add(q)
    session.flush()
    line = QuotationLine(quotation_id=q.id, description="Air freight", qty=Decimal("200.0"),
                         unit_rate=Decimal("25.94"), minimum=Decimal("0.1"),
                         line_total=Decimal("5188.00"), currency="CNY")
    session.add(line)
    session.commit()
    session.expire_all()
    got = session.get(QuotationLine, line.id)
    assert got.line_total == Decimal("5188.00") and isinstance(got.line_total, Decimal)
    assert got.unit_rate == Decimal("25.94")
    assert got.minimum == Decimal("0.1")


def test_float_money_is_refused(session):
    q = Quotation(reference_code="Q-F")
    session.add(q)
    session.flush()
    session.add(QuotationLine(quotation_id=q.id, description="x", line_total=5188.0))
    with pytest.raises(Exception, match="float refused"):
        session.flush()


def test_gmail_id_and_message_id_are_unique(session):
    session.add(EmailRecord(gmail_id="g1", message_id="<a@x>"))
    session.commit()
    session.add(EmailRecord(gmail_id="g1", message_id="<b@x>"))
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()
    session.add(EmailRecord(gmail_id="g2", message_id="<a@x>"))
    with pytest.raises(IntegrityError):
        session.flush()


def test_datetimes_are_utc_aware_and_naive_refused(session):
    when = dt.datetime(2026, 12, 4, 10, 0, tzinfo=dt.timezone(dt.timedelta(hours=5, minutes=30)))
    e = EmailRecord(gmail_id="g3", message_id="<c@x>", received_at=when)
    session.add(e)
    session.commit()
    session.expire_all()
    got = session.get(EmailRecord, e.id).received_at
    assert got == when and got.utcoffset() == dt.timedelta(0)
    session.add(EmailRecord(gmail_id="g4", message_id="<d@x>", received_at=dt.datetime(2026, 1, 1)))
    with pytest.raises(Exception, match="naive datetime refused"):
        session.flush()


def test_extracted_field_stores_source_details(session):
    e = EmailRecord(gmail_id="g5", message_id="<e@x>")
    session.add(e)
    session.flush()
    f = ExtractedField(document_id=1, page=2, field_name="invoice_total", value="20154.40",
                       snippet="Total EUR 20,154.40", confidence=Decimal("0.97"), guard_passed=True)
    assert f.page == 2 and f.snippet and f.guard_passed
