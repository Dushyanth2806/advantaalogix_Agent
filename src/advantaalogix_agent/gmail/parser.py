"""Parse a raw RFC 822 message into a ParsedEmail. Everything parsed here is untrusted data."""
from __future__ import annotations

import datetime as dt
import re
from email import message_from_bytes, policy
from email.message import EmailMessage
from email.utils import getaddresses, parsedate_to_datetime
from html.parser import HTMLParser
from typing import Optional

from .types import ParsedAttachment, ParsedEmail, RawMessage

_AUTH_RESULT = re.compile(r"\b(spf|dkim|dmarc)\s*=\s*([a-z]+)", re.IGNORECASE)
_AUTHSERV = re.compile(r"^\s*([^\s;]+)")


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        if tag in ("br", "p", "div", "tr", "li"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    p = _TextExtractor()
    p.feed(html)
    return re.sub(r"\n{3,}", "\n\n", "".join(p.parts)).strip()


def parse_authentication_results(msg: EmailMessage, trusted_server: str) -> dict[str, str]:
    """Read spf/dkim/dmarc from the TOPMOST Authentication-Results header added by the trusted
    receiving server. Headers a sender could have added lower down are ignored. No trusted header
    means no results (so checks fail closed)."""
    for value in msg.get_all("Authentication-Results") or []:
        value = str(value)
        server = _AUTHSERV.match(value)
        if server and server.group(1).rstrip(";").lower() == trusted_server.lower():
            results: dict[str, str] = {}
            for name, res in _AUTH_RESULT.findall(value):
                name, res = name.lower(), res.lower()
                # dkim may appear several times: any pass counts as pass
                if name not in results or res == "pass":
                    results[name] = res
            return results
        return {}  # topmost header is not from the trusted server: do not look further down
    return {}


def _ids(value: Optional[str]) -> list[str]:
    return re.findall(r"<[^>]+>", value or "")


def parse_email(raw: RawMessage, trusted_auth_server: str = "mx.google.com") -> ParsedEmail:
    msg = message_from_bytes(raw.raw, policy=policy.default)
    addrs = getaddresses([str(msg.get("From", ""))])
    sender = addrs[0][1].strip().lower() if addrs else ""

    body = msg.get_body(preferencelist=("plain", "html"))
    text = ""
    if body is not None:
        content = body.get_content()
        text = html_to_text(content) if body.get_content_type() == "text/html" else content

    attachments: list[ParsedAttachment] = []
    for part in msg.iter_attachments():
        filename = part.get_filename() or ""
        if not filename:
            continue
        payload = part.get_payload(decode=True)
        if part.get_content_type() == "message/rfc822":
            payload = part.get_content().as_bytes()
        if payload is None:
            continue
        attachments.append(ParsedAttachment(filename, part.get_content_type(), payload))

    date: Optional[dt.datetime] = None
    try:
        parsed_date = parsedate_to_datetime(str(msg.get("Date")))
        date = parsed_date if parsed_date.tzinfo else parsed_date.replace(tzinfo=dt.timezone.utc)
        date = date.astimezone(dt.timezone.utc)
    except (TypeError, ValueError):
        pass

    mids = _ids(str(msg.get("Message-ID", "")))
    reply_ids = _ids(str(msg.get("In-Reply-To", "")))
    return ParsedEmail(
        gmail_id=raw.gmail_id, thread_id=raw.thread_id,
        message_id=mids[0] if mids else None,
        in_reply_to=reply_ids[0] if reply_ids else None,
        references=_ids(str(msg.get("References", ""))),
        sender=sender, subject=str(msg.get("Subject", "")).strip(), date=date,
        body_text=text, attachments=attachments,
        auth=parse_authentication_results(msg, trusted_auth_server),
        sender_name=(addrs[0][0] if addrs else "").strip(),
    )
