"""Load seed CSV files into the database through the domain models and repositories.

Reference data (currencies, countries, categories, cities) must be valid, or seeding stops.
Places and price estimates are loaded row by row: a row with a missing price or invalid data is
skipped and reported, because prices are never invented (see CLAUDE.md §5).
"""

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import ValidationError

from travel_planner.db.osm_import import read_csv, write_csv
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
    Place,
    PriceEstimate,
    PriceKind,
    PriceTier,
    PriceUnit,
)

# Tables filled by seeding, in an order that is safe for deletion (children first).
SEED_TABLES = (
    "price_estimates",
    "places",
    "city_aliases",
    "cities",
    "place_categories",
    "countries",
    "currencies",
)

# One template row per city for each of these. Local transport is priced per ride.
PRICE_TEMPLATE_KINDS = (
    (PriceKind.ACCOMMODATION, PriceUnit.PER_NIGHT),
    (PriceKind.MEAL, PriceUnit.PER_MEAL),
    (PriceKind.LOCAL_TRANSPORT, PriceUnit.PER_RIDE),
    (PriceKind.INTERCITY_TRANSPORT, PriceUnit.PER_KM),
)
PRICE_COLUMNS = [
    "city_id", "city_name", "kind", "tier", "unit",
    "amount_min", "amount_expected", "amount_max", "currency", "source", "last_updated",
]  # fmt: skip


class SeedError(RuntimeError):
    """Reference data is invalid or the database already contains seed data."""


@dataclass
class SeedReport:
    loaded: dict[str, int] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)


def seed_database(conn: sqlite3.Connection, seed_dir: Path) -> SeedReport:
    """Load all seed files in one transaction. Nothing is written if reference data is invalid."""
    if conn.execute("SELECT count(*) FROM currencies").fetchone()[0]:
        raise SeedError("the database already has seed data; run with --reset to replace it")

    report = SeedReport()
    with conn:
        _load_reference(conn, seed_dir, report)
        _load_places(conn, seed_dir / "places.csv", report)
        _load_prices(conn, seed_dir / "price_estimates.csv", report)
    return report


def reset_seed_tables(conn: sqlite3.Connection) -> None:
    """Delete all seeded rows. Fails if trips still reference seeded places or cities."""
    with conn:
        for table in SEED_TABLES:
            conn.execute(f"DELETE FROM {table}")  # noqa: S608 table names are constants


def _load_reference(conn: sqlite3.Connection, seed_dir: Path, report: SeedReport) -> None:
    try:
        currencies = [
            Currency(code=r["code"], name=r["name"], minor_unit=int(r["minor_unit"]))
            for r in read_csv(seed_dir / "currencies.csv")
        ]
        countries = [
            Country(code=r["code"], name=r["name"], default_currency=r["default_currency"])
            for r in read_csv(seed_dir / "countries.csv")
        ]
        categories = [
            (r["category"], r["description"]) for r in read_csv(seed_dir / "categories.csv")
        ]
        aliases: dict[int, list[tuple[str, str | None]]] = {}
        for r in read_csv(seed_dir / "city_aliases.csv"):
            aliases.setdefault(int(r["city_id"]), []).append((r["alias"], r["language"] or None))
        cities = [_city_from_row(r) for r in read_csv(seed_dir / "cities.csv")]
    except (ValidationError, KeyError, ValueError) as exc:
        raise SeedError(f"invalid reference data: {exc}") from exc

    for currency in currencies:
        CurrencyRepository(conn).add(currency)
    for country in countries:
        CountryRepository(conn).add(country)
    for category, description in categories:
        PlaceCategoryRepository(conn).add(category, description)
    for city in cities:
        CityRepository(conn).add(city, aliases.get(city.city_id, []))

    report.loaded.update(
        currencies=len(currencies),
        countries=len(countries),
        categories=len(categories),
        cities=len(cities),
        city_aliases=conn.execute("SELECT count(*) FROM city_aliases").fetchone()[0],
    )


