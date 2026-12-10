"""One agent per data folder. Two loops would read the same mailbox and could answer the same email twice, so the loop
takes a lock file and refreshes it each cycle. A lock not refreshed for STALE_SECONDS is taken over (the old process died)."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

STALE_SECONDS = 600


class AlreadyRunning(Exception):
    pass


class InstanceLock:
    def __init__(self, data_dir: Path, stale_seconds: int = STALE_SECONDS) -> None:
        self.path = Path(data_dir) / "agent.lock"
        self.stale = stale_seconds
        self.held = False

    def _write(self) -> None:
        self.path.write_text(json.dumps({"pid": os.getpid(), "time": time.time()}), encoding="utf-8")

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
        except FileExistsError:
            try:
                age = time.time() - json.loads(self.path.read_text(encoding="utf-8"))["time"]
            except (OSError, ValueError, KeyError):
                age = self.stale + 1
            if age < self.stale:
                raise AlreadyRunning(f"another agent is running here (lock {self.path} refreshed {int(age)} seconds ago)")
        self._write()
        self.held = True

    def refresh(self) -> None:
        if self.held:
            self._write()

    def release(self) -> None:
        if self.held:
            self.path.unlink(missing_ok=True)
            self.held = False

    def __enter__(self) -> "InstanceLock":
        self.acquire()
        return self

    def __exit__(self, *exc) -> None:
        self.release()
