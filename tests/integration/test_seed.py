import json
import shutil
import sqlite3
from pathlib import Path

import pytest

from travel_planner.db.repositories import CityRepository, PlaceRepository
from travel_planner.db.seed import SeedError, seed_database

SEED_DIR = Path(__file__).parents[2] / "data" / "seed"


def test_seed_loads_54_places_inside_their_city_bbox(db: sqlite3.Connection) -> None:
    report = seed_database(db, SEED_DIR)

    assert report.inserted["places"] == 54
    ids = [row[0] for row in db.execute("SELECT place_id FROM places")]
    places = PlaceRepository(db).get_many(ids).values()
    cities = {c.city_id: c for c in CityRepository(db).list_all()}
    outside = [p.name for p in places if not cities[p.city_id].bbox.contains(p.location)]
    assert outside == []
    names = {p.name for p in places}
    assert "Qəbələ Vadisi Restoran" in names  # Azerbaijani letters survive the round trip
    assert all(p.name_az for p in places)  # every place has an Azerbaijani name
    palace = next(p for p in places if p.name == "Palace of the Shirvanshahs")
    assert palace.name_az is not None and palace.name_az.startswith("Şirvanşahlar Sarayı")


def test_seeding_again_skips_duplicates(db: sqlite3.Connection) -> None:
    seed_database(db, SEED_DIR)
    report = seed_database(db, SEED_DIR)

    assert report.inserted["places"] == 0
    assert len(report.skipped_duplicates) == 54
    assert db.execute("SELECT count(*) FROM places").fetchone()[0] == 54


def test_invalid_place_is_reported_and_nothing_is_written(
    db: sqlite3.Connection, tmp_path: Path
) -> None:
    seed_dir = tmp_path / "seed"
    shutil.copytree(SEED_DIR, seed_dir)
    places = json.loads((seed_dir / "places.json").read_text(encoding="utf-8"))
    places[3]["lat"] = 95.0
    (seed_dir / "places.json").write_text(json.dumps(places), encoding="utf-8")

    with pytest.raises(SeedError, match=r"places\.json\[3\]\.lat"):
        seed_database(db, seed_dir)
    assert db.execute("SELECT count(*) FROM cities").fetchone()[0] == 0
