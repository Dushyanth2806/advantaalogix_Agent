"""Live web look-ups through a headless browser (Phase 10).

Only two kinds of page are ever opened: a carrier tracking page (one carrier per shipment) and the ICEGATE duty
enquiry. A CAPTCHA, a login page or a security block stops the look-up; it is never bypassed. A page that fails
to load is tried once more, then reported. The retrieval time is recorded for every page that was read.

PageFetcher is the interface the rest of the code uses, so tests supply a fake and never touch the web.
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from typing import Optional, Protocol

from ..core.logger import get_logger
from ..core.settings import Settings

log = get_logger("advantaalogix.browser")

OK, BLOCKED, FAILED = "OK", "BLOCKED", "FAILED"

_BLOCK_WORDS = (
    "captcha", "recaptcha", "hcaptcha", "i am not a robot", "i'm not a robot", "verify you are human",
    "are you a robot", "unusual traffic", "access denied", "request blocked", "security check",
    "checking your browser", "attention required", "403 forbidden", "forbidden", "bot detection",
    "please log in", "please login", "sign in to continue", "log in to continue", "login required",
)


@dataclass
class PageResult:
    outcome: str                      # OK, BLOCKED or FAILED
    url: str
    text: str = ""                    # the visible text of the page after the look-up (never stored in logs)
    reason: str = ""                  # plain words, for BLOCKED and FAILED
    retrieved_at: Optional[dt.datetime] = None
    attempts: int = 1


class PageFetcher(Protocol):
    def lookup(self, url: str, reference: str) -> PageResult: ...


def detect_block(text: str) -> str:
    """The reason a page is a CAPTCHA, login or security block, or "" when it looks like a normal page."""
    low = " ".join((text or "").lower().split())
    for word in _BLOCK_WORDS:
        if word in low:
            if word == "forbidden" and len(low) > 600:      # the word on a long real page is not a block
                continue
            if word in ("captcha", "recaptcha", "hcaptcha") and len(low) > 3000:
                continue
            return f"the page asked for a security check or a login ('{word}')"
    return ""


def with_retry(attempt, url: str) -> PageResult:
    """Run one look-up; if the page failed to load, run it once more. A block is never retried."""
    first = attempt()
    if first.outcome != FAILED:
        return first
    second = attempt()
    second.attempts = 2
    return second


_INPUT_PRIORITY = ("bl", "bill", "booking", "container", "track", "cth", "tariff", "hs", "reference", "number", "search")


class PlaywrightFetcher:
    """Open the page, type the reference into the most likely visible text box, submit, read the page text.
    The pages' own layouts differ and can change, so this is deliberately generic: if no usable box is found
    the look-up FAILS plainly and nothing is invented."""

    def __init__(self, settings: Settings) -> None:
        self.headless = settings.browser_headless
        self.channel = settings.browser_channel or None
        self.timeout_ms = settings.browser_timeout_seconds * 1000

    def _once(self, url: str, reference: str) -> PageResult:
        try:
            from playwright.sync_api import Error as PwError, sync_playwright
        except ImportError:
            return PageResult(FAILED, url, reason="the browser tool (playwright) is not installed")
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel=self.channel, headless=self.headless)
                try:
                    page = browser.new_context(accept_downloads=False).new_page()
                    page.set_default_timeout(self.timeout_ms)
                    page.goto(url, wait_until="domcontentloaded")
                    page.wait_for_timeout(1500)
                    first_text = page.inner_text("body")
                    block = detect_block(first_text)
                    if block:
                        return PageResult(BLOCKED, url, reason=block, retrieved_at=_now())
                    if not first_text.strip():
                        return PageResult(FAILED, url, reason="the page showed no content to the automated browser; this can "
                                          "be bot protection, which I do not work around")
                    box = self._find_box(page)
                    if box is None:
                        return PageResult(FAILED, url, reason="no search box was found on the page")
                    box.fill(reference)
                    box.press("Enter")
                    try:
                        page.wait_for_load_state("networkidle", timeout=self.timeout_ms)
                    except PwError:
                        pass
                    page.wait_for_timeout(1500)
                    text = page.inner_text("body")
                    block = detect_block(text)
                    if block:
                        return PageResult(BLOCKED, url, reason=block, retrieved_at=_now())
                    return PageResult(OK, url, text=text, retrieved_at=_now())
                finally:
                    browser.close()
        except Exception as exc:                      # any browser or network failure is a failed load, never a crash
            log.warning("browser look-up failed: %s", type(exc).__name__)
            return PageResult(FAILED, url, reason=f"the page did not load ({type(exc).__name__})")

    @staticmethod
    def _find_box(page):
        boxes = page.locator("input[type=text], input:not([type]), input[type=search], textarea")
        best, best_score = None, -1
        for i in range(min(boxes.count(), 30)):
            el = boxes.nth(i)
            try:
                if not el.is_visible() or not el.is_enabled():
                    continue
                label = " ".join(str(el.get_attribute(a) or "") for a in ("name", "id", "placeholder", "aria-label")).lower()
            except Exception:
                continue
            score = sum(1 for w in _INPUT_PRIORITY if w in label)
            if score > best_score:
                best, best_score = el, score
        return best

    def lookup(self, url: str, reference: str) -> PageResult:
        return with_retry(lambda: self._once(url, reference), url)


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def make_fetcher(settings: Settings) -> Optional[PageFetcher]:
    """The real browser, or None when both live look-ups are switched off in the settings."""
    if not (settings.tracking_enabled or settings.icegate_enabled):
        return None
    return PlaywrightFetcher(settings)
