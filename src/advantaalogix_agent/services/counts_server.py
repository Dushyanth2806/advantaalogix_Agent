"""Socket.IO feed of live mail counts per person (owner request 2026-12-09).

A data feed only: no page, no screen. A client connects with the token, gets the counts at once, and receives a new
snapshot whenever anything changes. It reads the agent's database and never writes to it, and it never reads mail
content. The agent itself is not touched: this is a separate process (scripts/counts_server.py).

Safety: the token is required (the server refuses to start without one); it listens on this computer only unless the
owner changes COUNTS_SOCKET_HOST; browsers from other origins are refused unless listed in COUNTS_SOCKET_ORIGINS;
period and address arguments are checked; failures never leak details.

Events
  server -> client  "counts"            full snapshot {period, people, totals}; sent on connect and on every change
  client -> server  "get_counts"        {period?: all|today|7d|30d} -> acknowledged with a snapshot
  client -> server  "get_person"        {address, period?} -> acknowledged with that person's counted mails (references only)
  client -> server  "set_period"        {period} -> the periods this connection receives pushes for
"""
from __future__ import annotations

import asyncio
import hmac
import threading
from typing import Optional

import socketio
from aiohttp import web
from sqlalchemy.orm import sessionmaker

from ..core.exceptions import ConfigError
from ..core.logger import get_logger
from ..core.settings import Settings
from .mail_counts import PERIODS, change_signature, counts_by_person, person_detail

log = get_logger("advantaalogix.counts")


def _period(value) -> str:
    return value if isinstance(value, str) and value in PERIODS else "all"


class CountsFeed:
    def __init__(self, settings: Settings, session_factory: sessionmaker, store=None, engine=None) -> None:
        token = settings.counts_socket_token.get_secret_value()
        if not token:
            raise ConfigError("COUNTS_SOCKET_TOKEN is empty: set a long random token in .env before starting the counts server")
        self.token = token
        self.settings = settings
        self.session_factory = session_factory
        self.store, self.engine = store, engine              # MongoDB is the database: the local copy is refreshed from it when it changes
        self._lock = threading.Lock()
        self._mongo_signature = None
        self.periods: dict[str, str] = {}                      # connection id -> the period it receives pushes for
        self.sio = socketio.AsyncServer(async_mode="aiohttp", cors_allowed_origins=settings.counts_socket_origins or [],
                                        logger=False, engineio_logger=False)
        self.app = web.Application()
        self.sio.attach(self.app)
        self._signature: Optional[tuple] = None
        self._task: Optional[asyncio.Task] = None
        self.app.on_startup.append(self._start)
        self.app.on_cleanup.append(self._stop)
        self.sio.on("connect", self._connect)
        self.sio.on("disconnect", self._disconnect)
        self.sio.on("get_counts", self._get_counts)
        self.sio.on("get_person", self._get_person)
        self.sio.on("set_period", self._set_period)

    # ---- database work runs in a thread so the feed never blocks
    def _snapshot_sync(self, period: str) -> dict:
        with self._lock, self.session_factory() as session:
            return counts_by_person(session, period)

    def _detail_sync(self, address: str, period: str) -> dict:
        with self._lock, self.session_factory() as session:
            return person_detail(session, address, period)

    def _signature_sync(self) -> tuple:
        with self._lock:
            if self.store is not None:                       # reload the local copy only when MongoDB has something new
                sig = self.store.signature()
                if sig != self._mongo_signature:
                    self.store.rebuild(self.engine)
                    self._mongo_signature = sig
            with self.session_factory() as session:
                return change_signature(session)

    # ---- events
    async def _connect(self, sid, environ, auth):
        given = auth.get("token") if isinstance(auth, dict) else None
        if not isinstance(given, str) or not hmac.compare_digest(given.encode("utf-8"), self.token.encode("utf-8")):
            log.warning("counts feed: a connection was refused (wrong or missing token)")
            raise socketio.exceptions.ConnectionRefusedError("unauthorised")
        self.periods[sid] = "all"
        await self.sio.emit("counts", await asyncio.to_thread(self._snapshot_sync, "all"), to=sid)

    async def _disconnect(self, sid, *args):
        self.periods.pop(sid, None)

    async def _get_counts(self, sid, data=None):
        period = _period(data.get("period") if isinstance(data, dict) else None)
        return await asyncio.to_thread(self._snapshot_sync, period)

    async def _get_person(self, sid, data=None):
        if not isinstance(data, dict) or not isinstance(data.get("address"), str) or not data["address"].strip():
            return {"error": "send an address in {address: ...}"}
        return await asyncio.to_thread(self._detail_sync, data["address"], _period(data.get("period")))

    async def _set_period(self, sid, data=None):
        if sid in self.periods:
            self.periods[sid] = _period(data.get("period") if isinstance(data, dict) else None)
            return {"period": self.periods[sid]}
        return {"error": "not connected"}

    # ---- pushing changes
    async def push_if_changed(self) -> bool:
        signature = await asyncio.to_thread(self._signature_sync)
        if signature == self._signature:
            return False
        self._signature = signature
        for period in {p for p in self.periods.values()}:
            snapshot = await asyncio.to_thread(self._snapshot_sync, period)
            for sid in [s for s, p in self.periods.items() if p == period]:
                await self.sio.emit("counts", snapshot, to=sid)
        return True

    async def _loop(self) -> None:
        while True:
            try:
                await self.push_if_changed()
            except Exception as exc:                            # a bad read must not stop the feed
                log.warning("counts feed: a refresh failed (%s)", type(exc).__name__)
            await asyncio.sleep(self.settings.counts_socket_poll_seconds)

    async def _start(self, app) -> None:
        self._signature = await asyncio.to_thread(self._signature_sync)
        self._task = asyncio.create_task(self._loop())

    async def _stop(self, app) -> None:
        if self._task:
            self._task.cancel()


def build_feed(settings: Settings, session_factory: sessionmaker, store=None, engine=None) -> CountsFeed:
    return CountsFeed(settings, session_factory, store, engine)
