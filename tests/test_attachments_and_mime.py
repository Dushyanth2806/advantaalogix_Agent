from email import message_from_bytes, policy

import pytest

from advantaalogix_agent.gmail.attachments import safe_name, save_attachments
from advantaalogix_agent.gmail.mime_builder import build_reply, reply_subject
from advantaalogix_agent.gmail.types import ParsedAttachment

from .eml_factory import AGENT, OWNER


def test_safe_name_blocks_path_traversal():
    assert safe_name("../../etc/passwd") == "passwd"
    assert safe_name("..\\..\\win.ini") == "win.ini"
    assert "/" not in safe_name("a/b\\c.pdf") and ".." not in safe_name("....")
    assert safe_name("") == "file"
    assert safe_name("Invoice (1) & PL.pdf") == "Invoice (1) & PL.pdf"


def test_attachments_saved_and_skipped_with_reasons(make_settings, tmp_path):
    s = make_settings(data_dir=tmp_path, max_attachment_mb=1)
    atts = [ParsedAttachment("good.pdf", "application/pdf", b"%PDF data"),
            ParsedAttachment("tool.exe", "application/octet-stream", b"MZ"),
            ParsedAttachment("big.pdf", "application/pdf", b"x" * (1024 * 1024 + 1)),
            ParsedAttachment("same.pdf", "application/pdf", b"%PDF data"),
            ParsedAttachment("noext", "application/octet-stream", b"abc"),
            ParsedAttachment("../../evil.pdf", "application/pdf", b"%PDF other")]
    saved = save_attachments(s, "gid/../1", atts)
    assert [bool(x.path) for x in saved] == [True, False, False, False, False, True]
    assert "not supported" in saved[1].skipped_reason and "larger than 1 MB" in saved[2].skipped_reason
    assert "twice" in saved[3].skipped_reason and "no type" in saved[4].skipped_reason
    for x in saved:
        if x.path:
            assert tmp_path in x.path.parents and x.path.read_bytes()
    assert saved[0].sha256 == saved[3].sha256


@pytest.mark.parametrize("original,expected", [
    ("Quote 123", "Re: Quote 123"), ("Re: Quote 123", "Re: Quote 123"),
    ("RE: Re: Fwd: Quote 123", "Re: Quote 123"), ("", "Re:"), ("Quote\r\nBcc: x@y.z", "Re: Quote Bcc: x@y.z"),
])
def test_reply_subject(original, expected):
    assert reply_subject(original) == expected


def test_reply_message_is_threaded_single_recipient_no_cc():
    raw = build_reply(from_address=AGENT, to_address=OWNER, original_subject="Re: Docs",
                      body_text="Hello", body_html="<p>Hello</p>", in_reply_to="<orig@x>",
                      references=["<root@x>", "<orig@x>"])
    msg = message_from_bytes(raw, policy=policy.default)
    assert msg["To"] == OWNER and msg["Subject"] == "Re: Docs" and msg["From"] == AGENT
    assert msg["Cc"] is None and msg["Bcc"] is None
    assert msg["In-Reply-To"] == "<orig@x>" and msg["References"] == "<root@x> <orig@x>"
    assert msg.get_body(("plain",)).get_content().strip() == "Hello"
    assert msg.get_body(("html",)) is not None


@pytest.mark.parametrize("to", ["a@x.com, b@x.com", "a@x.com\r\nBcc: b@x.com", "", "a@x.com;b@x.com", "Name <a@x.com>"])
def test_bad_recipients_refused(to):
    with pytest.raises(ValueError):
        build_reply(from_address=AGENT, to_address=to, original_subject="s", body_text="b")


def test_a_new_message_has_no_re_prefix_and_no_thread_headers():
    raw = build_reply(from_address=AGENT, to_address=OWNER, original_subject="Reminder: case SC-000001 is waiting",
                      body_text="Hello", in_reply_to="<orig@x>", references=["<root@x>"], as_reply=False)
    msg = message_from_bytes(raw, policy=policy.default)
    assert msg["Subject"] == "Reminder: case SC-000001 is waiting"
    assert msg["In-Reply-To"] is None and msg["References"] is None and msg["Cc"] is None
