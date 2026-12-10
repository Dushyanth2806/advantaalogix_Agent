from pydantic import BaseModel


class OfficialItem(BaseModel):
    """The tariff text ICEGATE returned for one declared code. Copied exactly; "" if the page does not show it."""
    found: bool
    heading_text: str        # 4-digit heading text
    subheading_text: str     # 6-digit subheading text
    item_text: str           # 8-digit tariff item text
    duty_lines: list[str]    # each duty figure line exactly as shown (for example "Basic Customs Duty 10%")


class AltCode(BaseModel):
    code: str
    reason: str


class LineJudgement(BaseModel):
    """Claude's reading of whether a goods description fits the official tariff text. Python decides what to show."""
    result: str              # MATCH, PARTIAL or MISMATCH
    reason: str              # two or three plain sentences using only the official text and the description
    alternatives: list[AltCode]   # up to two other codes worth checking, each with a reason
