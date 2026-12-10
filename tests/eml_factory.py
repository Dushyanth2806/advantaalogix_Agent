"""Build synthetic .eml messages for tests and for tests/emls/ samples. All data is invented."""
from __future__ import annotations

from email.message import EmailMessage
from email.utils import format_datetime
import datetime as dt
from typing import Optional

OWNER = "owner@example.com"
AGENT = "agent@example.org"


def make_eml(*, sender: str = OWNER, subject: str = "Shipment documents", body: str = "Please check.",
             message_id: str = "<m1@example.com>", attachments: Optional[list[tuple[str, bytes]]] = None,
             auth: Optional[tuple[str, str, str]] = ("pass", "pass", "pass"),
             auth_server: str = "mx.google.com", in_reply_to: Optional[str] = None,
             references: Optional[list[str]] = None, html: Optional[str] = None,
             date: Optional[dt.datetime] = None, extra_headers: Optional[dict[str, str]] = None) -> bytes:
    msg = EmailMessage()
    if auth is not None:
        spf, dkim, dmarc = auth
        msg["Authentication-Results"] = (f"{auth_server}; dkim={dkim} header.i=@example.com; "
                                         f"spf={spf} smtp.mailfrom=example.com; dmarc={dmarc} header.from=example.com")
    msg["From"] = f"Sender <{sender}>"
    msg["To"] = AGENT
    msg["Subject"] = subject
    msg["Message-ID"] = message_id
    msg["Date"] = format_datetime(date or dt.datetime(2026, 12, 4, 9, 0, tzinfo=dt.timezone.utc))
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
    if references:
        msg["References"] = " ".join(references)
    for k, v in (extra_headers or {}).items():
        msg[k] = v
    if html is not None and not body:
        msg.set_content(html, subtype="html")
    else:
        msg.set_content(body)
        if html is not None:
            msg.add_alternative(html, subtype="html")
    for name, data in attachments or []:
        maintype, subtype = ("application", "pdf") if name.lower().endswith(".pdf") else ("application", "octet-stream")
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
    return msg.as_bytes()


FAKE_PDF = b"%PDF-1.4\n% synthetic test file, not a real document\n%%EOF\n"
