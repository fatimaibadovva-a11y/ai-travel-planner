"""Create the database (if needed) and apply all pending migrations.

Usage:
    python scripts/init_db.py              # uses DATABASE_PATH from .env / environment
    python scripts/init_db.py --db path.db
"""

import argparse
import sys
from pathlib import Path

from travel_planner.config import load_settings
from travel_planner.db.connection import connect
from travel_planner.db.migrate import MigrationError, applied_versions, apply_migrations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Apply database migrations.")
    parser.add_argument("--db", type=Path, help="database file (default: DATABASE_PATH)")
    args = parser.parse_args(argv)

    db_path: Path = args.db or load_settings().database_path
    conn = connect(db_path)
    try:
        applied = apply_migrations(conn)
        current = max(applied_versions(conn), default=0)
    except MigrationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()

    if applied:
        print(f"{db_path}: applied migrations {', '.join(f'{v:04d}' for v in applied)}")
    else:
        print(f"{db_path}: already up to date")
    print(f"schema version: {current:04d}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
