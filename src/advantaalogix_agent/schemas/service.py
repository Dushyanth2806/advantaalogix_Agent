"""What Claude may return when it reads ONE forwarded customer email. Plain strings, "" when absent.
Claude summarises and drafts text only. It never states a shipment status, tracking result, payment or rate."""
from __future__ import annotations

from pydantic import BaseModel

CATEGORIES = ("Import", "Export", "Booking", "Documentation", "Billing", "General Enquiry")


class CustomerAsk(BaseModel):
    text: str        # one thing the customer asks or needs, in plain words
    quote: str       # the words in the email that show it, copied exactly


class ServiceExtraction(BaseModel):
    category: str                # one of CATEGORIES (checked in Python)
    summary: str                 # two or three plain sentences on what the customer wants
    customer_name: str           # the customer's company or person, exactly as written, or ""
    customer_email: str          # the customer's email address as written in the forwarded text, or ""
    references: list[str]        # booking, BL, AWB, invoice, container numbers exactly as written
    asks: list[CustomerAsk]
    deadlines: list[str]         # dates or deadlines the customer mentions, exactly as written
    suggested_reply: str         # a polite reply the employee can send, or "" (see rules)
    information_request: str = ""   # the question asking us for information (e.g. required documents), copied exactly, or ""
    asks_about_hsn: bool = False     # the sender asks about the HSN codes (descriptions, meaning) in their own document or text
    asks_for_sources: bool = False   # the sender asks where the information came from / for the websites, links or sources
    needs_person_reason: str     # "" or the plain reason a person must handle it (payment, bank details, legal, passwords)
