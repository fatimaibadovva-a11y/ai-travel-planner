import sqlite3
from pathlib import Path

import pytest
from scripts.init_db import main as init_db_main

from travel_planner.db.connection import connect
from travel_planner.db.migrate import (
    MigrationError,
    applied_versions,
    apply_migrations,
    discover_migrations,
)


def write(directory: Path, name: str, sql: str) -> None:
    (directory / name).write_text(sql, encoding="utf-8")


def test_connect_enables_foreign_keys_and_wal(tmp_path: Path) -> None:
    conn = connect(tmp_path / "nested" / "app.db")
    try:
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert (tmp_path / "nested" / "app.db").exists()
    finally:
        conn.close()


def test_fresh_database_gets_all_migrations(tmp_path: Path) -> None:
    conn = connect(tmp_path / "app.db")
    try:
        assert apply_migrations(conn) == [m.version for m in discover_migrations()]
        assert conn.execute("SELECT name FROM schema_migrations").fetchall()[0][0] == "init"
    finally:
        conn.close()


def test_running_twice_applies_nothing_the_second_time(tmp_path: Path) -> None:
    conn = connect(tmp_path / "app.db")
    try:
        apply_migrations(conn)
        assert apply_migrations(conn) == []
    finally:
        conn.close()


def test_failing_migration_is_rolled_back(tmp_path: Path) -> None:
    write(tmp_path, "0001_ok.sql", "CREATE TABLE a (id INTEGER PRIMARY KEY) STRICT;")
    write(
        tmp_path,
        "0002_broken.sql",
        "CREATE TABLE b (id INTEGER PRIMARY KEY) STRICT;\nTHIS IS NOT SQL;",
    )
    conn = connect(tmp_path / "app.db")
    try:
        with pytest.raises(MigrationError, match="0002_broken failed and was rolled back"):
            apply_migrations(conn, tmp_path)

        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master")}
        assert "a" in tables
        assert "b" not in tables  # the first statement of the failed migration was undone
        assert applied_versions(conn) == {1}
    finally:
        conn.close()


def test_new_migration_is_applied_after_existing_ones(tmp_path: Path) -> None:
    write(tmp_path, "0001_first.sql", "CREATE TABLE a (id INTEGER PRIMARY KEY) STRICT;")
    conn = connect(tmp_path / "app.db")
    try:
        assert apply_migrations(conn, tmp_path) == [1]
        write(tmp_path, "0002_second.sql", "ALTER TABLE a ADD COLUMN note TEXT;")
        assert apply_migrations(conn, tmp_path) == [2]
    finally:
        conn.close()


@pytest.mark.parametrize(
    ("names", "message"),
    [
        (["0001_a.sql", "0003_c.sql"], "must be"),
        (["0002_b.sql"], "must be"),
        (["1_a.sql"], "not a valid migration name"),
        (["0001_Bad-Name.sql"], "not a valid migration name"),
    ],
)
def test_inconsistent_migration_files_are_rejected(
    tmp_path: Path, names: list[str], message: str
) -> None:
    for name in names:
        write(tmp_path, name, "SELECT 1;")
    with pytest.raises(MigrationError, match=message):
        discover_migrations(tmp_path)


def test_init_db_script_creates_and_reports(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db_path = tmp_path / "data" / "app.db"

    assert init_db_main(["--db", str(db_path)]) == 0
    assert "applied migrations 0001" in capsys.readouterr().out

    assert init_db_main(["--db", str(db_path)]) == 0
    assert "already up to date" in capsys.readouterr().out

    conn = sqlite3.connect(db_path)
    try:
        assert conn.execute("SELECT count(*) FROM schema_migrations").fetchone()[0] >= 1
    finally:
        conn.close()
