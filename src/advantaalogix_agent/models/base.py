"""Database plumbing: engine, session, column types, declarative base."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import DateTime, Enum as SAEnum, String, create_engine, event
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.types import TypeDecorator


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


class UTCDateTime(TypeDecorator):
    """Stores naive UTC, returns timezone-aware UTC (SQLite drops tz info)."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime refused; use timezone-aware UTC")
        return value.astimezone(dt.timezone.utc).replace(tzinfo=None)

    def process_result_value(self, value, dialect):
        return None if value is None else value.replace(tzinfo=dt.timezone.utc)


class DecimalString(TypeDecorator):
    """Decimal stored as text: exact on SQLite and PostgreSQL, never float."""

    impl = String(64)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if isinstance(value, float):
            raise TypeError("float refused for money/quantity; use Decimal")
        return str(Decimal(value))

    def process_result_value(self, value, dialect):
        return None if value is None else Decimal(value)


def enum_type(enum_cls):
    """Enum stored as text (portable), validated both ways, loads back as the Enum."""
    return SAEnum(enum_cls, native_enum=False, validate_strings=True, length=40,
                  values_callable=lambda e: [m.value for m in e])


class Base(DeclarativeBase):
    pass


def make_engine(database_url: str, **kwargs) -> Engine:
    """SQLite files get WAL and a busy timeout (the loop and a backup or health check can touch the file together);
    other databases (PostgreSQL) get connection checks so a dropped connection is replaced, not fatal."""
    url = make_url(database_url)
    if url.get_backend_name() != "sqlite":
        kwargs.setdefault("pool_pre_ping", True)
    engine = create_engine(database_url, future=True, **kwargs)
    if url.get_backend_name() == "sqlite" and url.database not in (None, "", ":memory:"):
        @event.listens_for(engine, "connect")
        def _pragmas(dbapi_connection, _record):
            cur = dbapi_connection.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA busy_timeout=10000")
            cur.close()
    return engine


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)


def _add_missing_columns(engine: Engine) -> None:
    """A database made by an earlier version lacks the newest nullable columns: add them (never changes or drops anything)."""
    from sqlalchemy import inspect, text
    insp = inspect(engine)
    for table in Base.metadata.sorted_tables:
        if not insp.has_table(table.name):
            continue
        have = {c["name"] for c in insp.get_columns(table.name)}
        for col in table.columns:
            if col.name not in have and col.nullable and not col.primary_key:
                with engine.begin() as conn:
                    conn.execute(text(f'ALTER TABLE {table.name} ADD COLUMN {col.name} {col.type.compile(engine.dialect)}'))


def create_all(engine: Engine) -> None:
    from . import tables  # noqa: F401  (registers models)
    Base.metadata.create_all(engine)
    _add_missing_columns(engine)
