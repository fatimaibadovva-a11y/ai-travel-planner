import ast
import re
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

import travel_planner.db.repositories as repositories_pkg
from travel_planner.db.repositories import (
    CityRepository,
    CountryRepository,
    CurrencyRepository,
    PlaceCategoryRepository,
    PlaceRepository,
    PriceEstimateRepository,
)
from travel_planner.domain import (
    City,
    Country,
    Currency,
    IndoorOutdoor,
    Place,
    PriceEstimate,
    PriceKind,
    PriceTier,
    PriceUnit,
)

# Test fixtures only. Real seed data with sources comes in T2.3.
FIXTURE_DATE = date(2026, 11, 30)


def make_city(city_id: int, name: str, country: str = "AZ", lat: float = 40.0) -> City:
    return City.model_validate(
        {
            "city_id": city_id,
            "country_code": country,
            "name": name,
            "location": {"lat": lat, "lon": 49.0},
            "timezone": "Asia/Baku",
            "bbox": {
                "min_lat": lat - 0.1,
                "max_lat": lat + 0.1,
                "min_lon": 48.9,
                "max_lon": 49.1,
            },
            "source": "test fixture",
            "last_updated": FIXTURE_DATE,
        }
    )


def make_place(place_id: int, **overrides: Any) -> Place:
    data: dict[str, Any] = {
        "place_id": place_id,
        "city_id": 1,
        "name": f"Place {place_id}",
        "category": "museum",
        "location": {"lat": 40.0, "lon": 49.0},
        "indoor_outdoor": "indoor",
        "estimated_price_min": "5",
        "estimated_price_max": "10",
        "currency": "AZN",
        "estimated_visit_duration_min": 60,
        "source": "test fixture",
        "last_updated": FIXTURE_DATE,
    }
    data.update(overrides)
    return Place.model_validate(data)


@pytest.fixture
def ref_db(db: sqlite3.Connection) -> sqlite3.Connection:
    """Migrated DB with two currencies, two countries, three cities and two categories."""
    with db:
        currencies = CurrencyRepository(db)
        currencies.add(Currency(code="AZN", name="Azerbaijani manat", minor_unit=2))
        currencies.add(Currency(code="GEL", name="Georgian lari", minor_unit=2))
        countries = CountryRepository(db)
        countries.add(Country(code="AZ", name="Azerbaijan", default_currency="AZN"))
        countries.add(Country(code="GE", name="Georgia", default_currency="GEL"))
        cities = CityRepository(db)
        cities.add(make_city(1, "Testcity"), aliases=[("Testşəhər", "az"), ("TESTŞƏHƏR", "az")])
        cities.add(make_city(2, "Istanbulka"), aliases=[("İstanbulka", "az")])
        cities.add(make_city(3, "Testcity", country="GE", lat=41.7))
        categories = PlaceCategoryRepository(db)
        categories.add("museum", "Museums")
        categories.add("park", "Parks")
    return db


# --- currencies and countries ------------------------------------------------------------------


def test_currency_round_trip_and_lookup_is_case_insensitive(ref_db: sqlite3.Connection) -> None:
    repo = CurrencyRepository(ref_db)
    assert repo.get("azn") == Currency(code="AZN", name="Azerbaijani manat", minor_unit=2)
    assert repo.exists("GEL")
    assert not repo.exists("XYZ")
    assert [c.code for c in repo.list_all()] == ["AZN", "GEL"]


def test_country_round_trip(ref_db: sqlite3.Connection) -> None:
    assert CountryRepository(ref_db).get("ge") == Country(
        code="GE", name="Georgia", default_currency="GEL"
    )
    assert CountryRepository(ref_db).get("FR") is None


# --- cities --------------------------------------------------------------------------------------


def test_city_round_trip(ref_db: sqlite3.Connection) -> None:
    assert CityRepository(ref_db).get(1) == make_city(1, "Testcity")
    assert CityRepository(ref_db).get(99) is None


