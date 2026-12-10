"""What Claude may return when it reads a forwarded sales enquiry. Copy only; "" when not written."""
from __future__ import annotations

from pydantic import BaseModel


class SalesExtraction(BaseModel):
    customer_name: str       # the prospect's company or person, exactly as written
    contact_name: str
    contact_email: str       # as written in the forwarded text
    origin: str
    destination: str
    goods: str
    transport_mode: str      # the words showing air or sea, as written
    quantity: str            # weight, volume, packages or containers, as written
    ready_date: str          # as written
    incoterm: str            # as written
    needs: list[str]         # other things the prospect asks for (insurance, door delivery, customs clearance ...)
    source_snippet: str      # the sentence(s) in which the prospect states the enquiry, copied exactly
    is_enquiry: bool         # true if a prospect or customer is asking about shipping something
