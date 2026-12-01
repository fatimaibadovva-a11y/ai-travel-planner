"""Apply migrations and load data/seed/ into the database. Safe to run more than once.

Usage:
    python scripts/seed_db.py
    python scripts/seed_db.py --db path.db --seed-dir data/seed
"""

import argparse
import sqlite3
import sys
from pathlib import Path

from travel_planner.config import load_settings
from travel_planner.db.connection import connect
from travel_planner.db.migrate import MigrationError, apply_migrations
from travel_planner.db.seed import SeedError, seed_database


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Load seed data into the database.")
    parser.add_argument("--db", type=Path, help="database file (default: DATABASE_PATH)")
    parser.add_argument("--seed-dir", type=Path, default=Path("data/seed"))
    args = parser.parse_args(argv)

    db_path: Path = args.db or load_settings().database_path
    conn = connect(db_path)
    try:
        apply_migrations(conn)
        report = seed_database(conn, args.seed_dir)
    except (MigrationError, SeedError, sqlite3.IntegrityError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()

    print(f"{db_path}: seeded")
    for table, count in report.inserted.items():
        print(f"  {table:<11} +{count}")
    if report.skipped_duplicates:
        print(f"  skipped {len(report.skipped_duplicates)} places already in the database")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