@pytest.mark.parametrize("typed", ["Testcity", "testcity", " TESTCITY ", "Testşəhər", "testşəhər"])
def test_find_city_by_any_spelling(ref_db: sqlite3.Connection, typed: str) -> None:
    found = CityRepository(ref_db).find_by_name(typed, country_code="AZ")
    assert [c.city_id for c in found] == [1]


def test_find_city_with_capital_dotted_i(ref_db: sqlite3.Connection) -> None:
    assert [c.city_id for c in CityRepository(ref_db).find_by_name("İSTANBULKA")] == [2]


def test_same_name_in_two_countries_returns_both_unless_filtered(
    ref_db: sqlite3.Connection,
) -> None:
    repo = CityRepository(ref_db)
    assert [c.city_id for c in repo.find_by_name("Testcity")] == [1, 3]
    assert [c.city_id for c in repo.find_by_name("Testcity", country_code="GE")] == [3]


def test_unknown_city_returns_empty_list(ref_db: sqlite3.Connection) -> None:
    assert CityRepository(ref_db).find_by_name("Atlantis") == []


# --- places --------------------------------------------------------------------------------------


def test_place_round_trip_keeps_exact_decimals(ref_db: sqlite3.Connection) -> None:
    place = make_place(
        1,
        estimated_price_min="0.10",
        estimated_price_max="12.50",
        osm_type="node",
        osm_id=42,
        opening_hours="Mo-Su 09:00-18:00",
    )
    with ref_db:
        PlaceRepository(ref_db).add(place)

    loaded = PlaceRepository(ref_db).get(1)
    assert loaded == place
    assert loaded is not None and loaded.estimated_price_max == Decimal("12.50")


def test_large_decimal_is_stored_without_exponent(ref_db: sqlite3.Connection) -> None:
    with ref_db:
        PlaceRepository(ref_db).add(make_place(1, estimated_price_max=Decimal("1E+2")))
    stored = ref_db.execute("SELECT estimated_price_max FROM places").fetchone()[0]
    assert stored == "100"


def test_get_many_returns_only_existing_places(ref_db: sqlite3.Connection) -> None:
    with ref_db:
        for place_id in (1, 2, 3):
            PlaceRepository(ref_db).add(make_place(place_id))
    assert sorted(PlaceRepository(ref_db).get_many([3, 1, 99, 1])) == [1, 3]
    assert PlaceRepository(ref_db).get_many([]) == {}


@pytest.fixture
def places_db(ref_db: sqlite3.Connection) -> sqlite3.Connection:
    rows = [
        make_place(1, estimated_price_max="20", estimated_price_min="10"),
        make_place(
            2,
            estimated_price_max="0",
            estimated_price_min="0",
            category="park",
            indoor_outdoor="outdoor",
            estimated_visit_duration_min=120,
        ),
        make_place(
            3,
            estimated_price_max="8",
            estimated_price_min="5",
            indoor_outdoor="mixed",
            estimated_visit_duration_min=45,
        ),
        make_place(4, city_id=2),
        make_place(5, estimated_price_max="5", estimated_price_min="5", currency="GEL"),
    ]
    with ref_db:
        for place in rows:
            PlaceRepository(ref_db).add(place)
    return ref_db


def ids(places: list[Place]) -> list[int]:
    return [p.place_id for p in places]


def test_search_without_filters_returns_city_places_cheapest_first(
    places_db: sqlite3.Connection,
) -> None:
    assert ids(PlaceRepository(places_db).search(1, limit=10)) == [2, 5, 3, 1]


def test_search_respects_limit(places_db: sqlite3.Connection) -> None:
    assert ids(PlaceRepository(places_db).search(1, limit=2)) == [2, 5]


def test_search_by_category(places_db: sqlite3.Connection) -> None:
    assert ids(PlaceRepository(places_db).search(1, limit=10, categories=["park"])) == [2]


def test_search_by_max_price_only_compares_same_currency(places_db: sqlite3.Connection) -> None:
    found = PlaceRepository(places_db).search(1, limit=10, max_price=Decimal("10"), currency="AZN")
    assert ids(found) == [2, 3]  # place 5 is cheap but priced in GEL


