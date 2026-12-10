"""The polling loop. A cycle that raises, or in which every email failed, counts as a bad cycle; after
ALERT_AFTER_FAILURES in a row the owner is alerted (once per cooldown). The heartbeat is written every cycle.
The loop stops cleanly at the end of the current cycle when asked (SIGTERM / Ctrl+C)."""
from __future__ import annotations

import time
from typing import Callable, Optional

from ..core.logger import get_logger
from ..core.settings import Settings
from .alerts import maybe_alert, maybe_token_alert
from .health import write_heartbeat
from .lock import InstanceLock
from .workflow import run_cycle

log = get_logger("advantaalogix.runner")


def serve(session_factory, gateway, settings: Settings, llm, *, interval: Optional[int], lock: Optional[InstanceLock] = None,
          sleep: Callable[[float], None] = time.sleep, should_stop: Callable[[], bool] = lambda: False,
          max_cycles: Optional[int] = None, show: Callable[[str], None] = print) -> int:
    failures, cycles = 0, 0
    while True:
        last_error, messages, bad = "", 0, False
        try:
            outcomes = run_cycle(session_factory, gateway, settings, llm)
            messages = len(outcomes)
            for o in outcomes:
                show(f"{o.gmail_id:30} {o.outcome:10} ref={o.reference or '-':10} reply={o.reply or '-':14} {o.reason}")
            show(f"cycle done: {messages} message(s)")
            bad = bool(outcomes) and all(o.outcome == "failed" for o in outcomes)
            if bad:
                last_error = "every email in the cycle failed"
        except Exception as exc:                          # one bad cycle (network, Gmail) must not stop the loop
            if interval is None:
                raise
            bad, last_error = True, type(exc).__name__
            log.error("cycle failed: %s", last_error)
        failures = failures + 1 if bad else 0
        write_heartbeat(settings, ok=not bad, messages=messages, consecutive_failures=failures)
        if lock:
            lock.refresh()
        if bad:
            maybe_alert(session_factory, gateway, settings, failures, last_error)
        maybe_token_alert(session_factory, gateway, settings)          # a cheap query; sends at most once a day, and only when a budget is set
        cycles += 1
        if interval is None or should_stop() or (max_cycles is not None and cycles >= max_cycles):
            return 0
        for _ in range(int(interval)):               # sleep in 1-second steps so a stop request is noticed quickly
            if should_stop():
                return 0
            sleep(1)
