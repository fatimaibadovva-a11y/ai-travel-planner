"""Load the JSON seed files (ADR-0010) into the database through domain models and repositories.

Every file is validated with its Pydantic schema before anything is written. Invalid reference data
(currencies, countries, categories, cities) stops seeding. Places and price estimates without
prices yet are skipped and reported, because prices are never invented (CLAUDE.md §5).
"""

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import ValidationError

from travel_planner.db.repositories import (
    CityRepository,
    CountryRepository,
    CurrencyRepository,
    PlaceCategoryRepository,
    PlaceRepository,
    PriceEstimateRepository,
)
from travel_planner.db.seed_schema import (
    SeedCategory,
    SeedCity,
    SeedCountry,
    SeedCurrency,
    SeedFileError,
    SeedPlace,
    SeedPriceEstimate,
    load_seed_file,
    write_seed_file,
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

# One template record per city for each of these and each tier.
PRICE_TEMPLATE_KINDS = (
    (PriceKind.ACCOMMODATION, PriceUnit.PER_NIGHT),
    (PriceKind.MEAL, PriceUnit.PER_MEAL),
    (PriceKind.LOCAL_TRANSPORT, PriceUnit.PER_RIDE),
    (PriceKind.INTERCITY_TRANSPORT, PriceUnit.PER_KM),
)


class SeedError(RuntimeError):
    """Seed files are invalid, or the database already contains seed data."""


@dataclass
class SeedReport:
    loaded: dict[str, int] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class SeedFiles:
    currencies: list[SeedCurrency]
    countries: list[SeedCountry]
    categories: list[SeedCategory]
    cities: list[SeedCity]
    places: list[SeedPlace]
    prices: list[SeedPriceEstimate]


def load_seed_files(seed_dir: Path) -> SeedFiles:
    """Read and validate every seed file. Raises ``SeedError`` naming the file, index and field."""
    try:
        return SeedFiles(
            currencies=load_seed_file(seed_dir / "currencies.json", SeedCurrency),
            countries=load_seed_file(seed_dir / "countries.json", SeedCountry),
            categories=load_seed_file(seed_dir / "categories.json", SeedCategory),
            cities=load_seed_file(seed_dir / "cities.json", SeedCity),
            places=load_seed_file(seed_dir / "places.json", SeedPlace),
            prices=load_seed_file(seed_dir / "price_estimates.json", SeedPriceEstimate),
        )
    except SeedFileError as exc:
        raise SeedError(str(exc)) from exc


def seed_database(conn: sqlite3.Connection, seed_dir: Path) -> SeedReport:
    """Validate all files, then load them in one transaction."""
    if conn.execute("SELECT count(*) FROM currencies").fetchone()[0]:
        raise SeedError("the database already has seed data; run with --reset to replace it")

    files = load_seed_files(seed_dir)
    try:
        cities = [_to_city(c) for c in files.cities]
    except ValidationError as exc:
        raise SeedError(f"cities.json: {_first_error(exc)}") from exc

    report = SeedReport()
    with conn:
        for c in files.currencies:
            CurrencyRepository(conn).add(Currency(code=c.code, name=c.name, minor_unit=c.minor_unit))
        for k in files.countries:
            CountryRepository(conn).add(
                Country(code=k.code, name=k.name, default_currency=k.default_currency)
            )
        for cat in files.categories:
            PlaceCategoryRepository(conn).add(cat.category, cat.description)
        for city, seed_city in zip(cities, files.cities, strict=True):
            CityRepository(conn).add(city, [(a.alias, a.language) for a in seed_city.aliases])
        report.loaded.update(
            currencies=len(files.currencies),
            countries=len(files.countries),
            categories=len(files.categories),
            cities=len(cities),
            city_aliases=conn.execute("SELECT count(*) FROM city_aliases").fetchone()[0],
        )
        report.loaded["places"] = _load_places(conn, files.places, report)
        report.loaded["price_estimates"] = _load_prices(conn, files.prices, report)
    return report


def reset_seed_tables(conn: sqlite3.Connection) -> None:
    """Delete all seeded rows. Fails if trips still reference seeded places or cities."""
    with conn:
        for table in SEED_TABLES:
            conn.execute(f"DELETE FROM {table}")  # noqa: S608 table names are constants


def _to_city(seed: SeedCity) -> City:
    return City(
        city_id=seed.city_id,
        country_code=seed.country_code,
        name=seed.name,
        location=seed.location,
        timezone=seed.timezone,
        bbox=seed.bbox,
        source=seed.source,
        last_updated=seed.last_updated,
    )


def _load_places(conn: sqlite3.Connection, places: list[SeedPlace], report: SeedReport) -> int:
    loaded = 0
    for index, seed in enumerate(places):
        label = f"places.json[{index}] place_id={seed.place_id} '{seed.name}'"
        if not seed.has_price:
            report.skipped.append(f"{label}: no price yet; fill estimated_price_min/max")
            continue
        try:
            place = Place(
                place_id=seed.place_id,
                city_id=seed.city_id,
                name=seed.name,
                category=seed.category,
                location=seed.location,
                indoor_outdoor=seed.indoor_outdoor,
                estimated_price_min=seed.estimated_price_min,  # type: ignore[arg-type]
                estimated_price_max=seed.estimated_price_max,  # type: ignore[arg-type]
                currency=seed.currency,
                estimated_visit_duration_min=seed.estimated_visit_duration_min,
                opening_hours=seed.opening_hours,
                description=seed.description,
                osm_type=seed.osm_type,
                osm_id=seed.osm_id,
                source=f"{seed.source}; price: {seed.price_source}",
                last_updated=seed.last_updated,
            )
        except ValidationError as exc:
            report.skipped.append(f"{label}: {_first_error(exc)}")
            continue
        PlaceRepository(conn).add(place)
        loaded += 1
    return loaded


def _load_prices(
    conn: sqlite3.Connection, prices: list[SeedPriceEstimate], report: SeedReport
) -> int:
    loaded = 0
    for index, seed in enumerate(prices):
        label = f"price_estimates.json[{index}] {seed.city_name} {seed.kind}/{seed.tier}"
        if not seed.has_amounts:
            report.skipped.append(f"{label}: no amounts yet; fill amount_min/expected/max")
            continue
        try:
            estimate = PriceEstimate(
                **seed.model_dump(exclude={"city_name"}),
            )
        except ValidationError as exc:
            report.skipped.append(f"{label}: {_first_error(exc)}")
            continue
        PriceEstimateRepository(conn).add(estimate)
        loaded += 1
    return loaded


def _first_error(exc: ValidationError) -> str:
    error = exc.errors()[0]
    location = ".".join(str(part) for part in error["loc"]) or "record"
    return f"{location}: {error['msg']}"


def write_price_template(seed_dir: Path) -> int:
    """Create or extend price_estimates.json with one empty record per city, kind and tier.

    Existing records (and amounts already filled in) are kept. Returns the number of records added.
    """
    path = seed_dir / "price_estimates.json"
    existing = load_seed_file(path, SeedPriceEstimate) if path.exists() else []
    have = {record.key for record in existing}
    currency = {c.code: c.default_currency for c in load_seed_file(
        seed_dir / "countries.json", SeedCountry
    )}  # fmt: skip

    added: list[SeedPriceEstimate] = []
    for city in load_seed_file(seed_dir / "cities.json", SeedCity):
        for kind, unit in PRICE_TEMPLATE_KINDS:
            for tier in PriceTier:
                record = SeedPriceEstimate(
                    city_id=city.city_id,
                    city_name=city.name,
                    kind=kind,
                    tier=tier,
                    unit=unit,
                    currency=currency[city.country_code],
                )
                if record.key not in have:
                    added.append(record)
    records = sorted([*existing, *added], key=lambda record: record.key)
    write_seed_file(path, records)
    return len(added)
