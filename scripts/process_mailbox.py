"""Process the mailbox.

  python scripts/process_mailbox.py --mock-dir tests/emls --dry-run     # saved .eml files, nothing sent
  python scripts/process_mailbox.py --dry-run                           # real mailbox, nothing sent or labelled
  python scripts/process_mailbox.py --loop 15                           # live, every 15 seconds

--dry-run also uses a throw-away database and data folder, so a dry run never marks real mail as seen.
Testing order: mocks, then the real mailbox in --dry-run, then live with only the owner's address allowed.
"""
from __future__ import annotations

import argparse
import signal
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from sqlalchemy.pool import StaticPool  # noqa: E402

from advantaalogix_agent.core.exceptions import ClaudeAuthError  # noqa: E402
from advantaalogix_agent.core.llm import AnthropicLLM  # noqa: E402
from advantaalogix_agent.core.logger import get_logger  # noqa: E402
from advantaalogix_agent.core.settings import get_settings  # noqa: E402
from advantaalogix_agent.gmail.client import GmailClient  # noqa: E402
from advantaalogix_agent.gmail.mock_gateway import DryRunGateway, MockGateway  # noqa: E402
from advantaalogix_agent.models.base import create_all, make_engine, make_session_factory  # noqa: E402
from advantaalogix_agent.services.lock import AlreadyRunning, InstanceLock  # noqa: E402
from advantaalogix_agent.services.runner import serve  # noqa: E402


def build(args):
    settings = get_settings()
    if args.dry_run:
        settings = settings.model_copy(update={"data_dir": Path(tempfile.mkdtemp(prefix="al_dryrun_"))})
        engine = make_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    else:
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        if settings.mongodb_uri.get_secret_value():           # MongoDB is the database; the local file is a disposable working copy
            from advantaalogix_agent.models.mongo_store import MongoStore
            try:
                store = MongoStore.connect(settings.mongodb_uri.get_secret_value(), settings.mongodb_database)
            except Exception as exc:
                print(f"NOT STARTED: MongoDB could not be reached ({type(exc).__name__}). Check MONGODB_URI in .env, the database user and "
                      "password, and that this computer's IP address is allowed in Atlas (Network Access). Nothing was read or sent.")
                raise SystemExit(2)
            cache = settings.data_dir / "mongo_cache.db"
            for suffix in ("", "-wal", "-shm"):
                (cache.parent / (cache.name + suffix)).unlink(missing_ok=True)
            engine = make_engine(f"sqlite:///{cache.as_posix()}")
            loaded = store.rebuild(engine)
            print(f"MongoDB '{settings.mongodb_database}': loaded {sum(loaded.values())} record(s) into the local working copy.")
        else:
            store = None
            engine = make_engine(settings.database_url)
    create_all(engine)
    factory = make_session_factory(engine)
    if not args.dry_run and settings.mongodb_uri.get_secret_value():
        store.attach(factory)                                  # every commit goes to MongoDB first
    inner = (MockGateway(Path(args.mock_dir), Path(args.outbox_dir) if args.outbox_dir else None)
             if args.mock_dir else GmailClient(settings))
    gateway = DryRunGateway(inner) if args.dry_run else inner
    return settings, factory, gateway


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--loop", type=int, metavar="SECONDS", help="repeat every N seconds (default: run once)")
    ap.add_argument("--dry-run", action="store_true", help="print replies, send and label nothing")
    ap.add_argument("--mock-dir", help="read saved .eml files from this folder instead of Gmail")
    ap.add_argument("--outbox-dir", help="(mock only) write outgoing mail here as .eml files")
    ap.add_argument("--no-claude", action="store_true", help="do not classify (no calls to the Claude API)")
    args = ap.parse_args(argv)

    settings, session_factory, gateway = build(args)
    log = get_logger("advantaalogix.process", settings.log_level)
    log.info("start: mode=%s dry_run=%s allowed_senders=%d", "mock" if args.mock_dir else "gmail",
             args.dry_run, len(settings.allowed_senders))
    if not settings.allowed_senders:
        print("WARNING: ALLOWED_SENDERS is empty, so every email will be ignored.")

    llm = None
    if not args.no_claude and settings.anthropic_api_key.get_secret_value():
        llm = AnthropicLLM(settings)
        try:                                      # a rejected key would fail every email and send each sender an error notice
            llm.check_key()
        except ClaudeAuthError as exc:
            print(f"NOT STARTED: {exc}.")
            print("Create a new key at console.anthropic.com (API keys), put it in .env as ANTHROPIC_API_KEY, and start the agent "
                  "again. Nothing was read from the mailbox and nothing was sent.")
            return 2
        log.info("classification on: model=%s effort=%s", settings.anthropic_model, settings.anthropic_effort)
    else:
        print("Claude classification is OFF (no API key, or --no-claude): accepted emails stay PARSED.")

    stop = {"now": False}

    def _stop(signum, frame):                    # finish the current cycle, then exit
        stop["now"] = True
        print("stop requested: finishing the current cycle")
    for name in ("SIGTERM", "SIGINT"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), _stop)

    try:
        with InstanceLock(settings.data_dir) as lock:
            return serve(session_factory, gateway, settings, llm, interval=args.loop, lock=lock,
                         should_stop=lambda: stop["now"])
    except AlreadyRunning as exc:
        print(f"NOT STARTED: {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
