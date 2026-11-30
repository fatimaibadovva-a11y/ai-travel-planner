"""Integration tests for db/migrations/0001_init.sql on an in-memory SQLite database.

The migration runner arrives in T2.2; until then these tests apply the SQL file directly.
Values below are test fixtures, not seed data.
"""

import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import travel_planner.db

MIGRATION = Path(travel_planner.db.__file__).parent / "migrations" / "0001_init.sql"

EXPECTED_TABLES = {
    "schema_migrations",
    "currencies",
    "countries",
    "cities",
    "city_aliases",
    "place_categories",
    "places",
    "price_estimates",
    "trips",
    "itinerary_days",
    "itinerary_items",
    "routes_cache",
    "weather_snapshots",
    "fx_rates",
}


@pytest.fixture
def conn() -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(":memory:")
    connection.execute("PRAGMA foreign_keys = ON")
    connection.executescript(MIGRATION.read_text(encoding="utf-8"))
    connection.executescript(
        """
        INSERT INTO currencies (code, name, minor_unit) VALUES ('AZN', 'Azerbaijani manat', 2);
        INSERT INTO currencies (code, name, minor_unit) VALUES ('EUR', 'Euro', 2);
        INSERT INTO countries (code, name, default_currency) VALUES ('AZ', 'Azerbaijan', 'AZN');
        INSERT INTO cities (city_id, country_code, name, lat, lon, timezone,
                            bbox_min_lat, bbox_max_lat, bbox_min_lon, bbox_max_lon,
                            source, last_updated)
            VALUES (1, 'AZ', 'Testcity', 40.0, 49.0, 'Asia/Baku',
                    39.9, 40.1, 48.9, 49.1, 'test fixture', '2026-11-30');
        INSERT INTO place_categories (category, description) VALUES ('museum', 'Museums');
        """
    )
    yield connection
    connection.close()


def insert(conn: sqlite3.Connection, table: str, row: dict[str, Any]) -> None:
    columns = ", ".join(row)
    placeholders = ", ".join("?" for _ in row)
    conn.execute(f"INSERT INTO {table} ({columns}) VALUES ({placeholders})", tuple(row.values()))


def place_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "place_id": 1,
        "city_id": 1,
        "name": "Test Museum",
        "category": "museum",
        "lat": 40.0,
        "lon": 49.0,
        "indoor_outdoor": "indoor",
        "estimated_price_min": "5",
        "estimated_price_max": "10.50",
        "currency": "AZN",
        "estimated_visit_duration_min": 90,
        "source": "test fixture",
        "last_updated": "2026-11-30",
    }
    row.update(overrides)
    return row


def add_trip_with_day(conn: sqlite3.Connection) -> None:
    insert(
        conn,
        "trips",
        {
            "trip_id": "t1",
            "thread_id": "th1",
            "request_json": "{}",
            "language": "az",
            "budget_amount": "400",
            "budget_currency": "AZN",
            "status": "planned",
            "created_at": "2026-11-30T10:00:00Z",
            "updated_at": "2026-11-30T10:00:00Z",
        },
    )
    insert(
        conn,
        "itinerary_days",
        {"trip_id": "t1", "day_number": 1, "date": "2027-05-01", "city_id": 1},
    )


def item_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "trip_id": "t1",
        "day_number": 1,
        "position": 0,
        "kind": "activity",
        "title": "Visit",
        "place_id": 1,
        "start_time": "10:00:00",
        "end_time": "11:30:00",
    }
    row.update(overrides)
    return row


# --- structure -----------------------------------------------------------------------------------


def test_all_tables_exist_and_are_strict(conn: sqlite3.Connection) -> None:
    rows = conn.execute(
        "SELECT name, strict FROM pragma_table_list WHERE schema = 'main'"
    ).fetchall()
    tables = {name: strict for name, strict in rows if not name.startswith("sqlite_")}

    assert set(tables) == EXPECTED_TABLES
    assert all(tables.values()), "every table must be STRICT"


