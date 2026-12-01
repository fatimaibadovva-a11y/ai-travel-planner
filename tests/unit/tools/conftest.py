from pathlib import Path

import pytest

from travel_planner.db.connection import connect
from travel_planner.db.migrate import apply_migrations
from travel_planner.db.seed import seed_database

SEED_DIR = Path(__file__).parents[3] / "data" / "seed"
METEO = "https://meteo.test/v1"
OSRM = "https://osrm.test"


@pytest.fixture(autouse=True)
def tool_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Seeded temp DB, temp log dir, fake provider URLs and no HTTP retries for each test."""
    db_path = tmp_path / "test.db"
    conn = connect(db_path)
    apply_migrations(conn)
    seed_database(conn, SEED_DIR)
    conn.close()
    monkeypatch.setenv("DATABASE_PATH", str(db_path))
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("OPEN_METEO_BASE_URL", METEO)
    monkeypatch.setenv("OSRM_BASE_URL", OSRM)
    monkeypatch.setenv("HTTP_MAX_RETRIES", "0")
    return tmp_path
