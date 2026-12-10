"""Health of the agent: a heartbeat file written by the loop, and checks anyone can run (scripts/health_check.py).
Holds no email or document content."""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from sqlalchemy import text

from ..core.settings import Settings

HEARTBEAT = "health"
NEVER = 10 ** 12          # "no valid time": far older than any limit


@dataclass
class HealthItem:
    name: str
    ok: bool
    detail: str


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def write_heartbeat(settings: Settings, *, ok: bool, messages: int, consecutive_failures: int) -> None:
    path = Path(settings.data_dir) / HEARTBEAT
    payload = {"time": _now().isoformat(), "ok": ok, "messages": messages, "consecutive_failures": consecutive_failures}
    tmp = path.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass                                    # a full or read-only disk is reported by the health check, not here


def read_heartbeat(settings: Settings) -> Optional[dict]:
    try:
        return json.loads((Path(settings.data_dir) / HEARTBEAT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def check_health(settings: Settings, session_factory=None, now: Optional[dt.datetime] = None) -> list[HealthItem]:
    now = now or _now()
    items: list[HealthItem] = []
    beat = read_heartbeat(settings)
    if beat is None:
        items.append(HealthItem("loop", False, "no heartbeat file: the loop has not run here yet"))
    else:
        try:
            age = (now - dt.datetime.fromisoformat(beat["time"])).total_seconds()
        except (KeyError, ValueError):
            age = NEVER
        fresh = age <= settings.health_max_age_seconds
        items.append(HealthItem("loop", fresh, f"last cycle {int(age)} seconds ago (limit {settings.health_max_age_seconds})"
                                if age != NEVER else "heartbeat file is unreadable"))
        failing = int(beat.get("consecutive_failures", 0))
        items.append(HealthItem("recent cycles", failing < settings.alert_after_failures,
                                f"{failing} failed cycle(s) in a row"))
    try:
        probe = Path(settings.data_dir) / ".write_test"
        probe.write_text("x", encoding="utf-8")
        probe.unlink()
        free_mb = shutil.disk_usage(settings.data_dir).free // (1024 * 1024)
        items.append(HealthItem("data folder", free_mb >= settings.min_free_disk_mb,
                                f"writable, {free_mb} MB free (minimum {settings.min_free_disk_mb})"))
    except OSError as exc:
        items.append(HealthItem("data folder", False, f"not writable ({type(exc).__name__})"))
    if session_factory is not None:
        try:
            with session_factory() as s:
                s.execute(text("SELECT 1"))
            items.append(HealthItem("database", True, "reachable"))
        except Exception as exc:
            items.append(HealthItem("database", False, f"not reachable ({type(exc).__name__})"))
    items.append(HealthItem("Claude key", bool(settings.anthropic_api_key.get_secret_value() and settings.anthropic_model),
                            "set" if settings.anthropic_api_key.get_secret_value() else "ANTHROPIC_API_KEY or model is empty"))
    items.append(HealthItem("Gmail token", bool(settings.gmail_token_json.get_secret_value()),
                            "set" if settings.gmail_token_json.get_secret_value() else "GMAIL_TOKEN_JSON is empty (needed for live mail)"))
    tess = settings.tesseract_cmd or shutil.which("tesseract")
    items.append(HealthItem("OCR (Tesseract)", bool(tess and (Path(tess).exists() or shutil.which(str(tess)))),
                            "found" if tess else "not found: scanned documents cannot be read"))
    items.append(HealthItem("allowed senders", bool(settings.allowed_senders),
                            f"{len(settings.allowed_senders)} configured" if settings.allowed_senders
                            else "ALLOWED_SENDERS is empty: every email is ignored"))
    return items


def render(items: list[HealthItem]) -> str:
    lines = [f"{'OK  ' if i.ok else 'FAIL'} {i.name}: {i.detail}" for i in items]
    lines.append("HEALTHY" if all(i.ok for i in items) else "NOT HEALTHY")
    return "\n".join(lines)


def is_alive(settings: Settings, now: Optional[dt.datetime] = None) -> bool:
    """The container health check: the loop has run recently. Config items (keys) are not part of it."""
    return all(i.ok for i in check_health(settings, None, now) if i.name in ("loop", "data folder"))
