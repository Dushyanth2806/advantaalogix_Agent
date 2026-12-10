"""Is the agent healthy?  python scripts/health_check.py        (exit code 0 healthy, 1 not healthy)
  python scripts/health_check.py --alive   only 'has the loop run recently' (used by the container health check)"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from advantaalogix_agent.core.settings import get_settings  # noqa: E402
from advantaalogix_agent.models.base import make_engine, make_session_factory  # noqa: E402
from advantaalogix_agent.services.health import check_health, is_alive, render  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--alive", action="store_true")
    args = ap.parse_args(argv)
    settings = get_settings()
    if args.alive:
        return 0 if is_alive(settings) else 1
    items = check_health(settings, make_session_factory(make_engine(settings.database_url)))
    print(render(items))
    return 0 if all(i.ok for i in items) else 1


if __name__ == "__main__":
    raise SystemExit(main())
