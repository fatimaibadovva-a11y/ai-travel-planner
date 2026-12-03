"""Create and seed the database on the first start of a fresh machine (e.g. a cloud container)."""

import os
from pathlib import Path

from travel_planner.db.connection import connect
from travel_planner.db.migrate import apply_migrations
from travel_planner.db.seed import seed_database


def ensure_database(db_path: Path, seed_dir: Path) -> bool:
    """Migrate and seed ``db_path`` if the file does not exist. Returns True if it was created.

    The work happens in a temporary file that is renamed at the end, so an interrupted start never
    leaves a half-filled database behind. An existing database is not touched.
    """
    if db_path.exists():
        return False
    db_path.parent.mkdir(parents=True, exist_ok=True)
    building = db_path.with_name(f"{db_path.name}.{os.getpid()}.tmp")
    building.unlink(missing_ok=True)
    conn = connect(building)
    try:
        apply_migrations(conn)
        seed_database(conn, seed_dir)
    except BaseException:
        conn.close()
        building.unlink(missing_ok=True)
        raise
    conn.close()
    os.replace(building, db_path)
    return True
