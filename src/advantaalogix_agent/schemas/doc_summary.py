"""What Claude may return when it words the important points of a document for the reply. Python checks every line."""
from __future__ import annotations

from pydantic import BaseModel


class DocBullets(BaseModel):
    doc_id: int            # the number shown in the prompt
    lines: list[str]       # short lines like "Route: A to B via C", using only the values given for that document


class DocSummary(BaseModel):
    documents: list[DocBullets]
