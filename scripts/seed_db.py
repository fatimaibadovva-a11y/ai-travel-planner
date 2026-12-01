"""Load data/seed/*.csv into the database (migrations are applied first).

Usage:
    python scripts/seed_db.py              # fresh database
    python scripts/seed_db.py --reset      # replace existing seed data
    python scripts/seed_db.py --strict     # exit 1 if any row was skipped
"""

import argparse
import sqlite3
import sys
from pathlib import Path

from travel_planner.config import load_settings
from travel_planner.db.connection import connect
from travel_planner.db.migrate import MigrationError, apply_migrations
from travel_planner.db.seed import SeedError, reset_seed_tables, seed_database


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Load seed CSV files into the database.")
    parser.add_argument("--db", type=Path, help="database file (default: DATABASE_PATH)")
    parser.add_argument("--seed-dir", type=Path, default=Path("data/seed"))
    parser.add_argument("--reset", action="store_true", help="delete existing seed data first")
    parser.add_argument("--strict", action="store_true", help="fail if any row is skipped")
    args = parser.parse_args(argv)

    db_path: Path = args.db or load_settings().database_path
    conn = connect(db_path)
    try:
        apply_migrations(conn)
        if args.reset:
            reset_seed_tables(conn)
        report = seed_database(conn, args.seed_dir)
    except (MigrationError, SeedError, sqlite3.IntegrityError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()

    print(f"{db_path}: seeded")
    for table, count in report.loaded.items():
        print(f"  {table:<16} {count}")
    if report.skipped:
        print(f"\nskipped {len(report.skipped)} rows:")
        for reason in report.skipped:
            print(f"  - {reason}")
    return 1 if args.strict and report.skipped else 0


if __name__ == "__main__":
    raise SystemExit(main())
