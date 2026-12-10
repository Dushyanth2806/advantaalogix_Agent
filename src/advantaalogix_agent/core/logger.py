"""Logger that never writes secrets or document content.

- Secrets (API keys, bearer tokens, OAuth tokens) are redacted from messages and arguments.
- Structured fields named like content (body, text, content, snippet, ...) are replaced by a placeholder.
Log ids, hashes, statuses and short reasons only.
"""
from __future__ import annotations

import logging
import re
import sys

_SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]{8,}"),
    re.compile(r"(?i)(refresh_token|access_token|client_secret|api[_-]?key|password|token)"
               r"(['\"]?\s*[:=]\s*['\"]?)([^\s'\",}]+)"),
    re.compile(r"ya29\.[A-Za-z0-9_\-]+"),
    re.compile(r"1//[A-Za-z0-9_\-]{20,}"),
]
CONTENT_FIELDS = {"body", "text", "content", "snippet", "html", "raw", "document_text",
                  "narration", "attachment", "prompt", "response"}
_MAX_MESSAGE = 2000


def redact(value: str) -> str:
    out = value
    for pat in _SECRET_PATTERNS:
        if pat.groups >= 3:
            out = pat.sub(lambda m: f"{m.group(1)}{m.group(2)}[REDACTED]", out)
        else:
            out = pat.sub("[REDACTED]", out)
    return out


class SafeFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        message = redact(record.getMessage())
        if len(message) > _MAX_MESSAGE:
            message = message[:_MAX_MESSAGE] + "...[truncated]"
        record.msg, record.args = message, None
        for key in list(record.__dict__):
            if key.lower() in CONTENT_FIELDS:
                record.__dict__[key] = "[content omitted]"
            elif isinstance(record.__dict__[key], str) and key not in {"msg", "levelname", "name"}:
                record.__dict__[key] = redact(record.__dict__[key])
        if record.exc_info and record.exc_info[1] is not None:
            record.exc_text = redact(logging.Formatter().formatException(record.exc_info))
            record.exc_info = None
        return True


def get_logger(name: str = "advantaalogix", level: str = "INFO") -> logging.Logger:
    logger = logging.getLogger(name)
    if not any(isinstance(f, SafeFilter) for f in logger.filters):
        logger.addFilter(SafeFilter())
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        handler.addFilter(SafeFilter())
        logger.addHandler(handler)
        logger.propagate = False
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    return logger
