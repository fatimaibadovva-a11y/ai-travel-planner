import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from travel_planner.db.connection import connect
from travel_planner.db.migrate import apply_migrations


@pytest.fixture
def db(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    """A fresh, fully migrated database file in a temporary directory."""
    conn = connect(tmp_path / "test.db")
    apply_migrations(conn)
    yield conn
    conn.close()
