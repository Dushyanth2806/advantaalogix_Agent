"""SQLAlchemy models (docs/DATABASE_SCHEMA.md). Funds tables are on hold and not defined.

Status columns are guarded: they may only change through status.transition().
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Optional

from sqlalchemy import Boolean, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, DecimalString, UTCDateTime, enum_type, utc_now
from .enums import (ApprovalStatus, CaseStatus, CorrectionStatus, EmailStatus, OpportunityStatus,
                    QuotationStatus, Rating, ServiceRequestStatus, Severity, UseCase)

Dec = Optional[Decimal]


def _id() -> Mapped[int]:
    return mapped_column(Integer, primary_key=True, autoincrement=True)


class EmailRecord(Base):
    __tablename__ = "email_record"
    __status_enum__ = EmailStatus
    id: Mapped[int] = _id()
    gmail_id: Mapped[str] = mapped_column(String(64), unique=True)
    message_id: Mapped[Optional[str]] = mapped_column(String(512), unique=True)
    thread_id: Mapped[Optional[str]] = mapped_column(String(64))
    sender: Mapped[Optional[str]] = mapped_column(String(320))
    subject: Mapped[Optional[str]] = mapped_column(String(998))
    received_at: Mapped[Optional[dt.datetime]] = mapped_column(UTCDateTime)
    status: Mapped[EmailStatus] = mapped_column(enum_type(EmailStatus))
    auth_result: Mapped[Optional[dict]] = mapped_column(JSON)
    fingerprint: Mapped[Optional[str]] = mapped_column(String(64), index=True)
    raw_path: Mapped[Optional[str]] = mapped_column(String(1024))
    use_case: Mapped[Optional[UseCase]] = mapped_column(enum_type(UseCase))
    case_id: Mapped[Optional[int]] = mapped_column(ForeignKey("shipment_case.id"))
    failure_reason: Mapped[Optional[str]] = mapped_column(String(500))
    duplicate_of_id: Mapped[Optional[int]] = mapped_column(ForeignKey("email_record.id"))
    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utc_now)  # ingest time

    @property
    def reference(self) -> str:
        return f"EM-{self.id:06d}"


class Attachment(Base):
    __tablename__ = "attachment"
    id: Mapped[int] = _id()
    email_id: Mapped[int] = mapped_column(ForeignKey("email_record.id"))
    filename: Mapped[str] = mapped_column(String(512))
    mime: Mapped[Optional[str]] = mapped_column(String(128))
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    path: Mapped[Optional[str]] = mapped_column(String(1024))
    page_count: Mapped[Optional[int]] = mapped_column(Integer)


class ShipmentCase(Base):
    __tablename__ = "shipment_case"
    __status_enum__ = CaseStatus
    id: Mapped[int] = _id()
    reference_code: Mapped[str] = mapped_column(String(32), unique=True)
    mode: Mapped[Optional[str]] = mapped_column(String(32))
    hawb: Mapped[Optional[str]] = mapped_column(String(64))
    mawb: Mapped[Optional[str]] = mapped_column(String(64))
    bl: Mapped[Optional[str]] = mapped_column(String(64))
    booking: Mapped[Optional[str]] = mapped_column(String(64))
    po: Mapped[Optional[str]] = mapped_column(String(64))
    invoice_no: Mapped[Optional[str]] = mapped_column(String(64))
    customer_id: Mapped[Optional[int]] = mapped_column(ForeignKey("customer.id"))
    status: Mapped[CaseStatus] = mapped_column(enum_type(CaseStatus))
    responsible_user: Mapped[Optional[str]] = mapped_column(String(320))
    version_no: Mapped[int] = mapped_column(Integer, default=1)


class CaseReference(Base):
    """Every identifier seen for a case (HAWB, MAWB, BL, booking, PO, invoice, container...). Used to group
    documents into the same shipment. value_norm is the value in capitals with only letters and digits."""
    __tablename__ = "case_reference"
    __table_args__ = (UniqueConstraint("case_id", "value_norm", name="uq_case_reference"),
                      Index("ix_case_reference_value", "value_norm"))
    id: Mapped[int] = _id()
    case_id: Mapped[int] = mapped_column(ForeignKey("shipment_case.id"))
    kind: Mapped[str] = mapped_column(String(24))        # REF when the kind is not known yet
    value: Mapped[str] = mapped_column(String(128))      # as written
    value_norm: Mapped[str] = mapped_column(String(128))


class Document(Base):
    __tablename__ = "document"
    __table_args__ = (Index("ix_document_case_type_ver", "case_id", "doc_type", "version_no"),)
    id: Mapped[int] = _id()
    case_id: Mapped[Optional[int]] = mapped_column(ForeignKey("shipment_case.id"))
    attachment_id: Mapped[Optional[int]] = mapped_column(ForeignKey("attachment.id"))
    doc_type: Mapped[Optional[str]] = mapped_column(String(64))
    doc_key: Mapped[Optional[str]] = mapped_column(String(128))   # the document's own number (invoice no...)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    version_no: Mapped[int] = mapped_column(Integer, default=1)
    supersedes_id: Mapped[Optional[int]] = mapped_column(ForeignKey("document.id"))
    received_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utc_now)


class ExtractedField(Base):
    __tablename__ = "extracted_field"
    id: Mapped[int] = _id()
    document_id: Mapped[int] = mapped_column(ForeignKey("document.id"))
    page: Mapped[Optional[int]] = mapped_column(Integer)
    field_name: Mapped[str] = mapped_column(String(128))
    value: Mapped[Optional[str]] = mapped_column(Text)
    snippet: Mapped[Optional[str]] = mapped_column(Text)
    confidence: Mapped[Dec] = mapped_column(DecimalString)
    guard_passed: Mapped[bool] = mapped_column(Boolean, default=False)


class ComparisonResult(Base):
    __tablename__ = "comparison_result"
    id: Mapped[int] = _id()
    case_id: Mapped[int] = mapped_column(ForeignKey("shipment_case.id"))
    version_no: Mapped[int] = mapped_column(Integer, default=1)
    field_group: Mapped[str] = mapped_column(String(32))
    field_name: Mapped[str] = mapped_column(String(128))
    doc_a: Mapped[Optional[str]] = mapped_column(String(512))
    doc_b: Mapped[Optional[str]] = mapped_column(String(512))
    value_a: Mapped[Optional[str]] = mapped_column(Text)
    value_b: Mapped[Optional[str]] = mapped_column(Text)
    rating: Mapped[Rating] = mapped_column(enum_type(Rating))
    severity: Mapped[Optional[Severity]] = mapped_column(enum_type(Severity))
    reason: Mapped[Optional[str]] = mapped_column(Text)
    working: Mapped[Optional[str]] = mapped_column(Text)
    finding_key: Mapped[Optional[str]] = mapped_column(String(300), index=True)   # stable across rounds
    title: Mapped[Optional[str]] = mapped_column(String(500))
    payload: Mapped[Optional[str]] = mapped_column(Text)                          # the whole finding as JSON


class CorrectionRequest(Base):
    __tablename__ = "correction_request"
    __status_enum__ = CorrectionStatus
    id: Mapped[int] = _id()
    case_id: Mapped[int] = mapped_column(ForeignKey("shipment_case.id"))
    version_no: Mapped[int] = mapped_column(Integer, default=1)
    item_no: Mapped[int] = mapped_column(Integer)
    document: Mapped[str] = mapped_column(String(512))
    page: Mapped[Optional[int]] = mapped_column(Integer)
    field: Mapped[str] = mapped_column(String(128))
    current_text: Mapped[Optional[str]] = mapped_column(Text)
    required_text: Mapped[Optional[str]] = mapped_column(Text)
    owner: Mapped[Optional[str]] = mapped_column(String(32))  # us / supplier / carrier / bank
    status: Mapped[CorrectionStatus] = mapped_column(enum_type(CorrectionStatus))
    email_id: Mapped[Optional[int]] = mapped_column(ForeignKey("email_record.id"))


class Approval(Base):
    __tablename__ = "approval"
    __status_enum__ = ApprovalStatus
    id: Mapped[int] = _id()
    code: Mapped[str] = mapped_column(String(32), unique=True)
    kind: Mapped[str] = mapped_column(String(32))
    ref_type: Mapped[str] = mapped_column(String(32))
    ref_id: Mapped[int] = mapped_column(Integer)
    approver_role: Mapped[Optional[str]] = mapped_column(String(64))
    approver_address: Mapped[Optional[str]] = mapped_column(String(320))
    decision: Mapped[Optional[str]] = mapped_column(String(16))
    decision_reason: Mapped[Optional[str]] = mapped_column(String(500))
    decided_at: Mapped[Optional[dt.datetime]] = mapped_column(UTCDateTime)
    decided_by: Mapped[Optional[str]] = mapped_column(String(320))
    expires_at: Mapped[Optional[dt.datetime]] = mapped_column(UTCDateTime)
    status: Mapped[ApprovalStatus] = mapped_column(enum_type(ApprovalStatus))
    override_flag: Mapped[bool] = mapped_column(Boolean, default=False)
    thread_id: Mapped[Optional[str]] = mapped_column(String(64))


class Customer(Base):
    __tablename__ = "customer"
    id: Mapped[int] = _id()
    name: Mapped[str] = mapped_column(String(300))
    gstin: Mapped[Optional[str]] = mapped_column(String(32))
    iec: Mapped[Optional[str]] = mapped_column(String(32))
    pan: Mapped[Optional[str]] = mapped_column(String(32))
    aliases: Mapped[Optional[list]] = mapped_column(JSON)


class Contact(Base):
    __tablename__ = "contact"
    id: Mapped[int] = _id()
    customer_id: Mapped[int] = mapped_column(ForeignKey("customer.id"))
    name: Mapped[Optional[str]] = mapped_column(String(200))
    email: Mapped[Optional[str]] = mapped_column(String(320))


class Booking(Base):
    __tablename__ = "booking"
    id: Mapped[int] = _id()
    reference: Mapped[str] = mapped_column(String(64), unique=True)
    customer_id: Mapped[Optional[int]] = mapped_column(ForeignKey("customer.id"))
    container_spec: Mapped[Optional[str]] = mapped_column(String(200))
    transport_details: Mapped[Optional[str]] = mapped_column(Text)
    state: Mapped[Optional[str]] = mapped_column(String(32))


class Quotation(Base):
    __tablename__ = "quotation"
    __status_enum__ = QuotationStatus
    id: Mapped[int] = _id()
    reference_code: Mapped[str] = mapped_column(String(32), unique=True)
    case_id: Mapped[Optional[int]] = mapped_column(ForeignKey("shipment_case.id"))
    mode: Mapped[Optional[str]] = mapped_column(String(32))
    status: Mapped[QuotationStatus] = mapped_column(enum_type(QuotationStatus))
    currency_totals: Mapped[Optional[dict]] = mapped_column(JSON)  # strings, per currency
    rate_validity: Mapped[Optional[str]] = mapped_column(String(200))
    thread_id: Mapped[Optional[str]] = mapped_column(String(64))
    source_email_id: Mapped[Optional[int]] = mapped_column(ForeignKey("email_record.id"))


class QuotationLine(Base):
    __tablename__ = "quotation_line"
    id: Mapped[int] = _id()
    quotation_id: Mapped[int] = mapped_column(ForeignKey("quotation.id"))
    section: Mapped[Optional[str]] = mapped_column(String(32))
    description: Mapped[str] = mapped_column(String(300))
    basis: Mapped[Optional[str]] = mapped_column(String(64))
    qty: Mapped[Dec] = mapped_column(DecimalString)
    unit_rate: Mapped[Dec] = mapped_column(DecimalString)
    currency: Mapped[Optional[str]] = mapped_column(String(8))
    minimum: Mapped[Dec] = mapped_column(DecimalString)
    line_total: Mapped[Dec] = mapped_column(DecimalString)
    source_email_id: Mapped[Optional[int]] = mapped_column(ForeignKey("email_record.id"))
    source_location: Mapped[Optional[str]] = mapped_column(String(300))
    flag: Mapped[Optional[str]] = mapped_column(String(64))


class RateSource(Base):
    """Where a quotation's rates came from. Rates are per shipment; there is no reusable rate table."""
    __tablename__ = "rate_source"
    id: Mapped[int] = _id()
    quotation_id: Mapped[int] = mapped_column(ForeignKey("quotation.id"))
    email_id: Mapped[Optional[int]] = mapped_column(ForeignKey("email_record.id"))
    location: Mapped[Optional[str]] = mapped_column(String(300))
    validity_text: Mapped[Optional[str]] = mapped_column(String(300))


