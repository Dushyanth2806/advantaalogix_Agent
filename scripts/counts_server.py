r"""Live mail counts over Socket.IO: how many mails each person sent to the agent and received from it.

  .\.venv\Scripts\python.exe scripts\counts_server.py

Needs COUNTS_SOCKET_TOKEN in .env (a long random text). Listens on 127.0.0.1:8765 unless COUNTS_SOCKET_HOST / _PORT say
otherwise. Reads the agent's database only; run it next to the agent (scripts\process_mailbox.py), it does not need it
to be restarted. Try it with scripts\counts_client.py.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from aiohttp import web  # noqa: E402

from advantaalogix_agent.core.exceptions import ConfigError  # noqa: E402
from advantaalogix_agent.core.settings import get_settings  # noqa: E402
from advantaalogix_agent.models.base import make_engine, make_session_factory  # noqa: E402
from advantaalogix_agent.services.counts_server import build_feed  # noqa: E402


def main() -> int:
    settings = get_settings()
    try:
        if settings.mongodb_uri.get_secret_value():            # MongoDB is the database: read it into a private local copy
            from advantaalogix_agent.models.mongo_store import MongoStore
            store = MongoStore.connect(settings.mongodb_uri.get_secret_value(), settings.mongodb_database)
            cache = settings.data_dir / "mongo_cache_counts.db"
            for suffix in ("", "-wal", "-shm"):
                (cache.parent / (cache.name + suffix)).unlink(missing_ok=True)
            engine = make_engine(f"sqlite:///{cache.as_posix()}")
            store.rebuild(engine)
            feed = build_feed(settings, make_session_factory(engine), store, engine)
        else:
            feed = build_feed(settings, make_session_factory(make_engine(settings.database_url)))
    except ConfigError as exc:
        print(f"NOT STARTED: {exc}")
        return 2
    if settings.counts_socket_host not in ("127.0.0.1", "localhost", "::1"):
        print(f"NOTE: listening on {settings.counts_socket_host}: anyone on that network who has the token can read the counts.")
    print(f"counts feed on http://{settings.counts_socket_host}:{settings.counts_socket_port} (Socket.IO). Ctrl+C to stop.")
    web.run_app(feed.app, host=settings.counts_socket_host, port=settings.counts_socket_port, print=None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
