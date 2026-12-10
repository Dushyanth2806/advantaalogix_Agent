"""Build reply messages that stay in the original Gmail thread (subject "Re: <original>", In-Reply-To)."""
from __future__ import annotations

import re
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from typing import Optional

_RE_PREFIX = re.compile(r"^\s*((re|fwd?)\s*:\s*)+", re.IGNORECASE)


def reply_subject(original: str) -> str:
    """'Re: <original>' with any existing Re:/Fwd: prefixes collapsed to a single 'Re: '."""
    base = _RE_PREFIX.sub("", _clean_header(original)).strip()
    return f"Re: {base}" if base else "Re:"


def _clean_header(value: str) -> str:
    """No line breaks in headers (header injection)."""
    return re.sub(r"[\r\n]+", " ", value or "").strip()


def build_reply(*, from_address: str, to_address: str, original_subject: str, body_text: str,
                body_html: Optional[str] = None, in_reply_to: Optional[str] = None,
                references: Optional[list[str]] = None, as_reply: bool = True) -> bytes:
    for name, value in (("from", from_address), ("to", to_address)):
        if not value or re.search(r"[\r\n,;<>]", value):
            raise ValueError(f"invalid {name} address")
    msg = EmailMessage()
    msg["From"] = from_address
    msg["To"] = to_address                      # exactly one recipient; no Cc, no Bcc
    msg["Subject"] = reply_subject(original_subject) if as_reply else (_clean_header(original_subject) or "Reminder")
    if not as_reply:                            # a new message: no thread headers
        in_reply_to, references = None, None
    msg["Date"] = formatdate(localtime=False)
    msg["Message-ID"] = make_msgid(domain=from_address.rsplit("@", 1)[-1])
    if in_reply_to:
        msg["In-Reply-To"] = _clean_header(in_reply_to)
        refs = [r for r in (references or []) if r] + [in_reply_to]
        msg["References"] = _clean_header(" ".join(dict.fromkeys(refs)))
    msg.set_content(body_text)
    if body_html:
        msg.add_alternative(body_html, subtype="html")
    return msg.as_bytes()