class Opportunity(Base):
    __tablename__ = "opportunity"
    __status_enum__ = OpportunityStatus
    id: Mapped[int] = _id()
    code: Mapped[Optional[str]] = mapped_column(String(32), unique=True)
    customer_id: Mapped[Optional[int]] = mapped_column(ForeignKey("customer.id"))
    status: Mapped[OpportunityStatus] = mapped_column(enum_type(OpportunityStatus))
    origin: Mapped[Optional[str]] = mapped_column(String(200))
    destination: Mapped[Optional[str]] = mapped_column(String(200))
    goods: Mapped[Optional[str]] = mapped_column(Text)
    needs: Mapped[Optional[str]] = mapped_column(Text)
    source_snippet: Mapped[Optional[str]] = mapped_column(Text)
    owner_user: Mapped[Optional[str]] = mapped_column(String(320))
    thread_id: Mapped[Optional[str]] = mapped_column(String(64))


class Followup(Base):
    __tablename__ = "followup"
    id: Mapped[int] = _id()
    opportunity_id: Mapped[int] = mapped_column(ForeignKey("opportunity.id"))
    due_at: Mapped[dt.datetime] = mapped_column(UTCDateTime)
    done_at: Mapped[Optional[dt.datetime]] = mapped_column(UTCDateTime)


