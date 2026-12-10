"""The Claude client wrapper. Structured output only, validated by pydantic, retries only transient errors,
every call recorded in agent_execution (model, prompt version, tokens). No instructions, no content in logs.

Model: claude-sonnet-5-5 at the effort set in config. Thinking is left at the model default; sampling
parameters and forced tool_choice are not used (this model rejects them).
"""
from __future__ import annotations

import contextvars
from contextlib import contextmanager
from typing import Iterator, Optional, Protocol, TypeVar

from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

from ..models.tables import AgentExecution
from .exceptions import ClaudeAuthError, ClaudeOutputInvalid, ClaudeRefused, ConfigError, LLMError, TransientError
from .logger import get_logger
from .settings import Settings

log = get_logger("advantaalogix.llm")
T = TypeVar("T", bound=BaseModel)

_EMAIL: contextvars.ContextVar = contextvars.ContextVar("current_email", default=None)


@contextmanager
def email_scope(email_id: Optional[int]) -> Iterator[dict]:
    """Everything done while this is open belongs to one email: its Claude calls are recorded with the email id, and the number
    of documents read by Claude is counted against the per-email limit."""
    state = {"email_id": email_id, "document_reads": 0}
    token = _EMAIL.set(state)
    try:
        yield state
    finally:
        _EMAIL.reset(token)


def current_email_id() -> Optional[int]:
    state = _EMAIL.get()
    return state["email_id"] if state else None


def document_read_allowed(limit: int) -> bool:
    """False once Claude has already read `limit` documents for the email being processed (0 = no limit)."""
    state = _EMAIL.get()
    return not (limit and state and state["document_reads"] >= limit)


def count_document_read() -> None:
    state = _EMAIL.get()
    if state:
        state["document_reads"] += 1


class LLMClient(Protocol):
    def parse(self, *, purpose: str, system: str, user: str, schema: type[T],
              session: Optional[Session] = None, prompt_version: str = "") -> T: ...


