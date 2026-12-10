"""One enum per object type, plus rating/severity enums."""
from enum import Enum


class EmailStatus(str, Enum):
    RECEIVED = "RECEIVED"
    PARSED = "PARSED"
    CLASSIFIED = "CLASSIFIED"
    PROCESSED = "PROCESSED"
    FAILED = "FAILED"
    IGNORED = "IGNORED"
    DUPLICATE = "DUPLICATE"


class CaseStatus(str, Enum):
    """Shipment / document case."""
    OPEN = "OPEN"
    VERIFICATION_RUNNING = "VERIFICATION_RUNNING"
    DISCREPANCIES_FOUND = "DISCREPANCIES_FOUND"
    CORRECTION_REQUESTED = "CORRECTION_REQUESTED"
    RESUBMITTED = "RESUBMITTED"
    VERIFIED = "VERIFIED"
    CLEARED = "CLEARED"
    REJECTED = "REJECTED"


class QuotationStatus(str, Enum):
    DRAFT = "DRAFT"
    AWAITING_MISSING_INFO = "AWAITING_MISSING_INFO"
    AWAITING_UPDATED_RATES = "AWAITING_UPDATED_RATES"
    AWAITING_INTERNAL_APPROVAL = "AWAITING_INTERNAL_APPROVAL"
    APPROVED = "APPROVED"
    SENT_TO_CUSTOMER = "SENT_TO_CUSTOMER"
    REJECTED = "REJECTED"
    # Owner decision 2026-12-05: no approval step. CALCULATED = a full calculation was sent to the sender.
    CALCULATED = "CALCULATED"
    SUPERSEDED = "SUPERSEDED"      # a later message in the same thread produced a newer calculation


class OpportunityStatus(str, Enum):
    NEW = "NEW"
    FOLLOW_UP = "FOLLOW_UP"
    WON = "WON"
    LOST = "LOST"
    CONVERTED_TO_BOOKING = "CONVERTED_TO_BOOKING"


class ServiceRequestStatus(str, Enum):
    OPEN = "OPEN"
    IN_PROGRESS = "IN_PROGRESS"
    WAITING_FOR_CUSTOMER = "WAITING_FOR_CUSTOMER"
    RESOLVED = "RESOLVED"


class ApprovalStatus(str, Enum):
    OPEN = "OPEN"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"


class CorrectionStatus(str, Enum):
    OPEN = "OPEN"
    SENT = "SENT"
    FIXED = "FIXED"
    STILL_OPEN = "STILL_OPEN"
    CLOSED = "CLOSED"


class Rating(str, Enum):
    MATCH = "MATCH"
    MISMATCH = "MISMATCH"
    UNABLE_TO_DETERMINE = "UNABLE_TO_DETERMINE"
    USUALLY_NORMAL_PLEASE_CONFIRM = "USUALLY_NORMAL_PLEASE_CONFIRM"
    MISSING = "MISSING"
    DUPLICATE_SUSPECTED = "DUPLICATE_SUSPECTED"


class Severity(str, Enum):
    BLOCKING = "BLOCKING"
    IMPORTANT = "IMPORTANT"
    MINOR = "MINOR"


class UseCase(str, Enum):
    COST = "COST"
    DOCUMENTS = "DOCUMENTS"
    SALES = "SALES"
    SERVICE = "SERVICE"
    TRACKING = "TRACKING"
    CLEARANCE = "CLEARANCE"
    FUNDS = "FUNDS"          # on hold
    APPROVAL_REPLY = "APPROVAL_REPLY"
    UNKNOWN = "UNKNOWN"
