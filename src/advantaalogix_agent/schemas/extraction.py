"""What Claude may return when it reads ONE document. Claude only copies what is written; Python checks every
value against the source text (services/extraction_guard.py) and does every calculation.

No numeric constraints here on purpose (structured-output schemas do not support them).
"""
from __future__ import annotations

from enum import Enum
from pydantic import BaseModel

from .classification import DocType


class FieldName(str, Enum):
    # identifiers
    HAWB_NO = "HAWB_NO"; MAWB_NO = "MAWB_NO"; BL_NO = "BL_NO"; BOOKING_NO = "BOOKING_NO"
    INVOICE_NO = "INVOICE_NO"; PO_NO = "PO_NO"; DELIVERY_NOTE_NO = "DELIVERY_NOTE_NO"
    CERTIFICATE_NO = "CERTIFICATE_NO"; POLICY_NO = "POLICY_NO"; SEAL_NO = "SEAL_NO"
    GSTIN = "GSTIN"; IEC = "IEC"; PAN = "PAN"; FLIGHT_NO = "FLIGHT_NO"; VESSEL = "VESSEL"
    VOYAGE_NO = "VOYAGE_NO"; CAR_NO = "CAR_NO"; SWIFT_REFERENCE = "SWIFT_REFERENCE"; BANK_ACCOUNT = "BANK_ACCOUNT"
    BANK_CODE = "BANK_CODE"; TRANSPORT_DOC_NO = "TRANSPORT_DOC_NO"; VESSEL_OR_FLIGHT = "VESSEL_OR_FLIGHT"
    # parties and addresses
    SHIPPER = "SHIPPER"; CONSIGNEE = "CONSIGNEE"; NOTIFY_PARTY = "NOTIFY_PARTY"; SELLER = "SELLER"
    BUYER = "BUYER"; INSURED = "INSURED"; ISSUER = "ISSUER"; CARRIER = "CARRIER"
    BENEFICIARY = "BENEFICIARY"; ORDERING_CUSTOMER = "ORDERING_CUSTOMER"
    SHIPPER_ADDRESS = "SHIPPER_ADDRESS"; CONSIGNEE_ADDRESS = "CONSIGNEE_ADDRESS"
    SELLER_ADDRESS = "SELLER_ADDRESS"; BUYER_ADDRESS = "BUYER_ADDRESS"; INSURED_ADDRESS = "INSURED_ADDRESS"
    BENEFICIARY_ADDRESS = "BENEFICIARY_ADDRESS"
    # goods
    GOODS_DESCRIPTION = "GOODS_DESCRIPTION"; PACKAGES = "PACKAGES"; GROSS_WEIGHT = "GROSS_WEIGHT"
    NET_WEIGHT = "NET_WEIGHT"; VOLUME = "VOLUME"; CHARGEABLE_WEIGHT = "CHARGEABLE_WEIGHT"
    QUANTITY_TOTAL = "QUANTITY_TOTAL"; HSN_CODE = "HSN_CODE"
    # money
    CURRENCY = "CURRENCY"; INVOICE_TOTAL = "INVOICE_TOTAL"; PO_TOTAL = "PO_TOTAL"
    PAYMENT_AMOUNT = "PAYMENT_AMOUNT"; AMOUNT_IN_WORDS = "AMOUNT_IN_WORDS"; SUM_INSURED = "SUM_INSURED"
    PREMIUM_TOTAL = "PREMIUM_TOTAL"; PREMIUM_MARINE = "PREMIUM_MARINE"; PREMIUM_WAR = "PREMIUM_WAR"
    GST_AMOUNT = "GST_AMOUNT"; GST_RATE = "GST_RATE"; STAMP_DUTY = "STAMP_DUTY"
    FREIGHT_AMOUNT = "FREIGHT_AMOUNT"; FREIGHT_TERMS = "FREIGHT_TERMS"; FREIGHT_CURRENCY = "FREIGHT_CURRENCY"
    RATE_PER_KG = "RATE_PER_KG"; OTHER_CHARGES_TOTAL = "OTHER_CHARGES_TOTAL"; TOTAL_PREPAID = "TOTAL_PREPAID"
    TOTAL_COLLECT = "TOTAL_COLLECT"; INCOTERMS = "INCOTERMS"; PAYMENT_TERMS = "PAYMENT_TERMS"
    REMITTANCE_INFO = "REMITTANCE_INFO"; INSURANCE_BASIS = "INSURANCE_BASIS"
    # dates
    INVOICE_DATE = "INVOICE_DATE"; PO_DATE = "PO_DATE"; ORDER_DATE = "ORDER_DATE"
    QUOTATION_DATE = "QUOTATION_DATE"; SHIPMENT_DATE = "SHIPMENT_DATE"; FLIGHT_DATE = "FLIGHT_DATE"
    ON_BOARD_DATE = "ON_BOARD_DATE"; AWB_DATE = "AWB_DATE"; EXECUTED_DATE = "EXECUTED_DATE"
    ISSUE_DATE = "ISSUE_DATE"; POLICY_DATE = "POLICY_DATE"; POLICY_START_DATE = "POLICY_START_DATE"
    VALUE_DATE = "VALUE_DATE"; ETA = "ETA"; VALIDITY_DATE = "VALIDITY_DATE"
    # routing
    PORT_OF_LOADING = "PORT_OF_LOADING"; PORT_OF_DISCHARGE = "PORT_OF_DISCHARGE"
    AIRPORT_DEPARTURE = "AIRPORT_DEPARTURE"; AIRPORT_DESTINATION = "AIRPORT_DESTINATION"
    ORIGIN_COUNTRY = "ORIGIN_COUNTRY"; ORIGINALS_COUNT = "ORIGINALS_COUNT"
    CONTAINER_TYPE = "CONTAINER_TYPE"; PARTIAL_SHIPMENT = "PARTIAL_SHIPMENT"
    PLACE_OF_DELIVERY = "PLACE_OF_DELIVERY"; SUBTOTAL = "SUBTOTAL"; RELEASE_TYPE = "RELEASE_TYPE"


