"""SQLite connections with the settings every part of the app relies on."""

import sqlite3
from pathlib import Path

IN_MEMORY = ":memory:"
BUSY_TIMEOUT_MS = 5000


def connect(path: str | Path) -> sqlite3.Connection:
    """Open a SQLite connection.

    - ``PRAGMA foreign_keys = ON``: SQLite only enforces foreign keys when this is set
      on each connection.
    - Rows are ``sqlite3.Row``, so columns can be read by name.
    - File databases use WAL journaling (readers do not block the writer) and a busy timeout.

    The caller controls transactions: ``with conn:`` commits on success, rolls back on error.
    """
    is_memory = str(path) == IN_MEMORY
    if not is_memory:
        Path(path).parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")  # constant, not user input
    if not is_memory:
        conn.execute("PRAGMA journal_mode = WAL")
    return conn
