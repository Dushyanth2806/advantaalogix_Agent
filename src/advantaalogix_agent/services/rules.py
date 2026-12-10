"""Load and validate config/verification_rules.json. Rules live in config, never in code."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Optional

from pydantic import BaseModel

from ..models.enums import Rating, Severity

DEFAULT_PATH = Path(__file__).resolve().parents[3] / "config" / "verification_rules.json"


class Concept(BaseModel):
    kind: str
    group: str
    label: str
    fields: list[str]
    priority: list[str]
    why: str


class NormalPattern(BaseModel):
    concept: str
    doc_types: list[str]
    reason: str


class RatingOverride(BaseModel):
    concept: str
    doc_types: list[str]
    rating: Rating
    reason: str
    only_relations: list[str] = []      # apply only when the two values differ in one of these ways


class NeverCompare(BaseModel):
    concept: str
    doc_types: list[str]


class PresencePair(BaseModel):
    concept: str
    field: str
    label: str
    doc_types: list[str]
    why: str


class SequenceRule(BaseModel):
    id: str
    first: list[str]
    then: list[str]
    severity: Severity
    title: str
    why: str
    max_gap_days: Optional[int] = None


class RefersTo(BaseModel):
    doc_types: list[str]
    field: str
    needs: str
    label: str


class FobExpectation(BaseModel):
    doc_type: str
    field: str
    value: str
    why: str


class Rules(BaseModel):
    version: str
    concepts: dict[str, Concept]
    severity: dict
    usually_normal: list[NormalPattern]
    rating_overrides: list[RatingOverride]
    presence_pairs: list[PresencePair]
    never_compare: list[NeverCompare] = []
    doc_order: list[str] = []
    not_verified_types: list[str] = []      # kinds of document that belong to other use cases: set aside, not compared
    expected_fields: dict[str, list[list[str]]]
    sequence_rules: list[SequenceRule]
    required_documents: dict[str, list[str]]
    mode_signals: dict[str, list[str]]
    references_other_documents: list[RefersTo]
    fob_checklist: dict
    draft_words: list[str] = []
    draft_checkpoint: list[dict] = []
    freight_by_document: dict = {}
    doc_labels: dict[str, str]
    issuers: dict[str, str]

    def label(self, doc_type: str) -> str:
        return self.doc_labels.get(doc_type, "document")

    def issuer(self, doc_type: str) -> str:
        return self.issuers.get(doc_type, "the issuer")

    def severity_for(self, concept: str, kind: str, relation: str) -> Severity:
        overrides = self.severity.get("overrides", {})
        if concept in overrides:
            return Severity(overrides[concept])
        by_kind = self.severity.get(kind, {})
        name = by_kind.get(relation) or self.severity.get("default", "IMPORTANT")
        return Severity(name)


@lru_cache(maxsize=4)
def load_rules(path: Optional[str] = None) -> Rules:
    return Rules(**json.loads(Path(path or DEFAULT_PATH).read_text(encoding="utf-8")))
