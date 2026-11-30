"""A small migration runner for numbered SQL files (``0001_init.sql``, ``0002_...sql``).

Each migration runs in its own transaction together with its ``schema_migrations`` row,
so a failing migration leaves no partial changes. Running again applies only new files.
"""

import re
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_FILENAME = re.compile(r"^(?P<version>\d{4})_(?P<name>[a-z0-9_]+)\.sql$")

_CREATE_BOOKKEEPING = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version     INTEGER PRIMARY KEY CHECK (version >= 1),
    name        TEXT    NOT NULL,
    applied_at  TEXT    NOT NULL
) STRICT;
"""


class MigrationError(RuntimeError):
    """The migration files are inconsistent, or one of them failed to apply."""


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    path: Path


def discover_migrations(directory: Path = MIGRATIONS_DIR) -> list[Migration]:
    """Return migrations sorted by version. Versions must be 1, 2, 3, ... without gaps."""
    migrations: list[Migration] = []
    for path in sorted(directory.glob("*.sql")):
        match = _FILENAME.match(path.name)
        if match is None:
            raise MigrationError(
                f"'{path.name}' is not a valid migration name; use NNNN_lowercase_name.sql"
            )
        migrations.append(Migration(int(match["version"]), match["name"], path))

    versions = [m.version for m in migrations]
    expected = list(range(1, len(migrations) + 1))
    if versions != expected:
        raise MigrationError(f"migration versions must be {expected}, found {versions}")
    return migrations


def applied_versions(conn: sqlite3.Connection) -> set[int]:
    conn.executescript(_CREATE_BOOKKEEPING)
    return {row[0] for row in conn.execute("SELECT version FROM schema_migrations")}


def apply_migrations(conn: sqlite3.Connection, directory: Path = MIGRATIONS_DIR) -> list[int]:
    """Apply all pending migrations in order and return the versions that were applied."""
    done = applied_versions(conn)
    applied: list[int] = []
    for migration in discover_migrations(directory):
        if migration.version in done:
            continue
        _apply_one(conn, migration)
        applied.append(migration.version)
    return applied


def _apply_one(conn: sqlite3.Connection, migration: Migration) -> None:
    sql = migration.path.read_text(encoding="utf-8")
    try:
        # executescript() commits any open transaction first, then runs the script.
        # The script starts with BEGIN, so the migration and its bookkeeping row
        # share one transaction.
        conn.executescript("BEGIN;\n" + sql)
        conn.execute(
            "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
            (migration.version, migration.name, _utc_now()),
        )
        conn.commit()
    except sqlite3.Error as exc:
        conn.rollback()
        raise MigrationError(
            f"migration {migration.version:04d}_{migration.name} failed and was rolled back: {exc}"
        ) from exc


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
