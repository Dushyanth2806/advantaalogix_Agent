from pydantic import BaseModel


class TrackingRead(BaseModel):
    """What a carrier tracking page says. Every value is copied exactly as written on the page; "" if not there."""
    found: bool                      # the page shows a result for the reference that was searched
    reference_shown: str             # the BL, booking or container number the page shows
    status: str                      # the current status or latest event, as written
    last_event: str                  # the latest event line with its date, as written
    vessel: str
    voyage: str
    origin_port: str
    destination_port: str
    eta: str                         # estimated or actual arrival date, as written
    container_numbers: list[str]     # container numbers the page shows, as written
