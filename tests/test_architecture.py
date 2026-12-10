"""Structural rules from CLAUDE.md, enforced by grep."""
import re
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src" / "advantaalogix_agent"
FILES = [p for p in SRC.rglob("*.py")]


def _hits(pattern: str, allowed: set[str]):
    rx = re.compile(pattern)
    out = []
    for p in FILES:
        rel = p.relative_to(SRC).as_posix()
        if rel in allowed:
            continue
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if rx.search(line) and not line.lstrip().startswith("#"):
                out.append(f"{rel}:{n}: {line.strip()}")
    return out


def test_only_settings_reads_the_environment():
    assert _hits(r"os\.environ|os\.getenv|getenv\(", {"core/settings.py"}) == []


def test_no_direct_status_assignment_outside_status_machine():
    # `x.status = ...` is only allowed inside transition() in models/status.py
    assert _hits(r"\.status\s*=[^=]", {"models/status.py"}) == []


# float is allowed ONLY for confidence scores and thresholds (never money, quantities or weights)
SCORE_FILES = {"core/settings.py", "documents/ocr.py", "documents/types.py", "documents/pdf_reader.py",
               "documents/office_readers.py", "services/routing.py", "schemas/classification.py",
               "schemas/extraction.py", "services/docdata.py", "services/extraction_guard.py"}


def test_no_float_money_types():
    assert _hits(r":\s*float\b|\bfloat\(", SCORE_FILES) == []


def test_audit_rows_only_written_by_audit_service():
    assert _hits(r"(?<!class )ProcessingLog\(", {"services/audit.py"}) == []


def test_package_layout_matches_reference_structure():
    for d in ("agents", "core", "gmail", "documents", "models", "schemas", "services"):
        assert (SRC / d / "__init__.py").exists()


def test_only_the_send_function_calls_gateway_send_or_draft():
    # gateway implementations define send/create_draft; only gmail/sender.py may call them
    calls = r"gateway\.(send|create_draft)\(|\.create_draft\(|\bgateway\.send\("
    allowed = {"gmail/sender.py"}
    assert _hits(r"\.(send|create_draft)\((?!self)", allowed | {"gmail/mock_gateway.py", "gmail/client.py"}) == []
    assert _hits(calls, allowed) == []


def test_no_hardcoded_email_addresses_in_source():
    assert _hits(r"[A-Za-z0-9._-]+@[A-Za-z0-9-]+\.(com|in|org|net)\b", {"core/settings.py"}) == []


def test_nothing_is_rounded_anywhere():
    """Owner decision 2026-12-05: calculate exactly; no rounding, quantising, ceiling or floor in the code."""
    assert _hits(r"\bround\(|quantize|ROUND_|\bceil\(|\bfloor\(|math\.trunc", set()) == []
