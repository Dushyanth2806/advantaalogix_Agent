# Running the agent

## Start
- Test on saved mail: `python scripts/process_mailbox.py --mock-dir tests/emls --dry-run`
- Real mailbox, nothing sent: `python scripts/process_mailbox.py --dry-run`
- Live, every 15 seconds: `python scripts/process_mailbox.py --loop 15` (first live test: only the owner's address in ALLOWED_SENDERS).
- Container: `docker compose up -d` (volume `agent-data` holds the database, saved emails and backups).
- Only one agent can run per data folder; a second one prints "NOT STARTED" and exits with code 2.
- Stop: Ctrl+C or SIGTERM; the current cycle finishes first (`docker stop -t 60`).

## Health
`python scripts/health_check.py` prints OK/FAIL per item and exits 0 only when everything is healthy: loop heartbeat recent, recent cycles not failing, data folder writable with free space, database reachable, Claude key set, Gmail token set, Tesseract found, allowed senders configured. `--alive` checks only the loop and the data folder (used by the container health check). Settings: HEALTH_MAX_AGE_SECONDS, MIN_FREE_DISK_MB.

## Alerts
A cycle that raises, or in which every email failed, is a bad cycle. After ALERT_AFTER_FAILURES in a row the agent emails ALERT_ADDRESS (which must also be in ALLOWED_SENDERS, because every message goes through the one send function) at most once per ALERT_COOLDOWN_HOURS. The alert has counts and an error type, never email content. Nothing is lost: unprocessed emails stay in the mailbox and are retried next cycle. An email that fails is marked FAILED and its sender is told.

## Backups
`python scripts/backup.py` writes a checked copy of the database to data/backups; `--with-files` adds a zip of the saved emails and attachments. The newest BACKUP_KEEP are kept. Schedule it (cron, Task Scheduler or a container job) daily; copy the folder somewhere off the machine. Backups contain customer data: keep them private.
Restore (SQLite): stop the agent, copy the chosen `agent-*.db` over `data/agent.db`, start the agent. Restore (PostgreSQL): `pg_restore --clean --dbname <url> <file>`.

## PostgreSQL
Set `DATABASE_URL=postgresql+psycopg://user:password@host:5432/agent`. The tables are created on start. Every table definition compiles for PostgreSQL (tested); a live PostgreSQL server has NOT been tested yet. SQLite stays the default and is fine for one agent.

## MongoDB Atlas as the database
1. In Atlas: create a database user (Database Access), allow this computer's IP address (Network Access), then Connect > Drivers and copy the `mongodb+srv://...` string.
2. Put it in `.env`: `MONGODB_URI=mongodb+srv://USER:PASSWORD@CLUSTER.mongodb.net/` and optionally `MONGODB_DATABASE=advantaalogix_agent`. Never share it in chat or commit it.
3. Stop the agent, then copy the existing data once: `.\.venv\Scripts\python.exe scripts\migrate_to_mongodb.py` (it refuses to overwrite data already in MongoDB; `--check` only compares row counts).
4. Start the agent as usual. It prints how many records it loaded from MongoDB. The file `data\mongo_cache.db` is a disposable working copy and can be deleted at any time.
Raw emails and attachments are still files under `data\incoming`; only their paths are in MongoDB.