class AnthropicLLM:
    def search(self, *, purpose: str, system: str, user: str, domains: list[str], max_uses: int,
               session: Optional[Session] = None, prompt_version: str = "") -> tuple[str, list[tuple[int, str, str, str]]]:
        """One web search question, restricted to `domains`. Returns (text, citations) where each citation is
        (end position in text, url, title, quoted text). Only what a page was cited for can be trusted."""
        import anthropic
        try:
            response = self.client.messages.create(
                model=self._model_for(purpose), max_tokens=self.settings.anthropic_max_output_tokens, system=self._system(system),
                tools=[{"type": "web_search_20250305", "name": "web_search", "max_uses": max_uses, "allowed_domains": domains}],
                messages=[{"role": "user", "content": user}])
        except (anthropic.RateLimitError, anthropic.APIConnectionError, anthropic.InternalServerError) as exc:
            self._record(session, purpose, prompt_version, "transient_error", error=type(exc).__name__)
            raise TransientError(f"Claude temporarily unavailable ({type(exc).__name__})") from exc
        except anthropic.APIStatusError as exc:
            self._record(session, purpose, prompt_version, "error", error=f"HTTP {exc.status_code}")
            if exc.status_code in (401, 403):
                raise ClaudeAuthError(f"the Anthropic API key was rejected (HTTP {exc.status_code})") from exc
            raise LLMError(f"Claude API error (HTTP {exc.status_code})") from exc
        usage = getattr(response, "usage", None)
        if response.stop_reason == "refusal":
            self._record(session, purpose, prompt_version, "refusal", usage)
            raise ClaudeRefused("Claude declined the request")
        text, cites = "", []
        for block in response.content:
            if getattr(block, "type", "") != "text":
                continue
            text += block.text
            for c in getattr(block, "citations", None) or []:
                url = getattr(c, "url", "") or ""
                if url:
                    cites.append((len(text), url, getattr(c, "title", "") or "", getattr(c, "cited_text", "") or ""))
        self._record(session, purpose, prompt_version, "ok", usage)
        return text, cites

    def check_key(self) -> None:
        """Ask Anthropic to accept the key without using any tokens (lists one model). Raises ClaudeAuthError if the key
        is rejected; any other problem (network, outage) is left alone, because the loop copes with those."""
        import anthropic
        try:
            self.client.models.list(limit=1)
        except anthropic.AuthenticationError as exc:
            raise ClaudeAuthError("the Anthropic API key was rejected (HTTP 401)") from exc
        except anthropic.PermissionDeniedError as exc:
            raise ClaudeAuthError("the Anthropic API key was rejected (HTTP 403)") from exc
        except anthropic.APIError:
            return

    def __init__(self, settings: Settings, client=None) -> None:
        self.settings = settings
        if client is None:
            key = settings.anthropic_api_key.get_secret_value()
            if not key or not settings.anthropic_model:
                raise ConfigError("ANTHROPIC_API_KEY and ANTHROPIC_MODEL must be set")
            import anthropic
            client = anthropic.Anthropic(api_key=key, max_retries=2, timeout=120.0)
        self.client = client

    def _system(self, system: str):
        """The instruction text, marked for the prompt cache when caching is on and the text is long enough to matter. It is the
        same text on every call of a kind, so it is read from the cache (a fraction of the price) while it is reused within
        minutes. Only the instruction text is marked; the email and document text that follow it are never cached."""
        s = self.settings
        if not getattr(s, "prompt_caching_enabled", False) or len(system) < s.prompt_cache_min_chars:
            return system
        return [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]

    def _small(self, purpose: str) -> bool:
        wanted = {x.strip() for x in (self.settings.small_model_purposes or "").split(",") if x.strip()}
        return bool(self.settings.anthropic_model_small) and purpose in wanted

    def _model_for(self, purpose: str) -> str:
        """The cheaper model for the small, simple jobs (classification, HSN wording, summaries); document reading always uses the main model."""
        return self.settings.anthropic_model_small if self._small(purpose) else self.settings.anthropic_model

    def _effort_for(self, purpose: str) -> dict:
        if self._small(purpose):
            e = self.settings.anthropic_effort_small
            return {"output_config": {"effort": e}} if e else {}
        return {"output_config": {"effort": self.settings.anthropic_effort}}

    def _record(self, session: Optional[Session], purpose: str, prompt_version: str, status: str,
                usage=None, error: str = "") -> None:
        if session is None:
            return
        session.add(AgentExecution(
            purpose=purpose, model=self._model_for(purpose), prompt_version=prompt_version,
            input_tokens=getattr(usage, "input_tokens", None), output_tokens=getattr(usage, "output_tokens", None),
            cache_read_tokens=getattr(usage, "cache_read_input_tokens", None) or None,
            cache_write_tokens=getattr(usage, "cache_creation_input_tokens", None) or None,
            status=status, error=error[:500] or None, email_id=current_email_id()))
        session.flush()

    def read_image(self, *, purpose: str, system: str, user: str, images: list[tuple[str, str]], schema: type[T],
                   session: Optional[Session] = None, prompt_version: str = "") -> T:
        """Like parse(), but Claude is also shown page images. images: (media type, base64 data). Same validation,
        same retry rule, same record in agent_execution; no image and no text is logged."""
        import anthropic
        content = [{"type": "image", "source": {"type": "base64", "media_type": mt, "data": data}} for mt, data in images]
        content.append({"type": "text", "text": user})
        try:
            response = self.client.messages.parse(
                model=self._model_for(purpose), max_tokens=self.settings.anthropic_max_output_tokens, system=self._system(system),
                messages=[{"role": "user", "content": content}], output_format=schema,
                output_config={"effort": self.settings.anthropic_effort})
        except (anthropic.RateLimitError, anthropic.APIConnectionError, anthropic.InternalServerError) as exc:
            self._record(session, purpose, prompt_version, "transient_error", error=type(exc).__name__)
            raise TransientError(f"Claude temporarily unavailable ({type(exc).__name__})") from exc
        except ValidationError as exc:      # the SDK checks the JSON before we see it: an answer cut off at the limit arrives here
            self._record(session, purpose, prompt_version, "invalid", error="answer was cut off or did not match the format")
            raise ClaudeOutputInvalid("Claude's answer was cut off or did not match the required format") from exc
        except anthropic.APIStatusError as exc:
            self._record(session, purpose, prompt_version, "error", error=f"HTTP {exc.status_code}")
            if exc.status_code in (401, 403):
                raise ClaudeAuthError(f"the Anthropic API key was rejected (HTTP {exc.status_code})") from exc
            raise LLMError(f"Claude API error (HTTP {exc.status_code})") from exc
        usage = getattr(response, "usage", None)
        if response.stop_reason == "refusal":
            self._record(session, purpose, prompt_version, "refusal", usage)
            raise ClaudeRefused("Claude declined the request")
        if response.stop_reason == "max_tokens":
            self._record(session, purpose, prompt_version, "max_tokens", usage)
            raise ClaudeOutputInvalid("Claude's answer was cut off")
        parsed = getattr(response, "parsed_output", None)
        if parsed is None:
            self._record(session, purpose, prompt_version, "invalid", usage)
            raise ClaudeOutputInvalid("Claude's answer did not match the required format")
        self._record(session, purpose, prompt_version, "ok", usage)
        return parsed

    def parse(self, *, purpose: str, system: str, user: str, schema: type[T],
              session: Optional[Session] = None, prompt_version: str = "") -> T:
        import anthropic
        try:
            response = self.client.messages.parse(
                model=self._model_for(purpose), max_tokens=self.settings.anthropic_max_output_tokens, system=self._system(system),
                messages=[{"role": "user", "content": user}], output_format=schema, **self._effort_for(purpose))
        except (anthropic.RateLimitError, anthropic.APIConnectionError, anthropic.InternalServerError) as exc:
            self._record(session, purpose, prompt_version, "transient_error", error=type(exc).__name__)
            raise TransientError(f"Claude temporarily unavailable ({type(exc).__name__})") from exc
        except ValidationError as exc:      # the SDK checks the JSON before we see it: an answer cut off at the limit arrives here
            self._record(session, purpose, prompt_version, "invalid", error="answer was cut off or did not match the format")
            raise ClaudeOutputInvalid("Claude's answer was cut off or did not match the required format") from exc
        except anthropic.APIStatusError as exc:
            self._record(session, purpose, prompt_version, "error", error=f"HTTP {exc.status_code}")
            if exc.status_code in (401, 403):
                raise ClaudeAuthError(f"the Anthropic API key was rejected (HTTP {exc.status_code})") from exc
            raise LLMError(f"Claude API error (HTTP {exc.status_code})") from exc
        usage = getattr(response, "usage", None)
        if response.stop_reason == "refusal":
            self._record(session, purpose, prompt_version, "refusal", usage)
            raise ClaudeRefused("Claude declined the request")
        if response.stop_reason == "max_tokens":
            self._record(session, purpose, prompt_version, "max_tokens", usage)
            raise ClaudeOutputInvalid("Claude's answer was cut off")
        parsed = getattr(response, "parsed_output", None)
        if parsed is None:
            self._record(session, purpose, prompt_version, "invalid", usage)
            raise ClaudeOutputInvalid("Claude's answer did not match the required format")
        self._record(session, purpose, prompt_version, "ok", usage)
        return parsed