class ServiceRequest(Base):
    __tablename__ = "service_request"
    __status_enum__ = ServiceRequestStatus
    id: Mapped[int] = _id()
    category: Mapped[Optional[str]] = mapped_column(String(32))
    status: Mapped[ServiceRequestStatus] = mapped_column(enum_type(ServiceRequestStatus))
    customer_id: Mapped[Optional[int]] = mapped_column(ForeignKey("customer.id"))
    booking_id: Mapped[Optional[int]] = mapped_column(ForeignKey("booking.id"))
    summary: Mapped[Optional[str]] = mapped_column(Text)
    thread_id: Mapped[Optional[str]] = mapped_column(String(64))
    assigned_to: Mapped[Optional[str]] = mapped_column(String(320))


class ResearchNote(Base):
    """A page the agent read on an official website for an answer. Shown only when the sender asks for the sources."""
    __tablename__ = "research_note"
    id: Mapped[int] = _id()
    thread_key: Mapped[str] = mapped_column(String(128), index=True)
    url: Mapped[str] = mapped_column(String(1000))
    title: Mapped[Optional[str]] = mapped_column(String(300))
    quote: Mapped[Optional[str]] = mapped_column(Text)
    statement: Mapped[Optional[str]] = mapped_column(Text)
    retrieved_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utc_now)


