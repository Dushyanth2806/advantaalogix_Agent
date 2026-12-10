"""MongoDB as the system of record (owner decision 2026-12-10: "replace the database with MongoDB").

How it works, so nothing else in the agent had to be rewritten (42 files and 128 queries use the relational models):

- Every table is a MongoDB collection of the same name, one document per row, `_id` = the row's primary key.
- The agent still works on a small LOCAL SQLite file (data/mongo_cache.db). That file is a disposable working copy: it is
  deleted and rebuilt from MongoDB every time the agent starts, so it can be lost at any time without losing data.
- Every change is written to MongoDB BEFORE the local commit finishes (a session 'before_commit' hook). If MongoDB cannot be
  reached the commit fails, the cycle is counted as failed, and the email is simply processed again later. Nothing is
  ever committed locally that MongoDB does not have.
- Only the agent writes. Raw emails and attachments stay as files in data/incoming (MongoDB holds their paths).

Values are stored exactly: enums as their text value, Decimals as text (never floats), datetimes as UTC datetimes, JSON as
JSON. No secret and no document text beyond what the relational tables already held is added."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal
from enum import Enum
from typing import Any, Optional

from sqlalchemy import event, insert, inspect as sa_inspect, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from ..core.logger import get_logger
from .base import Base, DecimalString, UTCDateTime, create_all

log = get_logger("advantaalogix.mongo")
BATCH = 500


def _to_mongo(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dt.datetime):
        return value if value.tzinfo else value.replace(tzinfo=dt.timezone.utc)
    return value


def _from_mongo(column, value: Any) -> Any:
    if value is None:
        return None
    t = column.type
    if isinstance(t, UTCDateTime):
        return value if value.tzinfo else value.replace(tzinfo=dt.timezone.utc)
    if isinstance(t, DecimalString):
        return Decimal(str(value))
    enum_class = getattr(t, "enum_class", None)
    if enum_class is not None:
        return enum_class(value)
    return value


def _doc(obj) -> tuple[Any, dict]:
    """(primary key, document) for one ORM object, with each value in a form MongoDB keeps exactly."""
    mapper = sa_inspect(obj).mapper
    doc = {}
    for attr in mapper.column_attrs:
        doc[attr.columns[0].name] = _to_mongo(getattr(obj, attr.key))
    pk = mapper.primary_key_from_instance(obj)[0]
    return pk, doc


class MongoStore:
    def __init__(self, database) -> None:
        self.db = database

    # ---------------------------------------------------------------- connect
    @classmethod
    def connect(cls, uri: str, database_name: str) -> "MongoStore":
        from pymongo import MongoClient
        client = MongoClient(uri, tz_aware=True, serverSelectionTimeoutMS=10000, appname="advantaalogix-agent")
        client.admin.command("ping")                       # raises ServerSelectionTimeoutError / OperationFailure if unreachable or refused
        return cls(client[database_name])

    # ---------------------------------------------------------------- local cache <- MongoDB
    def rebuild(self, engine: Engine) -> dict[str, int]:
        """Drop the local working copy and refill it from MongoDB. Returns rows loaded per table."""
        from . import tables  # noqa: F401
        Base.metadata.drop_all(engine)
        create_all(engine)
        counts: dict[str, int] = {}
        for table in Base.metadata.sorted_tables:             # parents before children
            cols = {c.name: c for c in table.columns}
            batch, n = [], 0
            with engine.begin() as conn:
                for doc in self.db[table.name].find({}):
                    row = {name: _from_mongo(col, doc.get(name)) for name, col in cols.items() if name in doc or col.primary_key}
                    batch.append(row)
                    n += 1
                    if len(batch) >= BATCH:
                        conn.execute(insert(table), batch)
                        batch = []
                if batch:
                    conn.execute(insert(table), batch)
            counts[table.name] = n
        return counts

    # ---------------------------------------------------------------- local database -> MongoDB (one-time migration)
    def upload_from(self, engine: Engine, replace: bool = False) -> dict[str, int]:
        """Copy every row of a relational database into MongoDB. Refuses to touch a collection that already has data unless
        replace=True."""
        from . import tables  # noqa: F401
        existing = [t.name for t in Base.metadata.sorted_tables if self.db[t.name].count_documents({}, limit=1)]
        if existing and not replace:
            raise RuntimeError(f"MongoDB already holds data in: {', '.join(existing)}. Nothing was copied.")
        counts: dict[str, int] = {}
        for table in Base.metadata.sorted_tables:
            with engine.connect() as conn:
                rows = [dict(r._mapping) for r in conn.execute(select(table))]
            pk_name = next(iter(table.primary_key.columns)).name
            docs = [{**{k: _to_mongo(v) for k, v in row.items()}, "_id": row[pk_name]} for row in rows]
            if replace:
                self.db[table.name].delete_many({})
            for i in range(0, len(docs), BATCH):
                self.db[table.name].insert_many(docs[i:i + BATCH])
            counts[table.name] = len(rows)
        return counts

    # ---------------------------------------------------------------- change signature (for a reader that must refresh)
    def signature(self) -> tuple:
        def top(name: str) -> int:
            d = self.db[name].find_one(sort=[("_id", -1)], projection=["_id"])
            return d["_id"] if d else 0
        return (top("processing_log"), top("outgoing_message"), top("email_record"))

    # ---------------------------------------------------------------- write-through
    def attach(self, session_factory) -> None:
        """Every commit of a session made by `session_factory` is written to MongoDB first."""
        event.listen(session_factory, "after_flush", self._after_flush)
        event.listen(session_factory, "before_commit", self._before_commit)
        event.listen(session_factory, "after_commit", self._clear)
        event.listen(session_factory, "after_soft_rollback", self._clear_on_rollback)

    @staticmethod
    def _pending(session: Session) -> dict:
        return session.info.setdefault("mongo_pending", {})

    def _after_flush(self, session: Session, _ctx) -> None:
        pending = self._pending(session)
        for obj in list(session.new) + [o for o in session.dirty if session.is_modified(o)]:
            pk, doc = _doc(obj)
            pending[(sa_inspect(obj).mapper.local_table.name, pk)] = ("put", doc)
        for obj in list(session.deleted):
            mapper = sa_inspect(obj).mapper
            pending[(mapper.local_table.name, mapper.primary_key_from_instance(obj)[0])] = ("del", None)

    def _before_commit(self, session: Session) -> None:
        session.flush()                                     # make sure everything is recorded, with its final ids
        pending = self._pending(session)
        if not pending:
            return
        for (table, pk), (action, doc) in pending.items():       # a commit changes a handful of rows
            if action == "put":
                self.db[table].replace_one({"_id": pk}, {**doc, "_id": pk}, upsert=True)
            else:
                self.db[table].delete_one({"_id": pk})            # a failure here aborts the commit: nothing is kept that MongoDB lacks

    def _clear(self, session: Session) -> None:
        session.info.pop("mongo_pending", None)

    def _clear_on_rollback(self, session: Session, _previous) -> None:
        if not session.in_transaction():
            session.info.pop("mongo_pending", None)