def test_places_has_city_category_index(conn: sqlite3.Connection) -> None:
    columns = [row[2] for row in conn.execute("PRAGMA index_info('idx_places_city_category')")]
    assert columns == ["city_id", "category"]


# --- valid data ----------------------------------------------------------------------------------


def test_valid_place_and_itinerary_are_accepted(conn: sqlite3.Connection) -> None:
    insert(conn, "places", place_row())
    add_trip_with_day(conn)
    insert(conn, "itinerary_items", item_row())
    insert(
        conn,
        "itinerary_items",
        item_row(
            position=1,
            kind="meal",
            title="Lunch",
            place_id=None,
            start_time="12:00:00",
            end_time="13:00:00",
        ),
    )
    assert conn.execute("SELECT count(*) FROM itinerary_items").fetchone() == (2,)


def test_valid_price_estimate_weather_fx_and_route_are_accepted(conn: sqlite3.Connection) -> None:
    insert(
        conn,
        "price_estimates",
        {
            "city_id": 1,
            "kind": "intercity_transport",
            "tier": "budget",
            "unit": "per_km",
            "amount_min": "0.05",
            "amount_expected": "0.08",
            "amount_max": "0.12",
            "currency": "AZN",
            "source": "test fixture",
            "last_updated": "2026-11-30",
        },
    )
    insert(
        conn,
        "weather_snapshots",
        {
            "city_id": 1,
            "forecast_date": "2027-05-01",
            "temp_max_c": 22.5,
            "temp_min_c": 14.0,
            "precipitation_probability_pct": 30,
            "precipitation_sum_mm": 1.2,
            "weather_code": 3,
            "source": "test fixture",
            "fetched_at": "2026-11-30T10:00:00Z",
        },
    )
    insert(
        conn,
        "fx_rates",
        {
            "base_currency": "EUR",
            "quote_currency": "AZN",
            "rate": "1.9",
            "source": "test fixture",
            "rate_timestamp": "2026-11-30T00:00:00Z",
            "fetched_at": "2026-11-30T10:00:00Z",
        },
    )
    insert(
        conn,
        "routes_cache",
        {
            "profile": "driving",
            "origin_lat": 40.0,
            "origin_lon": 49.0,
            "dest_lat": 40.05,
            "dest_lon": 49.05,
            "distance_m": 7400.0,
            "duration_s": 720.0,
            "source": "test fixture",
            "fetched_at": "2026-11-30T10:00:00Z",
        },
    )


# --- rejected data -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "overrides",
    [
        {"estimated_price_min": "20"},  # min > max
        {"estimated_price_min": "-1"},  # negative
        {"estimated_price_min": "1,5"},  # comma decimal
        {"estimated_price_min": "abc"},  # not a number
        {"estimated_price_min": "1.2.3"},  # two dots
        {"lat": 95.0},  # latitude out of range
        {"lat": "forty"},  # wrong type (STRICT)
        {"indoor_outdoor": "inside"},  # not an allowed value
        {"estimated_visit_duration_min": 0},  # duration must be positive
        {"last_updated": "2026-02-30"},  # impossible date
        {"source": "   "},  # blank source
        {"osm_type": "node"},  # osm_type without osm_id
    ],
)
def test_invalid_place_is_rejected(conn: sqlite3.Connection, overrides: dict[str, Any]) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        insert(conn, "places", place_row(**overrides))


@pytest.mark.parametrize(
    "overrides",
    [{"city_id": 999}, {"category": "unknown"}, {"currency": "XYZ"}],
)
def test_place_with_unknown_reference_is_rejected(
    conn: sqlite3.Connection, overrides: dict[str, Any]
) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        insert(conn, "places", place_row(**overrides))


@pytest.mark.parametrize("code", ["azn", "AZ", "AZNN", "A1N"])
def test_invalid_currency_code_is_rejected(conn: sqlite3.Connection, code: str) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        insert(conn, "currencies", {"code": code, "name": "Bad", "minor_unit": 2})


