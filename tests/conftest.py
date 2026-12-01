"""Shared test helpers."""

from pathlib import Path

import pytest

from travel_planner.db.connection import connect
from travel_planner.db.migrate import apply_migrations
from travel_planner.db.seed import seed_database

SEED_DIR = Path(__file__).parents[1] / "data" / "seed"
METEO = "https://meteo.test/v1"
OSRM = "https://osrm.test"


def use_seeded_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Seed a temp DB and point settings at it, a temp log dir and fake provider URLs."""
    db_path = tmp_path / "test.db"
    conn = connect(db_path)
    apply_migrations(conn)
    seed_database(conn, SEED_DIR)
    conn.close()
    monkeypatch.chdir(tmp_path)  # no real .env is loaded
    monkeypatch.setenv("DATABASE_PATH", str(db_path))
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("OPEN_METEO_BASE_URL", METEO)
    monkeypatch.setenv("OSRM_BASE_URL", OSRM)
    monkeypatch.setenv("HTTP_MAX_RETRIES", "0")
    return db_path