def test_search_by_indoor_outdoor_and_duration(places_db: sqlite3.Connection) -> None:
    repo = PlaceRepository(places_db)
    indoor_like = [IndoorOutdoor.INDOOR, IndoorOutdoor.MIXED]
    assert ids(repo.search(1, limit=10, indoor_outdoor=indoor_like)) == [5, 3, 1]
    assert ids(repo.search(1, limit=10, max_duration_min=60)) == [5, 3, 1]


def test_search_with_no_match_returns_empty_list(places_db: sqlite3.Connection) -> None:
    assert PlaceRepository(places_db).search(1, limit=10, categories=["beach"]) == []


@pytest.mark.parametrize("limit", [0, 101])
def test_search_rejects_bad_limit(places_db: sqlite3.Connection, limit: int) -> None:
    with pytest.raises(ValueError, match="limit"):
        PlaceRepository(places_db).search(1, limit=limit)


def test_search_max_price_requires_currency(places_db: sqlite3.Connection) -> None:
    with pytest.raises(ValueError, match="currency"):
        PlaceRepository(places_db).search(1, limit=10, max_price=Decimal("10"))


def test_search_treats_injection_text_as_a_plain_value(places_db: sqlite3.Connection) -> None:
    found = PlaceRepository(places_db).search(1, limit=10, categories=["museum' OR '1'='1"])
    assert found == []
    assert places_db.execute("SELECT count(*) FROM places").fetchone()[0] == 5


# --- price estimates -----------------------------------------------------------------------------


def test_price_estimate_round_trip(ref_db: sqlite3.Connection) -> None:
    estimate = PriceEstimate(
        city_id=1,
        kind=PriceKind.ACCOMMODATION,
        tier=PriceTier.MID_RANGE,
        unit=PriceUnit.PER_NIGHT,
        amount_min=Decimal("60"),
        amount_expected=Decimal("85.50"),
        amount_max=Decimal("120"),
        currency="AZN",
        source="test fixture",
        last_updated=FIXTURE_DATE,
    )
    repo = PriceEstimateRepository(ref_db)
    with ref_db:
        repo.add(estimate)

    assert (
        repo.get(1, PriceKind.ACCOMMODATION, PriceTier.MID_RANGE, PriceUnit.PER_NIGHT) == estimate
    )
    assert repo.get(1, PriceKind.MEAL, PriceTier.MID_RANGE, PriceUnit.PER_MEAL) is None
    assert repo.list_for_city(1) == [estimate]


# --- transactions and SQL safety ----------------------------------------------------------------


def test_repositories_do_not_commit_on_their_own(ref_db: sqlite3.Connection) -> None:
    PlaceRepository(ref_db).add(make_place(1))
    ref_db.rollback()
    assert PlaceRepository(ref_db).get(1) is None


_SQL_WORDS = re.compile(r"\b(SELECT|INSERT|UPDATE|DELETE|WHERE|VALUES)\b|\bIN \(")
_ALLOWED_INTERPOLATIONS = {
    "_CITY_COLUMNS",
    "_PLACE_COLUMNS",
    "_COLUMNS",
    "placeholders",
    "' AND '.join(clauses)",
    "', '.join(('?' for _ in categories))",
    "', '.join(('?' for _ in indoor_outdoor))",
    "', '.join('?' * 17)",
    "', '.join('?' * 10)",
}


def test_repository_sql_only_interpolates_fixed_text() -> None:
    """Every f-string that builds SQL may only insert column lists or '?' placeholders."""
    package_dir = Path(repositories_pkg.__file__).parent
    offenders: list[str] = []
    for path in sorted(package_dir.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.JoinedStr):
                continue
            text = "".join(part.value for part in node.values if isinstance(part, ast.Constant))
            if not _SQL_WORDS.search(text):
                continue
            for part in node.values:
                if isinstance(part, ast.FormattedValue):
                    expression = ast.unparse(part.value)
                    if expression not in _ALLOWED_INTERPOLATIONS:
                        offenders.append(f"{path.name}:{node.lineno}: {{{expression}}}")
    assert offenders == []
