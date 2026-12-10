"""What Claude may return when it reads the messages of ONE email thread for a shipment cost request.

Claude only COPIES what is written (plain strings, "" when absent). Python checks every rate against the source
text and does every calculation. Kept small and plain on purpose (large enums made the structured-output
grammar too large in Phase 5).
"""
from __future__ import annotations

from pydantic import BaseModel

FACT_NAMES = (
    "CUSTOMER", "COMMODITY", "ORIGIN", "LOADING_PORT", "DESTINATION", "DELIVERY_ADDRESS", "GROSS_WEIGHT",
    "CHARGEABLE_WEIGHT", "PACKAGES", "VOLUME", "READY_DATE", "INCOTERM", "TRANSPORT", "LOAD_TYPE",
    "VOLUMETRIC_DIVISOR", "LCL_MINIMUM", "GST_RATE", "VALIDITY", "QUOTE_DATE", "ASSESSABLE_VALUE",
    "INSURED_VALUE",
)
SECTIONS = ("Origin", "Freight", "Destination", "Other")
ROLES = ("ORIGIN_TRANSPORT", "ORIGIN_CLEARANCE", "")


class CostFact(BaseModel):
    name: str              # one of FACT_NAMES (checked in Python)
    value: str             # exactly as written
    message: int           # the message number it was written in (1 = oldest)
    page: int              # page or sheet number of an attachment, or 1 for the email text


class CostRate(BaseModel):
    description: str       # the charge name as written (Ocean Freight, THC, Pickup ...)
    section: str           # Origin, Freight, Destination or Other (where the charge belongs)
    role: str              # ORIGIN_TRANSPORT or ORIGIN_CLEARANCE for those two charges, else ""
    rate: str              # the number exactly as written, or "" when the email gives no rate
    currency: str          # exactly as written (USD, INR, Rs, $ ...), or ""
    basis: str             # exactly as written (per kg, per container, per CBM, per shipment, per AWB ...), or ""
    minimum: str           # the minimum charge as written, or ""
    slab: str              # the weight slab as written (-45, +45, +100, Min ...), or ""
    validity: str          # validity as written for this charge, or ""
    taxable: str           # "yes" only if the email says GST applies to this charge, "no" if it says it does not, else ""
    option: str            # a label such as "Air" or "Option B" when the email offers alternatives, else ""
    at_actuals: str        # "yes" if the email says the charge is at actuals / as applicable, else ""
    message: int
    page: int


class CostDimension(BaseModel):
    length: str
    width: str
    height: str
    unit: str              # cm, mm, m as written, or "" if not written
    pieces: str            # number of pieces of this size, as written, or ""
    message: int
    page: int


class CostContainer(BaseModel):
    count: str             # number of containers of this type as written
    container_type: str    # 20GP, 40HC, 40' ... exactly as written
    message: int
    page: int


class CostExchange(BaseModel):
    from_currency: str
    to_currency: str
    rate: str              # as written
    message: int
    page: int


class CostExtraction(BaseModel):
    facts: list[CostFact]
    rates: list[CostRate]
    dimensions: list[CostDimension]
    containers: list[CostContainer]
    exchange_rates: list[CostExchange]
    notes: list[str]       # anything unclear or unreadable, in plain words
