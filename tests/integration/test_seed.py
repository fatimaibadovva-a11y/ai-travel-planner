import json
import shutil
import sqlite3
from collections import Counter
from pathlib import Path

import pytest

from travel_planner.db.repositories import CityRepository, PlaceRepository
from travel_planner.db.seed import SeedError, seed_database

SEED_DIR = Path(__file__).parents[2] / "data" / "seed"


PLACES = json.loads((SEED_DIR / "places.json").read_text(encoding="utf-8"))
MINIMUM = {"hotel": 2, "restaurant": 3, "attraction": 4}


def test_every_city_has_enough_places_inside_its_bbox(db: sqlite3.Connection) -> None:
    report = seed_database(db, SEED_DIR)

    assert report.inserted["places"] == len(PLACES)
    ids = [row[0] for row in db.execute("SELECT place_id FROM places")]
    places = list(PlaceRepository(db).get_many(ids).values())
    cities = {c.city_id: c for c in CityRepository(db).list_all()}
    outside = [p.name for p in places if not cities[p.city_id].bbox.contains(p.location)]
    assert outside == []
    counts = Counter((p.city_id, p.category) for p in places)
    for city_id in {p.city_id for p in places}:
        for category, minimum in MINIMUM.items():
            assert counts[city_id, category] >= minimum, (cities[city_id].name, category)
    osm_objects = [(p.osm_type, p.osm_id) for p in places if p.osm_id is not None]
    assert len(osm_objects) == len(set(osm_objects))
    # The three demo cities keep their 54 places, with the same place_ids 1-54.
    assert [p.city_id for p in sorted(places, key=lambda p: p.place_id)][:54] == (
        [1] * 18 + [2] * 18 + [3] * 18
    )
    assert "Qəbələ Vadisi Restoran" in {p.name for p in places}  # Azerbaijani letters survive
    assert all(p.name_az for p in places)  # every place has an Azerbaijani name
    by_name = {p.name: p.name_az for p in places}
    assert by_name["Palace of the Shirvanshahs"] == "Şirvanşahlar Sarayı"  # overridden
    assert by_name["Three Saints Church in Sheki Fortress"] == "Üç Müqəddəs Kilsə"  # overridden
    assert by_name["Maiden Tower"] == "Qız Qalası"  # straight from OSM name:az


def test_seeding_again_skips_duplicates(db: sqlite3.Connection) -> None:
    seed_database(db, SEED_DIR)
    report = seed_database(db, SEED_DIR)

    assert set(report.inserted.values()) == {0}
    assert len(report.skipped_duplicates) == len(PLACES)
    assert db.execute("SELECT count(*) FROM places").fetchone()[0] == len(PLACES)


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


def test_override_for_unknown_place_is_reported_and_nothing_is_written(
    db: sqlite3.Connection, tmp_path: Path
) -> None:
    seed_dir = tmp_path / "seed"
    shutil.copytree(SEED_DIR, seed_dir)
    overrides = [{"city_id": 1, "name": "No Such Place", "name_az": "Yox", "reason": "test"}]
    (seed_dir / "name_az_overrides.json").write_text(json.dumps(overrides), encoding="utf-8")

    with pytest.raises(SeedError, match="No Such Place"):
        seed_database(db, seed_dir)
    assert db.execute("SELECT count(*) FROM places").fetchone()[0] == 0


@pytest.mark.parametrize(
    ("typed", "name"),
    [
        ("Gəncə", "Ganja"),
        ("Ganja", "Ganja"),
        ("Şamaxı", "Shamakhi"),
        ("ŞAMAXI", "Shamakhi"),  # capital I folds to i
        ("Shamakhi", "Shamakhi"),
        ("Quba", "Quba"),
        ("Guba", "Quba"),
        ("Lənkəran", "Lankaran"),
        ("Lankaran", "Lankaran"),
        ("Şuşa", "Shusha"),
        ("Shusha", "Shusha"),
        ("Qusar", "Qusar"),
        ("Gusar", "Qusar"),
        ("Zaqatala", "Zaqatala"),
        ("Zagatala", "Zaqatala"),
        ("Sumqayıt", "Sumgait"),
        ("Mingəçevir", "Mingachevir"),
        ("Goygol", "Goygol"),
        ("Masallı", "Masally"),
        ("İsmayıllı", "Ismayilli"),
        ("ismayıllı", "Ismayilli"),
        ("Ismayilli", "Ismayilli"),
        ("Naxçıvan", "Nakhchivan"),
        ("NAXÇIVAN", "Nakhchivan"),
        ("Nakhchivan", "Nakhchivan"),
    ],
)
def test_added_cities_are_found_by_their_az_and_en_names(
    db: sqlite3.Connection, typed: str, name: str
) -> None:
    seed_database(db, SEED_DIR)

    assert [c.name for c in CityRepository(db).find_by_name(typed)] == [name]