def _city_from_row(row: dict[str, str]) -> City:
    return City.model_validate(
        {
            "city_id": row["city_id"],
            "country_code": row["country_code"],
            "name": row["name"],
            "location": {"lat": row["lat"], "lon": row["lon"]},
            "timezone": row["timezone"],
            "bbox": {
                "min_lat": row["bbox_min_lat"],
                "max_lat": row["bbox_max_lat"],
                "min_lon": row["bbox_min_lon"],
                "max_lon": row["bbox_max_lon"],
            },
            "source": row["source"],
            "last_updated": row["last_updated"],
        }
    )


def _load_places(conn: sqlite3.Connection, path: Path, report: SeedReport) -> None:
    loaded = 0
    for row in read_csv(path):
        label = f"places.csv place_id={row['place_id']} '{row['name']}'"
        if not row["estimated_price_min"] or not row["estimated_price_max"]:
            report.skipped.append(f"{label}: no price yet; fill estimated_price_min/max and price_source")
            continue
        try:
            place = Place.model_validate(
                {
                    "place_id": row["place_id"],
                    "city_id": row["city_id"],
                    "name": row["name"],
                    "category": row["category"],
                    "location": {"lat": row["lat"], "lon": row["lon"]},
                    "indoor_outdoor": row["indoor_outdoor"],
                    "estimated_price_min": row["estimated_price_min"],
                    "estimated_price_max": row["estimated_price_max"],
                    "currency": row["currency"],
                    "estimated_visit_duration_min": row["estimated_visit_duration_min"],
                    "opening_hours": row["opening_hours"] or None,
                    "description": row["description"] or None,
                    "osm_type": row["osm_type"] or None,
                    "osm_id": row["osm_id"] or None,
                    "source": f"{row['source']}; price: {row['price_source'] or 'unknown'}",
                    "last_updated": row["last_updated"],
                }
            )
        except ValidationError as exc:
            report.skipped.append(f"{label}: {_first_error(exc)}")
            continue
        PlaceRepository(conn).add(place)
        loaded += 1
    report.loaded["places"] = loaded


def _load_prices(conn: sqlite3.Connection, path: Path, report: SeedReport) -> None:
    loaded = 0
    for row in read_csv(path):
        label = f"price_estimates.csv city {row['city_id']} {row['kind']}/{row['tier']}"
        if not (row["amount_min"] and row["amount_expected"] and row["amount_max"]):
            report.skipped.append(f"{label}: no amounts yet; fill amount_min/expected/max and source")
            continue
        try:
            estimate = PriceEstimate.model_validate(
                {k: row[k] for k in PRICE_COLUMNS if k != "city_name"}
            )
        except ValidationError as exc:
            report.skipped.append(f"{label}: {_first_error(exc)}")
            continue
        PriceEstimateRepository(conn).add(estimate)
        loaded += 1
    report.loaded["price_estimates"] = loaded


def _first_error(exc: ValidationError) -> str:
    error = exc.errors()[0]
    location = ".".join(str(part) for part in error["loc"]) or "row"
    return f"{location}: {error['msg']}"


def write_price_template(seed_dir: Path) -> int:
    """Create or extend price_estimates.csv with one empty row per city, kind and tier.

    Existing rows (and any amounts already filled in) are kept. Returns the number of rows added.
    """
    path = seed_dir / "price_estimates.csv"
    existing = read_csv(path) if path.exists() else []
    have = {(r["city_id"], r["kind"], r["tier"], r["unit"]) for r in existing}
    countries = {r["code"]: r["default_currency"] for r in read_csv(seed_dir / "countries.csv")}

    added: list[dict[str, object]] = []
    for city in read_csv(seed_dir / "cities.csv"):
        for kind, unit in PRICE_TEMPLATE_KINDS:
            for tier in PriceTier:
                key = (city["city_id"], kind.value, tier.value, unit.value)
                if key in have:
                    continue
                added.append(
                    {
                        "city_id": city["city_id"],
                        "city_name": city["name"],
                        "kind": kind.value,
                        "tier": tier.value,
                        "unit": unit.value,
                        "currency": countries[city["country_code"]],
                    }
                )
    rows = [*existing, *added]
    rows.sort(key=lambda r: (int(r["city_id"]), str(r["kind"]), str(r["tier"])))
    write_csv(path, PRICE_COLUMNS, rows)
    return len(added)
