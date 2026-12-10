"""A written answer to a question asking us for information (for example: which documents are required for import
clearance). Claude writes names, statuses and short points only. It gives no rate, fee, duty or date of its own: any
number it uses must come from the official-site extracts it was given (Python checks this)."""
from __future__ import annotations

from pydantic import BaseModel


class ChecklistItem(BaseModel):
    name: str          # a document, licence, registration or certificate
    status: str        # a short status such as Mandatory, If applicable, Recommended, Depends on the product


class Section(BaseModel):
    heading: str       # for example "BIS certification"
    points: list[str]  # short plain points


class InfoAnswer(BaseModel):
    topic: str                       # what the question is about, in a few words
    checklist: list[ChecklistItem]   # the document checklist, most important first
    sections: list[Section]          # important regulatory requirements for these goods
    details_needed: list[str]        # product details needed to confirm the exact requirements
    from_supplier: list[str]         # documents to ask the overseas supplier for
    recommendation: str              # one or two plain sentences on what to do before shipping
    unclear_terms: list[str]         # words or abbreviations in the question that are not understood (never guessed)
