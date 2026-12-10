"""Remember Claude's answer to EXACTLY the same input, so it is never paid for twice (token saving, owner request 2026-12-10).

Only used where the input is fully known and the answer is a pure function of it: the live ICEGATE page text read into the official
wording, and one goods description judged against that wording. The fingerprint covers the model, the prompt version and the whole
user text, so changed page text, a changed description, a new prompt or a new model is a new question. Nothing is guessed or
approximated, and no document content is logged."""
from __future__ import annotations

import hashlib
from typing import Optional, Type, TypeVar

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models.tables import LlmMemo

T = TypeVar("T", bound=BaseModel)


def enabled(llm) -> bool:
    return bool(getattr(getattr(llm, "settings", None), "llm_memo_enabled", True))


def fingerprint(llm, purpose: str, prompt_version: str, system: str, user: str) -> str:
    model = llm._model_for(purpose) if hasattr(llm, "_model_for") else ""
    raw = "\x1f".join([model, purpose, prompt_version, system, user])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def recall(session: Optional[Session], key: str, model: Type[T]) -> Optional[T]:
    if session is None:
        return None
    row = session.scalars(select(LlmMemo).where(LlmMemo.fingerprint == key)).first()
    if row is None:
        return None
    try:
        return model.model_validate_json(row.payload)
    except Exception:
        return None


def remember(session: Optional[Session], key: str, purpose: str, value: BaseModel) -> None:
    if session is None:
        return
    if session.scalars(select(LlmMemo).where(LlmMemo.fingerprint == key)).first() is None:
        session.add(LlmMemo(fingerprint=key, purpose=purpose, payload=value.model_dump_json()))
        session.flush()