def test_city_centre_outside_its_bbox_is_rejected(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        insert(
            conn,
            "cities",
            {
                "country_code": "AZ",
                "name": "Elsewhere",
                "lat": 41.0,
                "lon": 49.0,
                "timezone": "Asia/Baku",
                "bbox_min_lat": 39.9,
                "bbox_max_lat": 40.1,
                "bbox_min_lon": 48.9,
                "bbox_max_lon": 49.1,
                "source": "test fixture",
                "last_updated": "2026-11-30",
            },
        )


def test_city_alias_must_be_normalised(conn: sqlite3.Connection) -> None:
    insert(conn, "city_aliases", {"alias": "testşəhər", "city_id": 1, "language": "az"})
    with pytest.raises(sqlite3.IntegrityError):
        insert(conn, "city_aliases", {"alias": " Testcity ", "city_id": 1, "language": "en"})


@pytest.mark.parametrize(
    "overrides",
    [
        {"place_id": None},  # activity without a place
        {"end_time": "10:00:00"},  # ends when it starts
        {"start_time": "10:00"},  # wrong time format
        {"route_distance_m": 100.0},  # partial route leg
    ],
)
def test_invalid_itinerary_item_is_rejected(
    conn: sqlite3.Connection, overrides: dict[str, Any]
) -> None:
    insert(conn, "places", place_row())
    add_trip_with_day(conn)
    with pytest.raises(sqlite3.IntegrityError):
        insert(conn, "itinerary_items", item_row(**overrides))


def test_price_estimate_with_wrong_unit_for_kind_is_rejected(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        insert(
            conn,
            "price_estimates",
            {
                "city_id": 1,
                "kind": "accommodation",
                "tier": "budget",
                "unit": "per_km",
                "amount_min": "30",
                "amount_expected": "40",
                "amount_max": "50",
                "currency": "AZN",
                "source": "test fixture",
                "last_updated": "2026-11-30",
            },
        )


def test_fx_rate_must_be_positive_and_between_different_currencies(
    conn: sqlite3.Connection,
) -> None:
    base = {
        "base_currency": "EUR",
        "quote_currency": "AZN",
        "source": "test fixture",
        "rate_timestamp": "2026-11-30T00:00:00Z",
        "fetched_at": "2026-11-30T10:00:00Z",
    }
    with pytest.raises(sqlite3.IntegrityError):
        insert(conn, "fx_rates", {**base, "rate": "0"})
    with pytest.raises(sqlite3.IntegrityError):
        insert(conn, "fx_rates", {**base, "quote_currency": "EUR", "rate": "1"})


def test_zero_budget_trip_is_rejected(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        insert(
            conn,
            "trips",
            {
                "trip_id": "t2",
                "thread_id": "th2",
                "request_json": "{}",
                "language": "en",
                "budget_amount": "0",
                "budget_currency": "AZN",
                "status": "draft",
                "created_at": "2026-11-30T10:00:00Z",
                "updated_at": "2026-11-30T10:00:00Z",
            },
        )


# --- cascades ------------------------------------------------------------------------------------


def test_deleting_a_trip_deletes_its_days_and_items(conn: sqlite3.Connection) -> None:
    insert(conn, "places", place_row())
    add_trip_with_day(conn)
    insert(conn, "itinerary_items", item_row())

    conn.execute("DELETE FROM trips WHERE trip_id = 't1'")

    assert conn.execute("SELECT count(*) FROM itinerary_days").fetchone() == (0,)
    assert conn.execute("SELECT count(*) FROM itinerary_items").fetchone() == (0,)


def test_place_used_in_an_itinerary_cannot_be_deleted(conn: sqlite3.Connection) -> None:
    insert(conn, "places", place_row())
    add_trip_with_day(conn)
    insert(conn, "itinerary_items", item_row())

    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        conn.execute("DELETE FROM places WHERE place_id = 1")
