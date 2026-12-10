"""A scripted stand-in for Claude: answers classification and extraction requests from a script, counts calls."""
from __future__ import annotations

import re
from typing import Optional

from advantaalogix_agent.schemas.cost import CostExtraction
from advantaalogix_agent.schemas.hsn import LineJudgement, OfficialItem
from advantaalogix_agent.schemas.track_request import TrackRequestExtraction
from advantaalogix_agent.schemas.tracking import TrackingRead
from advantaalogix_agent.schemas.sales import SalesExtraction
from advantaalogix_agent.schemas.short_summary import ShortSummary
from advantaalogix_agent.schemas.doc_summary import DocSummary
from advantaalogix_agent.core.exceptions import ClaudeOutputInvalid
from advantaalogix_agent.schemas.service import ServiceExtraction
from advantaalogix_agent.schemas.info_answer import InfoAnswer
from advantaalogix_agent.schemas.classification import (DocType, EmailClassification, Intent, IntentScore)
from advantaalogix_agent.schemas.extraction import ExtractedDocument, FieldName, FieldValue, LineItem


def classification(intent=Intent.DOCUMENTS, conf=0.95, refs=()):
    return EmailClassification(intents=[IntentScore(intent=intent, confidence=conf)], shipment_references=list(refs),
                               customer_name=None, documents=[], summary="s", needs_human=False, human_reason="")


def extraction(doc_type: DocType, number: Optional[str], fields: list[tuple[str, str]], page: int = 1, **kw):
    return ExtractedDocument(
        doc_type=doc_type, document_number=number,
        fields=[FieldValue(name=FieldName(n), value=v, page=page, confidence=0.9) for n, v in fields],
        line_items=kw.get("line_items", []), dimensions=kw.get("dimensions", []), containers=kw.get("containers", []),
        spelling=kw.get("spelling", []), includes=kw.get("includes", []), notes=kw.get("notes", []))


def empty_cost() -> CostExtraction:
    return CostExtraction(facts=[], rates=[], dimensions=[], containers=[], exchange_rates=[], notes=[])


class ScriptedLLM:
    def __init__(self, classify=None, extractions: Optional[dict[str, ExtractedDocument]] = None, cost=None, service=None, sales=None, web=None, track_request=None, summary=None, info=None):
        self.classify = classify or classification()
        self.info = info
        self.extractions = extractions or {}
        self.cost = cost if cost is not None else empty_cost()
        self.service = service
        self.track_request = track_request
        self.summary = summary                     # ShortSummary or callable(user); None = Claude fails, fixed wording is used
        self.summary_calls: list[str] = []
        self.docsum = None                         # DocSummary or callable(user); None = Claude fails, plain lines are used
        self.docsum_calls: list[str] = []
        self.web = web or {}                       # schema class -> value or callable(user)
        self.web_calls: list[str] = []
        self.sales = sales
        self.classify_calls = 0
        self.extract_calls: list[str] = []
        self.cost_calls: list[str] = []          # the text Claude was given, for tests

    def search(self, **kw):
        self.search_calls = getattr(self, 'search_calls', []) + [kw['user']]
        if getattr(self, 'web_search', None) is None:
            from advantaalogix_agent.core.exceptions import LLMError
            raise LLMError('scripted failure')
        return self.web_search

    def parse(self, **kw):
        schema = kw["schema"]
        if schema in (TrackingRead, OfficialItem, LineJudgement):
            self.web_calls.append(schema.__name__)
            v = self.web[schema]
            return v(kw["user"]) if callable(v) else v
        if schema is ShortSummary:
            self.summary_calls.append(kw["user"])
            if self.summary is None:
                raise ClaudeOutputInvalid("scripted failure")
            return self.summary(kw["user"]) if callable(self.summary) else self.summary
        if schema is DocSummary:
            self.docsum_calls.append(kw["user"])
            if self.docsum is None:
                raise ClaudeOutputInvalid("scripted failure")
            return self.docsum(kw["user"]) if callable(self.docsum) else self.docsum
        if schema is TrackRequestExtraction:
            return self.track_request(kw["user"]) if callable(self.track_request) else self.track_request
        if schema is SalesExtraction:
            return self.sales(kw["user"]) if callable(self.sales) else self.sales
        if schema is InfoAnswer:
            if self.info is None:
                raise ClaudeOutputInvalid("scripted failure")
            return self.info(kw["user"]) if callable(self.info) else self.info
        if schema is ServiceExtraction:
            return self.service(kw["user"]) if callable(self.service) else self.service
        if schema is CostExtraction:
            self.cost_calls.append(kw["user"])
            return self.cost(kw["user"]) if callable(self.cost) else self.cost
        if schema is EmailClassification:
            self.classify_calls += 1
            return self.classify(kw["user"]) if callable(self.classify) else self.classify
        if schema is ExtractedDocument:
            name = re.search(r"File name: '([^']*)'", kw["user"]).group(1)
            self.extract_calls.append(name)
            return self.extractions[name]
        raise AssertionError(f"unexpected schema {schema}")
