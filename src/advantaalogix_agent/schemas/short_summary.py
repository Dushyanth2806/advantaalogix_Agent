"""What Claude may return when it words a verified finding for the short reply. Python checks every sentence."""
from __future__ import annotations

from pydantic import BaseModel


class IssueSentence(BaseModel):
    finding_id: int       # the number shown in the prompt
    sentence: str         # one plain sentence about that finding only


class ShortSummary(BaseModel):
    issues: list[IssueSentence]