class FieldValue(BaseModel):
    name: str                # one of the allowed field names (checked in Python against FieldName)
    value: str               # exactly as written in the document
    page: int                # page (or sheet) number where it is written
    confidence: float        # 0 to 1


class LineItem(BaseModel):
    """Every cell is text exactly as written; an empty string means the cell is empty or not on this row."""
    line_no: str
    part_number: str
    description: str
    hsn: str
    quantity: str
    unit: str
    unit_price: str
    amount: str
    count: str               # cartons or packages on the line
    unit_weight: str         # weight per carton or per unit
    line_weight: str         # total weight of the line
    net_weight: str = ""     # the row's own net weight cell (column N.W / Net weight), if the table has one
    gross_weight: str = ""   # the row's own gross weight cell (column G.W / Gross weight), if the table has one
    page: int


class DimensionGroup(BaseModel):
    length: str
    width: str
    height: str
    unit: str                # cm, mm, m ... as written, or "" if not written
    pieces: str              # number of pieces of this size, as written, or ""
    page: int


class ContainerLine(BaseModel):
    number: str
    container_type: str
    seal: str
    packages: str
    gross_weight: str
    volume: str
    page: int


class SpellingIssue(BaseModel):
    written: str             # the misspelt word or short phrase, exactly as written
    suggested: str           # the correct spelling
    page: int


class Charge(BaseModel):
    """A line between the goods table and the grand total that changes the total: freight, services, tax, discount."""
    label: str               # exactly as written
    amount: str              # exactly as written; a deduction keeps its minus sign or brackets
    page: int


class ExtractedDocument(BaseModel):
    doc_type: DocType
    document_number: str     # the document's own number (invoice no., HAWB no., BL no., PO no., policy no.), or ""
    fields: list[FieldValue]
    line_items: list[LineItem]
    dimensions: list[DimensionGroup]
    containers: list[ContainerLine]
    charges: list[Charge] = []          # freight, services, taxes, discounts printed between the goods table and the total
    includes: list[str]                 # other document types also inside this file (e.g. a packing list sheet)
    spelling: list[SpellingIssue]       # clear misspellings of ordinary words or place names only
    notes: list[str]                    # anything unreadable or unclear, in plain words
