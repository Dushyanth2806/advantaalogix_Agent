"""Backups of the database (SQLite: a consistent online copy, checked; PostgreSQL: pg_dump) and, if asked, of the saved
emails and attachments. Old backups are pruned (BACKUP_KEEP). Backups hold customer data: keep them as private as the
database itself and never commit them (data/ is git-ignored)."""
from __future__ import annotations

import datetime as dt
import shutil
import sqlite3
import subprocess
import zipfile
from pathlib import Path
from typing import Optional

from sqlalchemy.engine import make_url

from ..core.settings import Settings

PREFIX = "agent-"


class BackupError(Exception):
    pass


def backup_dir(settings: Settings) -> Path:
    d = Path(settings.data_dir) / "backups"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _stamp() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")


def _sqlite_path(url) -> Path:
    if not url.database or url.database == ":memory:":
        raise BackupError("the database is in memory; there is nothing to back up")
    return Path(url.database)


def backup_sqlite(source: Path, dest: Path) -> Path:
    if not source.exists():
        raise BackupError(f"database file not found: {source}")
    src = sqlite3.connect(str(source))
    try:
        dst = sqlite3.connect(str(dest))
        try:
            src.backup(dst)                                  # consistent even while the agent is writing
        finally:
            dst.close()
    finally:
        src.close()
    check = sqlite3.connect(str(dest))
    try:
        result = check.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        check.close()
    if result != "ok":
        dest.unlink(missing_ok=True)
        raise BackupError(f"the backup failed its integrity check ({result})")
    return dest


def backup_postgres(url, dest: Path) -> Path:
    if shutil.which("pg_dump") is None:
        raise BackupError("pg_dump is not installed on this machine")
    cmd = ["pg_dump", "--format=custom", "--file", str(dest), "--host", url.host or "localhost",
           "--port", str(url.port or 5432), "--username", url.username or "", url.database or ""]
    env = {"PGPASSWORD": url.password or "", "PATH": __import__("os").environ.get("PATH", "")}
    done = subprocess.run(cmd, env=env, capture_output=True, text=True)
    if done.returncode != 0:
        dest.unlink(missing_ok=True)
        raise BackupError(f"pg_dump failed (exit {done.returncode})")
    return dest


def backup_files(settings: Settings, dest: Path) -> Path:
    """Zip the saved emails and attachments (everything in the data folder except backups, the database and the heartbeat)."""
    root = Path(settings.data_dir)
    skip = {"backups", "health", "agent.lock"}
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for p in root.rglob("*"):
            rel = p.relative_to(root)
            if not p.is_file() or rel.parts[0] in skip or p.suffix in (".db", ".sqlite") or p.name.endswith((".db-wal", ".db-shm")):
                continue
            z.write(p, rel.as_posix())
    return dest


def prune(settings: Settings) -> list[Path]:
    removed = []
    for pattern in (f"{PREFIX}*.db", f"{PREFIX}*.dump", "files-*.zip"):
        old = sorted(backup_dir(settings).glob(pattern), key=lambda p: p.name, reverse=True)[settings.backup_keep:]
        for p in old:
            p.unlink(missing_ok=True)
            removed.append(p)
    return removed


def run_backup(settings: Settings, with_files: bool = False) -> list[Path]:
    url = make_url(settings.database_url)
    out: list[Path] = []
    if url.get_backend_name() == "sqlite":
        out.append(backup_sqlite(_sqlite_path(url), backup_dir(settings) / f"{PREFIX}{_stamp()}.db"))
    elif url.get_backend_name() == "postgresql":
        out.append(backup_postgres(url, backup_dir(settings) / f"{PREFIX}{_stamp()}.dump"))
    else:
        raise BackupError(f"backups are not supported for {url.get_backend_name()}")
    if with_files:
        out.append(backup_files(settings, backup_dir(settings) / f"files-{_stamp()}.zip"))
    prune(settings)
    return out


def latest(settings: Settings) -> Optional[Path]:
    found = sorted(backup_dir(settings).glob(f"{PREFIX}*"), key=lambda p: p.name, reverse=True)
    return found[0] if found else None
