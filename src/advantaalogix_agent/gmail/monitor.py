"""Poll Gmail: ask the gateway for candidate ids, drop the ones already stored, remember poll state."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models.tables import AppState, EmailRecord

_STATE_PREFIX = "gmail_poll_"


def load_state(session: Session) -> dict[str, str]:
    rows = session.scalars(select(AppState).where(AppState.key.like(f"{_STATE_PREFIX}%"))).all()
    return {r.key[len(_STATE_PREFIX):]: r.value or "" for r in rows}


def save_state(session: Session, state: dict[str, str]) -> None:
    for key, value in state.items():
        row = session.get(AppState, _STATE_PREFIX + key)
        if row is None:
            session.add(AppState(key=_STATE_PREFIX + key, value=value))
        else:
            row.value = value


def collect_new_ids(session: Session, gateway) -> tuple[list[str], dict[str, str]]:
    ids, new_state = gateway.list_new_message_ids(load_state(session))
    if not ids:
        return [], new_state
    known = set(session.scalars(select(EmailRecord.gmail_id).where(EmailRecord.gmail_id.in_(ids))))
    return [i for i in dict.fromkeys(ids) if i not in known], new_state
