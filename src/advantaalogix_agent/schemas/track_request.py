from pydantic import BaseModel


class TrackRequestExtraction(BaseModel):
    """Numbers and the carrier written in an email that asks where a shipment is. Copied exactly; "" or [] if absent."""
    carrier: str                    # the shipping line or airline named, as written, or ""
    bl_numbers: list[str]           # bill of lading numbers exactly as written
    booking_numbers: list[str]
    container_numbers: list[str]
    air_waybills: list[str]         # air waybill numbers exactly as written
