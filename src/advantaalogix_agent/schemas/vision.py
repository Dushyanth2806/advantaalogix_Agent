"""What Claude may return when it LOOKS at one page image. Only a copy of the printed words, nothing else."""
from __future__ import annotations

from pydantic import BaseModel


class PageTranscript(BaseModel):
    text: str                        # every word and number on the page, copied exactly, in reading order, one box at a time
    unreadable: list[str]            # places that could not be read, each described in a few words (for example "consignee box")
