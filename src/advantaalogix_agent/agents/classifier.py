"""Classify an email (and its attachments) with Claude. Claude only suggests; services/routing.py decides."""
from __future__ import annotations

from typing import Optional

from sqlalchemy.orm import Session

from ..core.exceptions import ClaudeOutputInvalid, ClaudeRefused
from ..core.llm import LLMClient
from ..core.prompts import CLASSIFY_PROMPT_VERSION, CLASSIFY_SYSTEM, build_classify_user
from ..core.settings import Settings
from ..documents.types import DocumentText, Page
from ..gmail.types import ParsedEmail
from ..schemas.classification import EmailClassification
from ..services.routing import Decision, decide, human_decision


def _source_pages(parsed: ParsedEmail, docs: list[DocumentText]) -> list[Page]:
    email_page = Page("email", 1, f"{parsed.subject}\n{parsed.body_text}", "text_layer")
    return [email_page] + [p for d in docs for p in d.pages]


def classify_email(llm: LLMClient, session: Optional[Session], settings: Settings, parsed: ParsedEmail,
                   docs: list[DocumentText], thread_hint: str = "") -> Decision:
    attachments = [(i, d.filename, len(d.pages), d.excerpt(settings.classification_excerpt_chars))
                   for i, d in enumerate(docs, start=1)]
    user = build_classify_user(parsed.subject, parsed.body_text, attachments, body_chars=settings.classification_body_chars, thread_hint=thread_hint)
    try:
        result = llm.parse(purpose="classify_email", system=CLASSIFY_SYSTEM, user=user,
                           schema=EmailClassification, session=session, prompt_version=CLASSIFY_PROMPT_VERSION)
    except (ClaudeRefused, ClaudeOutputInvalid):
        return human_decision("I could not read the email reliably enough to decide what it asks for")
    return decide(result, settings, _source_pages(parsed, docs), len(docs))
