"""Token use of the Claude calls (counts only, no content). Reads MongoDB when MONGODB_URI is set (that is where the agent
records its calls then), otherwise the local database.

  python scripts/token_report.py                       all time, by purpose and model
  python scripts/token_report.py --since 2026-12-11    only calls from that date on
  python scripts/token_report.py --per-email           the most expensive emails (by internal email id)
  python scripts/token_report.py --db path/to/other.db a local database file (for example from a dry run)
"""
import argparse
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
ap = argparse.ArgumentParser()
ap.add_argument("--db", default="")
ap.add_argument("--since", default="")
ap.add_argument("--per-email", action="store_true")
a = ap.parse_args()


def load():
    if not a.db:
        from advantaalogix_agent.core.settings import get_settings
        s = get_settings()
        uri = s.mongodb_uri.get_secret_value()
        if uri:
            import pymongo
            coll = pymongo.MongoClient(uri, serverSelectionTimeoutMS=8000)[s.mongodb_database]["agent_execution"]
            return [{"ts": str(d.get("ts", "")), "purpose": d.get("purpose"), "model": d.get("model"), "i": d.get("input_tokens") or 0,
                     "o": d.get("output_tokens") or 0, "c": d.get("cache_read_tokens") or 0, "email": d.get("email_id")} for d in coll.find()]
    path = a.db or str(Path(__file__).resolve().parents[1] / "data" / "agent.db")
    con = sqlite3.connect(path)
    cols = [r[1] for r in con.execute("pragma table_info(agent_execution)")]
    email = "email_id" if "email_id" in cols else "null"
    return [{"ts": r[0], "purpose": r[1], "model": r[2], "i": r[3] or 0, "o": r[4] or 0, "c": r[5] or 0, "email": r[6]}
            for r in con.execute(f"select ts, purpose, model, input_tokens, output_tokens, coalesce(cache_read_tokens,0), {email} from agent_execution")]


rows = [r for r in load() if not a.since or r["ts"] >= a.since]
n = lambda x: f"{x:,}"
print(f"calls {len(rows)}  input {n(sum(r['i'] for r in rows))}  output {n(sum(r['o'] for r in rows))}  read from cache {n(sum(r['c'] for r in rows))}")


def table(title, key):
    agg = defaultdict(lambda: [0, 0, 0])
    for r in rows:
        x = agg[key(r)]
        x[0] += 1; x[1] += r["i"]; x[2] += r["o"]
    print(f"\n{title} (calls, input, output):")
    for k, v in sorted(agg.items(), key=lambda kv: -(kv[1][1] + kv[1][2]))[:25]:
        print(f"  {str(k):<28}{v[0]:>5}{n(v[1]):>12}{n(v[2]):>10}")


table("by purpose", lambda r: r["purpose"])
table("by model", lambda r: r["model"])
if a.per_email:
    rows = [r for r in rows if r["email"] is not None]
    table("by email id (calls made while that email was processed)", lambda r: r["email"])
