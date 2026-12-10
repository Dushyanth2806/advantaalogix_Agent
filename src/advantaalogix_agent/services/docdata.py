"""The guarded, checked content of one document. Built from Claude's extraction AFTER the hallucination guard;
this is what every check works on. JSON-serialisable so a document is read by Claude only once."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Optional


@dataclass
class DocField:
    name: str
    value: str
    page: int
    snippet: str                 # a line copied from the document itself (never written by Claude)
    confidence: float = 0.0
    uncertain: bool = False      # the value was read by OCR and the two readings disagreed
    from_image: bool = False     # read from the page IMAGE by Claude (vision) and not also seen by the scan reader: needs confirming


@dataclass
class DocData:
    filename: str
    doc_type: str
    doc_key: Optional[str] = None
    version_no: int = 1
    sha256: str = ""
    page_count: int = 0
    fields: list[DocField] = field(default_factory=list)
    line_items: list[dict] = field(default_factory=list)       # each: values + "page" + "snippet" + "_unverified"
    dimensions: list[dict] = field(default_factory=list)
    charges: list[dict] = field(default_factory=list)          # {label, amount, page, snippet}: freight, services, tax, discount lines
    containers: list[dict] = field(default_factory=list)
    spelling: list[dict] = field(default_factory=list)         # {written, suggested, page, snippet}
    includes: list[str] = field(default_factory=list)          # other document types inside the same file
    dropped: list[str] = field(default_factory=list)           # "Unable to verify" notes
    unreadable: list[str] = field(default_factory=list)        # pages that could not be read
    notes: list[str] = field(default_factory=list)
    vision_pages: list[int] = field(default_factory=list)      # pages that Claude read from their image
    scan_confidence: Optional[float] = None                    # set when the text came from OCR (a scan or photo): 0-100

    def all(self, name: str) -> list[DocField]:
        return [f for f in self.fields if f.name == name and f.value.strip()]

    def first(self, name: str) -> Optional[DocField]:
        found = self.all(name)
        return found[0] if found else None

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    @staticmethod
    def from_json(text: str) -> "DocData":
        import dataclasses
        raw = json.loads(text)
        field_names = {f.name for f in dataclasses.fields(DocField)}
        data_names = {f.name for f in dataclasses.fields(DocData)}
        raw["fields"] = [DocField(**{k: v for k, v in f.items() if k in field_names}) for f in raw.get("fields", [])]
        return DocData(**{k: v for k, v in raw.items() if k in data_names})        # a stored reading from an older version may carry a removed key
