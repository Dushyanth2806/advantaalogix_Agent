"""THE status machine.

Every status change goes through transition(). It checks the allowed-transition table,
changes the status and writes an audit row. Assigning a status any other way raises
DirectStatusWriteError (guard installed on every status column).
"""
from __future__ import annotations

import contextvars
from enum import Enum
from typing import Iterator

from sqlalchemy import event
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import NEVER_SET, NO_VALUE

from ..core.exceptions import DirectStatusWriteError, IllegalTransition
from .base import Base
from .enums import (ApprovalStatus, CaseStatus, CorrectionStatus, EmailStatus, OpportunityStatus,
                    QuotationStatus, ServiceRequestStatus)
from . import tables

E, C, Q, O, S, A, R = (EmailStatus, CaseStatus, QuotationStatus, OpportunityStatus,
                       ServiceRequestStatus, ApprovalStatus, CorrectionStatus)

INITIAL: dict[type[Enum], Enum] = {
    E: E.RECEIVED, C: C.OPEN, Q: Q.DRAFT, O: O.NEW, S: S.OPEN, A: A.OPEN, R: R.OPEN,
}

TRANSITIONS: dict[type[Enum], dict[Enum, set[Enum]]] = {
    E: {
        E.RECEIVED: {E.PARSED, E.FAILED, E.IGNORED, E.DUPLICATE},
        E.PARSED: {E.CLASSIFIED, E.FAILED},
        E.CLASSIFIED: {E.PROCESSED, E.FAILED},
        E.PROCESSED: set(), E.FAILED: set(), E.IGNORED: set(), E.DUPLICATE: set(),
    },
    C: {
        C.OPEN: {C.VERIFICATION_RUNNING, C.REJECTED},
        C.VERIFICATION_RUNNING: {C.DISCREPANCIES_FOUND, C.VERIFIED},
        C.DISCREPANCIES_FOUND: {C.CORRECTION_REQUESTED, C.RESUBMITTED, C.REJECTED},
        C.CORRECTION_REQUESTED: {C.RESUBMITTED, C.REJECTED},
        C.RESUBMITTED: {C.VERIFICATION_RUNNING},
        C.VERIFIED: {C.CLEARED, C.RESUBMITTED, C.REJECTED},
        C.CLEARED: set(), C.REJECTED: set(),
    },
    Q: {
        Q.DRAFT: {Q.AWAITING_INTERNAL_APPROVAL, Q.AWAITING_MISSING_INFO, Q.AWAITING_UPDATED_RATES,
                  Q.CALCULATED, Q.SUPERSEDED},
        Q.AWAITING_MISSING_INFO: {Q.DRAFT, Q.SUPERSEDED},
        Q.AWAITING_UPDATED_RATES: {Q.DRAFT, Q.SUPERSEDED},
        Q.CALCULATED: {Q.SUPERSEDED},
        Q.SUPERSEDED: set(),
        Q.AWAITING_INTERNAL_APPROVAL: {Q.APPROVED, Q.REJECTED},
        Q.APPROVED: {Q.SENT_TO_CUSTOMER},
        Q.SENT_TO_CUSTOMER: set(), Q.REJECTED: set(),
    },
    O: {
        O.NEW: {O.FOLLOW_UP, O.WON, O.LOST},
        O.FOLLOW_UP: {O.WON, O.LOST},
        O.WON: {O.CONVERTED_TO_BOOKING},
        O.LOST: set(), O.CONVERTED_TO_BOOKING: set(),
    },
    S: {
        S.OPEN: {S.IN_PROGRESS},
        S.IN_PROGRESS: {S.WAITING_FOR_CUSTOMER, S.RESOLVED},
        S.WAITING_FOR_CUSTOMER: {S.IN_PROGRESS, S.RESOLVED},
        S.RESOLVED: {S.OPEN},
    },
    A: {
        A.OPEN: {A.APPROVED, A.REJECTED, A.EXPIRED},
        A.APPROVED: set(), A.REJECTED: set(), A.EXPIRED: set(),
    },
    R: {
        R.OPEN: {R.SENT, R.CLOSED},
        R.SENT: {R.FIXED, R.STILL_OPEN, R.CLOSED},
        R.STILL_OPEN: {R.SENT, R.FIXED, R.CLOSED},
        R.FIXED: {R.CLOSED}, R.CLOSED: set(),
    },
}

_ALLOW_WRITE: contextvars.ContextVar[bool] = contextvars.ContextVar("allow_status_write", default=False)


def _coerce(enum_cls: type[Enum], value) -> Enum:
    return value if isinstance(value, enum_cls) else enum_cls(value)


def allowed_next(obj) -> set[Enum]:
    enum_cls = type(obj).__status_enum__
    return set(TRANSITIONS[enum_cls][_coerce(enum_cls, obj.status)])


def transition(session: Session, obj, new_status, actor: str, reason: str = ""):
    """Change obj.status if the machine allows it, and write the audit row."""
    from ..services.audit import write_audit  # local import: services depends on models

    enum_cls = getattr(type(obj), "__status_enum__", None)
    if enum_cls is None:
        raise IllegalTransition(f"{type(obj).__name__} has no status machine")
    new = _coerce(enum_cls, new_status)
    current = _coerce(enum_cls, obj.status)
    if new not in TRANSITIONS[enum_cls][current]:
        raise IllegalTransition(
            f"{type(obj).__name__}: {current.value} -> {new.value} is not allowed")
    if obj.id is None:
        session.flush()
    token = _ALLOW_WRITE.set(True)
    try:
        obj.status = new
    finally:
        _ALLOW_WRITE.reset(token)
    write_audit(session, actor=actor, object_type=type(obj).__name__, object_id=obj.id,
                action="status_change", from_status=current.value, to_status=new.value,
                detail=reason)
    return obj


def _guard(target, value, oldvalue, initiator):
    if _ALLOW_WRITE.get():
        return value
    enum_cls = type(target).__status_enum__
    if oldvalue in (NO_VALUE, NEVER_SET, None) and _coerce(enum_cls, value) == INITIAL[enum_cls]:
        return value
    raise DirectStatusWriteError(
        f"{type(target).__name__}.status must be changed with transition(), not assigned")


def _default_status(target, args, kwargs):
    enum_cls = getattr(type(target), "__status_enum__", None)
    if enum_cls is not None and "status" not in kwargs:
        kwargs["status"] = INITIAL[enum_cls]


def _status_models() -> Iterator[type]:
    for mapper in Base.registry.mappers:
        if getattr(mapper.class_, "__status_enum__", None) is not None:
            yield mapper.class_


def install_guards() -> None:
    for cls in _status_models():
        if not getattr(cls, "_status_guard_installed", False):
            event.listen(cls.status, "set", _guard, retval=True)
            event.listen(cls, "init", _default_status)
            cls._status_guard_installed = True


install_guards()
