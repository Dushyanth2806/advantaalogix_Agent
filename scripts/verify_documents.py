"""Check a set of documents from the command line (dry run: nothing is sent, nothing is saved).

  python scripts/verify_documents.py --files "a.pdf" "b.xlsx" ...        # prints the report
  python scripts/verify_documents.py --files ... --html report.html     # also writes the HTML version
  python scripts/verify_documents.py --files ... --show-extraction      # also lists what was read from each file

Claude reads each file once (values are copied, never calculated); Python guards, compares, calculates and writes the
report. The files stay on this machine except the text sent to Claude for reading.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from advantaalogix_agent.core.llm import AnthropicLLM  # noqa: E402
from advantaalogix_agent.core.settings import get_settings  # noqa: E402
from advantaalogix_agent.documents.reader import read_document  # noqa: E402
from advantaalogix_agent.models.base import create_all, make_engine, make_session_factory  # noqa: E402
from advantaalogix_agent.models.tables import AgentExecution  # noqa: E402
from advantaalogix_agent.services.doc_verify import extract_all  # noqa: E402
from advantaalogix_agent.services.report import build_report, render_html, render_text  # noqa: E402
from advantaalogix_agent.services.rules import load_rules  # noqa: E402
from advantaalogix_agent.services.verification import run_checks  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--files", nargs="+", required=True)
    ap.add_argument("--html")
    ap.add_argument("--show-extraction", action="store_true")
    ap.add_argument("--live", action="store_true", help="also run the carrier tracking and ICEGATE HSN checks (opens a browser)")
    ap.add_argument("--short", action="store_true", help="print the short summary reply instead of the full report")
    ap.add_argument("--name", default="", help="sender's display name, for the greeting of --short")
    args = ap.parse_args(argv)

    settings = get_settings()
    engine = make_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    create_all(engine)
    session = make_session_factory(engine)()
    llm = AnthropicLLM(settings)

    docs = [read_document(Path(f), settings) for f in args.files]
    for d in docs:
        pages = f"{len(d.pages)} page(s)"
        problems = f", {len(d.unreadable_pages)} unreadable" if d.unreadable_pages else ""
        print(f"read {d.filename}: {pages}{problems}{' ERROR: ' + d.error if d.error else ''}", file=sys.stderr)
    data = extract_all(session, llm, settings, docs)
    for d in data:
        print(f"extracted {d.filename}: type {d.doc_type}, number {d.doc_key}, {len(d.fields)} values, "
              f"{len(d.line_items)} line(s), {len(d.containers)} container(s), {len(d.dropped)} not verifiable",
              file=sys.stderr)
        if args.show_extraction:
            for f in d.fields:
                print(f"   p{f.page} {f.name}: {f.value}{'  [uncertain]' if f.uncertain else ''}", file=sys.stderr)
            for g in d.dimensions:
                print(f"   p{g['page']} DIMENSIONS: {g['length']} x {g['width']} x {g['height']} {g['unit']} x {g['pieces']} piece(s)"
                      f"{'  [unverified: ' + ', '.join(g['_unverified']) + ']' if g['_unverified'] else ''}", file=sys.stderr)
            for row in d.line_items[:12]:
                print(f"   p{row['page']} LINE {row.get('line_no') or ''}: {row.get('description') or row.get('part_number')} | qty {row.get('quantity')} "
                      f"| price {row.get('unit_price')} | amount {row.get('amount')} | count {row.get('count')} | "
                      f"unit weight {row.get('unit_weight')} | line weight {row.get('line_weight')}", file=sys.stderr)
            for note in d.dropped:
                print(f"   DROPPED {note}", file=sys.stderr)

    result = run_checks(data, settings)
    report = build_report(result, load_rules(), "SC-DRYRUN", 1)
    if args.short:
        from advantaalogix_agent.services.doc_verify import VerificationOutcome
        from advantaalogix_agent.services.short_reply import build_short_reply
        outcome = VerificationOutcome(report, "", "", result, None, 1)
        print(build_short_reply(session, settings, llm, outcome, load_rules(), args.name))
    else:
        print(render_text(report))
    if args.live:
        from advantaalogix_agent.services.browser import PlaywrightFetcher
        from advantaalogix_agent.services.live_checks import live_sections
        live = settings.model_copy(update={"tracking_enabled": True, "icegate_enabled": True})
        print("\n" + "\n\n".join(live_sections(session, live, llm, PlaywrightFetcher(live), data)))
    if args.html:
        Path(args.html).write_text(render_html(report), encoding="utf-8")
        print(f"HTML written to {args.html}", file=sys.stderr)
    tokens = session.execute(select(func.sum(AgentExecution.input_tokens), func.sum(AgentExecution.output_tokens))).one()
    print(f"Claude calls: {session.scalar(select(func.count()).select_from(AgentExecution))}, "
          f"input tokens {tokens[0]}, output tokens {tokens[1]}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
