import io
import logging

from advantaalogix_agent.core.logger import SafeFilter, redact


def _logger(name):
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(message)s | %(body)s | %(case)s"
                                           if False else "%(message)s"))
    handler.addFilter(SafeFilter())
    log = logging.getLogger(name)
    log.handlers = [handler]
    log.setLevel(logging.DEBUG)
    log.propagate = False
    return log, stream


def test_redacts_api_keys_and_tokens():
    text = ("key sk-ant-api03-ABCDEFGH12345 and Bearer abcdefghijkl.mno and "
            "refresh_token: '1//0gAbCdEfGhIjKlMnOpQrStUv' and ya29.a0AfH6SMBxyz")
    out = redact(text)
    for secret in ("sk-ant-api03-ABCDEFGH12345", "abcdefghijkl.mno", "1//0gAbCdEf", "ya29.a0AfH6SMBxyz"):
        assert secret not in out
    assert "[REDACTED]" in out


def test_log_line_never_contains_secret():
    log, stream = _logger("t1")
    log.info("calling with %s", "sk-ant-api03-SECRETSECRET99")
    assert "SECRETSECRET99" not in stream.getvalue()


def test_content_fields_are_omitted():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(message)s %(body)s"))
    handler.addFilter(SafeFilter())
    log = logging.getLogger("t2")
    log.handlers, log.propagate = [handler], False
    log.setLevel(logging.INFO)
    log.info("processed email", extra={"body": "Invoice total EUR 20,154.40 for ACME"})
    out = stream.getvalue()
    assert "20,154.40" not in out and "ACME" not in out
    assert "[content omitted]" in out


def test_exception_text_is_redacted():
    log, stream = _logger("t3")
    try:
        raise RuntimeError("failed with api_key=sk-ant-live-ZZZZZZZZZZ")
    except RuntimeError:
        log.exception("boom")
    assert "ZZZZZZZZZZ" not in stream.getvalue()