class ReminderJob(Base):
    __tablename__ = "reminder_job"
    id: Mapped[int] = _id()
    kind: Mapped[str] = mapped_column(String(32))
    ref_type: Mapped[str] = mapped_column(String(32))
    ref_id: Mapped[int] = mapped_column(Integer)
    due_at: Mapped[dt.datetime] = mapped_column(UTCDateTime)
    sent_at: Mapped[Optional[dt.datetime]] = mapped_column(UTCDateTime)
    to_address: Mapped[Optional[str]] = mapped_column(String(320))
    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utc_now)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    outcome: Mapped[Optional[str]] = mapped_column(String(32))   # SENT | NOT_NEEDED | GAVE_UP
    last_error: Mapped[Optional[str]] = mapped_column(String(500))


class ProcessingLog(Base):
    """Audit rows. Written only by services/audit.py. Holds ids and short reasons, never content."""
    __tablename__ = "processing_log"
    __table_args__ = (Index("ix_log_object", "object_type", "object_id"),)
    id: Mapped[int] = _id()
    ts: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utc_now)
    actor: Mapped[str] = mapped_column(String(320))
    object_type: Mapped[str] = mapped_column(String(64))
    object_id: Mapped[Optional[int]] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(64))
    from_status: Mapped[Optional[str]] = mapped_column(String(40))
    to_status: Mapped[Optional[str]] = mapped_column(String(40))
    detail: Mapped[Optional[str]] = mapped_column(String(500))


