"""Compare the main Claude model with a cheaper one on YOUR saved emails, before the cheaper one is switched on.

  python scripts/compare_models.py                                  # PLAN only: what would run and how many calls (no tokens used)
  python scripts/compare_models.py --run                            # run classification on the 5 newest saved emails
  python scripts/compare_models.py --run --emails data/incoming/<id> data/incoming/<id2>
  python scripts/compare_models.py --run --hsn --max-codes 5         # also HSN: opens the ICEGATE page (needs the browser set up)
  python scripts/compare_models.py --run --extraction                # also document extraction (the expensive one)
  python scripts/compare_models.py --run --model claude-haiku-5-5

It runs the SAME inputs through both models and lists every difference. Nothing is saved, no mail is sent, MongoDB is not touched.
Every call uses tokens on the Anthropic key, so without --run it only prints the plan."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from advantaalogix_agent.core.llm import AnthropicLLM  # noqa: E402
from advantaalogix_agent.core.settings import get_settings  # noqa: E402
from advantaalogix_agent.documents.reader import read_document  # noqa: E402
from advantaalogix_agent.gmail.mock_gateway import MockGateway  # noqa: E402
from advantaalogix_agent.gmail.parser import parse_email  # noqa: E402
from advantaalogix_agent.services.model_compare import Report, compare_classification, compare_extraction, compare_hsn, render  # noqa: E402


def saved_emails(args) -> list[Path]:
    if args.emails:
        return [Path(p) for p in args.emails]
    folders = [p for p in Path("data/incoming").glob("*") if (p / "message.eml").exists()]
    return sorted(folders, key=lambda p: (p / "message.eml").stat().st_mtime, reverse=True)[: args.limit]


def load(folder: Path, settings):
    gw = MockGateway(folder)
    raw = gw.fetch_raw("message")
    parsed = parse_email(raw, settings.trusted_auth_server) if hasattr(settings, "trusted_auth_server") else parse_email(raw)
    files = sorted(p for p in folder.iterdir() if p.is_file() and p.name != "message.eml")
    docs = [read_document(p, settings, p.name.split("_", 1)[-1] if p.name[:2].isdigit() else p.name) for p in files]
    return parsed, docs


def hsn_inputs(args, settings, folders):
    """(code, description) pairs from documents already read and stored (no new tokens), with the live ICEGATE page text."""
    import sqlite3
    from advantaalogix_agent.services.docdata import DocData
    from advantaalogix_agent.services.hsn_check import ICEGATE_URL, collect_lines
    con = sqlite3.connect(args.db)
    data = [DocData.from_json(r[0]) for r in con.execute("select payload from extraction_cache order by id desc limit 40")]
    pairs: dict[str, list[str]] = {}
    for ln in collect_lines(data):
        if ln.hsn and ln.description:
            pairs.setdefault(ln.hsn.replace(".", "").replace(" ", ""), [])
            if ln.description not in pairs[ln.hsn.replace(".", "").replace(" ", "")]:
                pairs[ln.hsn.replace(".", "").replace(" ", "")].append(ln.description)
    return list(pairs.items())[: args.max_codes], ICEGATE_URL


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--emails", nargs="*")
    ap.add_argument("--limit", type=int, default=5)
    ap.add_argument("--model", default="claude-haiku-5-5")
    ap.add_argument("--hsn", action="store_true")
    ap.add_argument("--max-codes", type=int, default=5)
    ap.add_argument("--extraction", action="store_true")
    ap.add_argument("--db", default="data/agent.db", help="where already-read documents are taken from for the HSN comparison")
    ap.add_argument("--run", action="store_true", help="really call the models (uses tokens)")
    args = ap.parse_args(argv)

    base = get_settings()
    settings_a = base.model_copy(update={"anthropic_model_small": ""})                          # the main model for everything
    settings_b = base.model_copy(update={"anthropic_model": args.model, "anthropic_model_small": ""})
    folders = saved_emails(args)
    calls = 2 * len(folders)
    if args.extraction:
        calls += 2 * sum(max(len([f for f in p.iterdir() if f.is_file()]) - 1, 0) for p in folders)
    print(f"main model: {base.anthropic_model}    tested model: {args.model}")
    print(f"emails: {len(folders)}  -> classification calls: {2 * len(folders)}" + (f", extraction calls: {calls - 2 * len(folders)}" if args.extraction else ""))
    if args.hsn:
        print(f"HSN: up to {args.max_codes} code(s): 2 page readings + 2 judgements per description for each (and a live ICEGATE page open)")
    if not args.run:
        print("\nPLAN ONLY: nothing was called. Add --run to run it (this uses tokens on the Anthropic key).")
        return 0

    llm_a, llm_b = AnthropicLLM(settings_a), AnthropicLLM(settings_b)
    report = Report()
    for folder in folders:
        parsed, docs = load(folder, settings_a)
        compare_classification(llm_a, llm_b, settings_a, settings_b, parsed, docs, f"email {folder.name}", report)
        if args.extraction:
            for d in docs:
                compare_extraction(llm_a, llm_b, settings_a, settings_b, d, None, f"{folder.name}/{d.filename}", report)
    if args.hsn:
        from advantaalogix_agent.services.browser import OK, PlaywrightFetcher
        pairs, url = hsn_inputs(args, settings_a, folders)
        fetcher = PlaywrightFetcher(settings_a.model_copy(update={"icegate_enabled": True}))
        for code, descriptions in pairs:
            page = fetcher.lookup(url, code)
            if page.outcome != OK:
                report.errors.append(f"ICEGATE page for {code} could not be read ({page.reason})")
                continue
            compare_hsn(llm_a, llm_b, settings_a, settings_b, code, page.text, descriptions[:3], report)
    print()
    print("\n".join(render(report)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
