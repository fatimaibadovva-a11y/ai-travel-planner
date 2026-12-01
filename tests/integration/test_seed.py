import shutil
import sqlite3
from pathlib import Path

import pytest
from scripts.seed_db import main as seed_db_main

from travel_planner.db.osm_import import read_csv
from travel_planner.db.repositories import CityRepository, PlaceRepository
from travel_planner.db.seed import SeedError, reset_seed_tables, seed_database, write_price_template

SEED_FIXTURES = Path(__file__).parents[1] / "fixtures" / "seed"


def test_seed_loads_valid_rows_and_reports_skipped_ones(db: sqlite3.Connection) -> None:
    report = seed_database(db, SEED_FIXTURES)

    assert report.loaded == {
        "currencies": 2,
        "countries": 2,
        "categories": 4,
        "cities": 2,
        "city_aliases": 5,  # canonical names + 3 aliases
        "places": 2,
        "price_estimates": 1,
    }
    skipped = "\n".join(report.skipped)
    assert "place_id=3 'Alpha Viewpoint': no price yet" in skipped
    assert "place_id=4 'Broken Place': location.lat" in skipped
    assert "city 1 meal/budget: no amounts yet" in skipped
    assert "city 2 meal/budget" in skipped and "amount_min <= amount_expected" in skipped


def test_seeded_data_is_usable_through_repositories(db: sqlite3.Connection) -> None:
    seed_database(db, SEED_FIXTURES)

    assert [c.name for c in CityRepository(db).find_by_name("alfaa")] == ["Alpha"]
    park = PlaceRepository(db).get(2)
    assert park is not None and park.estimated_price_max == 0
    assert "OpenStreetMap fee=no" in park.source


def test_seeding_twice_requires_reset(db: sqlite3.Connection) -> None:
    seed_database(db, SEED_FIXTURES)
    with pytest.raises(SeedError, match="--reset"):
        seed_database(db, SEED_FIXTURES)

    reset_seed_tables(db)
    assert seed_database(db, SEED_FIXTURES).loaded["places"] == 2


def test_invalid_reference_data_writes_nothing(db: sqlite3.Connection, tmp_path: Path) -> None:
    seed_dir = tmp_path / "seed"
    shutil.copytree(SEED_FIXTURES, seed_dir)
    cities = (seed_dir / "cities.csv").read_text(encoding="utf-8")
    (seed_dir / "cities.csv").write_text(cities.replace("Asia/Tbilisi", "Asia/Nowhere"), "utf-8")

    with pytest.raises(SeedError, match="invalid reference data"):
        seed_database(db, seed_dir)
    assert db.execute("SELECT count(*) FROM currencies").fetchone()[0] == 0


def test_price_template_adds_missing_rows_and_keeps_filled_ones(tmp_path: Path) -> None:
    seed_dir = tmp_path / "seed"
    shutil.copytree(SEED_FIXTURES, seed_dir)

    added = write_price_template(seed_dir)

    rows = read_csv(seed_dir / "price_estimates.csv")
    assert added == 2 * 4 * 3 - 3  # cities x kinds x tiers, minus the 3 existing rows
    assert len(rows) == 24
    lodging = next(r for r in rows if r["city_id"] == "1" and r["kind"] == "accommodation"
                   and r["tier"] == "budget")  # fmt: skip
    assert (lodging["amount_expected"], lodging["source"]) == ("40", "test fixture")
    assert {r["currency"] for r in rows if r["city_id"] == "2"} == {"GEL"}
    assert write_price_template(seed_dir) == 0


def test_seed_db_script(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db_path = tmp_path / "app.db"
    args = ["--db", str(db_path), "--seed-dir", str(SEED_FIXTURES)]

    assert seed_db_main(args) == 0
    output = capsys.readouterr().out
    assert "places           2" in output and "skipped 4 rows" in output

    assert seed_db_main(args) == 1  # already seeded
    assert "--reset" in capsys.readouterr().err

    assert seed_db_main([*args, "--reset", "--strict"]) == 1  # strict fails on skipped rows