class AgentExecution(Base):
    """Every Claude call."""
    __tablename__ = "agent_execution"
    id: Mapped[int] = _id()
    ts: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utc_now)
    purpose: Mapped[str] = mapped_column(String(64))
    model: Mapped[Optional[str]] = mapped_column(String(64))
    prompt_version: Mapped[Optional[str]] = mapped_column(String(32))
    input_tokens: Mapped[Optional[int]] = mapped_column(Integer)
    output_tokens: Mapped[Optional[int]] = mapped_column(Integer)
    cache_read_tokens: Mapped[Optional[int]] = mapped_column(Integer)    # input tokens served from the prompt cache (cheap)
    cache_write_tokens: Mapped[Optional[int]] = mapped_column(Integer)   # input tokens written to the prompt cache
    status: Mapped[Optional[str]] = mapped_column(String(16))
    error: Mapped[Optional[str]] = mapped_column(String(500))
    email_id: Mapped[Optional[int]] = mapped_column(Integer, index=True)    # the email being processed when the call was made (token use per email)


class LlmMemo(Base):
    """An answer Claude already gave for EXACTLY the same input (the same official ICEGATE text and the same description), so the
    same question is never paid for twice. Keyed by a fingerprint of the model, prompt version and the full input."""
    __tablename__ = "llm_memo"
    id: Mapped[int] = _id()
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    purpose: Mapped[str] = mapped_column(String(64))
    payload: Mapped[str] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utc_now)


class AppState(Base):
    __tablename__ = "app_state"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[Optional[str]] = mapped_column(Text)


class OutgoingMessage(Base):
    """Every message the single send function handled. outcome: SENT, DRAFT_PREPARED, BLOCKED, DRY_RUN."""
    __tablename__ = "outgoing_message"
    __table_args__ = (Index("ix_outgoing_thread", "thread_id", "to_address"),)
    id: Mapped[int] = _id()
    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utc_now)
    thread_id: Mapped[Optional[str]] = mapped_column(String(64))
    to_address: Mapped[str] = mapped_column(String(320))
    subject: Mapped[Optional[str]] = mapped_column(String(998))
    kind: Mapped[str] = mapped_column(String(32))
    outcome: Mapped[str] = mapped_column(String(32))
    gmail_message_id: Mapped[Optional[str]] = mapped_column(String(64))
    reason: Mapped[Optional[str]] = mapped_column(String(500))
    email_id: Mapped[Optional[int]] = mapped_column(ForeignKey("email_record.id"))
    approval_id: Mapped[Optional[int]] = mapped_column(ForeignKey("approval.id"))


class ExtractionCache(Base):
    """The guarded extraction of one file, so Claude reads each file only once. Keyed by file hash + prompt version."""
    __tablename__ = "extraction_cache"
    __table_args__ = (UniqueConstraint("sha256", "prompt_version", name="uq_extraction_cache"),)
    id: Mapped[int] = _id()
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    prompt_version: Mapped[str] = mapped_column(String(32))
    payload: Mapped[str] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utc_now)


class ShipmentMemory(Base):
    """What the sender told us (or the documents showed) about ONE shipment, kept against the shipment's own reference
    numbers so a later email about the same shipment does not have to repeat it. Never used for another shipment."""
    __tablename__ = "shipment_memory"
    __table_args__ = (UniqueConstraint("ref_norm", "name", name="uq_memory_ref_name"),)
    id: Mapped[int] = _id()
    ref_norm: Mapped[str] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(32))            # TERMS | TRANSPORT | LOAD_TYPE
    value: Mapped[str] = mapped_column(String(64))
    source: Mapped[Optional[str]] = mapped_column(String(300))
    thread_id: Mapped[Optional[str]] = mapped_column(String(64))
    updated_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utc_now)


class AskedQuestion(Base):
    """A question the agent already put to the sender in a thread, so it is asked once and not in every reply."""
    __tablename__ = "asked_question"
    __table_args__ = (UniqueConstraint("thread_id", "key", name="uq_asked_thread_key"),)
    id: Mapped[int] = _id()
    thread_id: Mapped[str] = mapped_column(String(64), index=True)
    key: Mapped[str] = mapped_column(String(32))
    asked_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utc_now)
