"""Print table names and row counts (no content). Usage: python scripts/inspect_database.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from sqlalchemy import func, select  # noqa: E402

from advantaalogix_agent.core.settings import get_settings  # noqa: E402
from advantaalogix_agent.models.base import Base, create_all, make_engine  # noqa: E402


def main() -> None:
    engine = make_engine(get_settings().database_url)
    create_all(engine)
    with engine.connect() as conn:
        for table in Base.metadata.sorted_tables:
            count = conn.execute(select(func.count()).select_from(table)).scalar()
            print(f"{table.name:20} {count}")


if __name__ == "__main__":
    main()
