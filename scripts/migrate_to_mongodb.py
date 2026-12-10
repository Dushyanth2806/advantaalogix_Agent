r"""One-time copy of the agent's existing local database into MongoDB Atlas.

  .\.venv\Scripts\python.exe scripts\migrate_to_mongodb.py            # copy (refuses if MongoDB already has data)
  .\.venv\Scripts\python.exe scripts\migrate_to_mongodb.py --check    # only compare row counts, change nothing
  .\.venv\Scripts\python.exe scripts\migrate_to_mongodb.py --replace  # overwrite what MongoDB holds with the local data

Needs MONGODB_URI (and optionally MONGODB_DATABASE) in .env. Stop the agent first. The local database file is NOT changed
or deleted. After a successful copy, start the agent normally: it now uses MongoDB.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sqlalchemy import func, select  # noqa: E402

from advantaalogix_agent.core.settings import get_settings  # noqa: E402
from advantaalogix_agent.models.base import Base, make_engine  # noqa: E402
from advantaalogix_agent.models.mongo_store import MongoStore  # noqa: E402


def local_counts(engine) -> dict[str, int]:
    from advantaalogix_agent.models import tables  # noqa: F401
    out = {}
    with engine.connect() as conn:
        for t in Base.metadata.sorted_tables:
            try:
                out[t.name] = conn.execute(select(func.count()).select_from(t)).scalar() or 0
            except Exception:
                out[t.name] = 0
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="only compare counts")
    ap.add_argument("--replace", action="store_true", help="overwrite existing MongoDB data")
    args = ap.parse_args()
    s = get_settings()
    uri = s.mongodb_uri.get_secret_value()
    if not uri:
        print("MONGODB_URI is empty. Put the Atlas connection string in .env first.")
        return 2
    try:
        store = MongoStore.connect(uri, s.mongodb_database)
    except Exception as exc:
        print(f"Could not reach MongoDB ({type(exc).__name__}). Check the connection string, the database user and Network Access in Atlas.")
        return 2
    engine = make_engine(s.database_url)
    here = local_counts(engine)
    if args.check:
        there = {t: store.db[t].count_documents({}) for t in here}
        bad = {t: (here[t], there[t]) for t in here if here[t] != there[t]}
        print(f"local rows: {sum(here.values())} | MongoDB documents: {sum(there.values())}")
        print("all tables match" if not bad else f"differences (local, mongodb): {bad}")
        return 0 if not bad else 1
    try:
        done = store.upload_from(engine, replace=args.replace)
    except RuntimeError as exc:
        print(str(exc))
        return 1
    there = {t: store.db[t].count_documents({}) for t in here}
    bad = {t: (here[t], there[t]) for t in here if here[t] != there[t]}
    print(f"copied {sum(done.values())} row(s) from {len(done)} table(s) into MongoDB database '{s.mongodb_database}'.")
    print("verified: every table has the same number of rows in MongoDB" if not bad else f"WARNING: counts differ (local, mongodb): {bad}")
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
