"""Back up the database (and optionally the saved emails and attachments).
  python scripts/backup.py                 database only
  python scripts/backup.py --with-files    database and a zip of data/ (emails, attachments)
Backups go to data/backups/ (newest BACKUP_KEEP kept). They hold customer data: keep them private.
Restore (SQLite): stop the agent, copy the chosen backup over data/agent.db, start the agent.
Restore (PostgreSQL): pg_restore --clean --dbname <url> <file>."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from advantaalogix_agent.core.settings import get_settings  # noqa: E402
from advantaalogix_agent.services.backup import BackupError, run_backup  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--with-files", action="store_true")
    args = ap.parse_args(argv)
    try:
        for p in run_backup(get_settings(), args.with_files):
            print(f"written: {p} ({p.stat().st_size} bytes)")
    except BackupError as exc:
        print(f"BACKUP FAILED: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
