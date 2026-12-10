"""What Claude may return when classifying an email. Validated by pydantic; never trusted blindly.

No numeric constraints here on purpose (structured-output schemas do not support them); Python clamps and
checks every value afterwards (services/routing.py).
"""
from __future__ import annotations

from enum import Enum
from typing import Optional

from pydantic import BaseModel


class Intent(str, Enum):
    COST = "COST"            # shipment cost calculation / quotation
    DOCUMENTS = "DOCUMENTS"  # verify shipping, import or export documents
    SALES = "SALES"          # customer or prospect enquiry
    SERVICE = "SERVICE"      # customer support email
    TRACKING = "TRACKING"    # where is my shipment (BL, container, air waybill)
    CLEARANCE = "CLEARANCE"  # import clearance: invoice + technical write-up / catalogue sent to get the clearance documents
    FUNDS = "FUNDS"          # bank statements, payments (on hold)
    UNCLEAR = "UNCLEAR"


class DocType(str, Enum):
    COMMERCIAL_INVOICE = "COMMERCIAL_INVOICE"
    PACKING_LIST = "PACKING_LIST"
    PURCHASE_ORDER = "PURCHASE_ORDER"
    HAWB = "HAWB"
    MAWB = "MAWB"
    BILL_OF_LADING_HOUSE = "BILL_OF_LADING_HOUSE"
    BILL_OF_LADING_MASTER = "BILL_OF_LADING_MASTER"
    DELIVERY_NOTE = "DELIVERY_NOTE"
    CERTIFICATE_OF_CONFORMITY = "CERTIFICATE_OF_CONFORMITY"
    FREIGHT_CERTIFICATE = "FREIGHT_CERTIFICATE"
    INSURANCE_POLICY = "INSURANCE_POLICY"
    PAYMENT_ADVICE = "PAYMENT_ADVICE"        # SWIFT / bank payment advice
    TECHNICAL_WRITEUP = "TECHNICAL_WRITEUP"
    CATALOGUE = "CATALOGUE"                  # product catalogue: a detailed description of the product
    PRICE_LIST = "PRICE_LIST"                # a supplier's list of products with prices (not shipping rates)
    BANK_STATEMENT = "BANK_STATEMENT"
    RATE_QUOTATION = "RATE_QUOTATION"        # shipping line or agent rates (use case 1)
    BOOKING_DETAILS = "BOOKING_DETAILS"      # booking record (use case 1)
    OTHER = "OTHER"


class IntentScore(BaseModel):
    intent: Intent
    confidence: float          # 0 to 1


class DocumentGuess(BaseModel):
    attachment_index: int      # the number shown in the prompt, starting at 1
    doc_type: DocType
    confidence: float
    references: list[str]      # identifiers exactly as written (invoice, PO, AWB, BL, booking, container numbers)


class EmailClassification(BaseModel):
    intents: list[IntentScore]
    shipment_references: list[str]   # identifiers exactly as written in the email or attachments
    customer_name: Optional[str]
    documents: list[DocumentGuess]
    summary: str                     # one plain sentence on what the sender wants
    needs_human: bool
    human_reason: str
