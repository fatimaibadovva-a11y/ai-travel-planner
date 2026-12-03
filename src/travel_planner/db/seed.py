"""Load the seed data in data/seed/ into SQLite.

- Reference data (currencies, countries, cities, city aliases, categories) comes from CSV files
  and is inserted only when missing.
- Places come from places.json. Every record is validated with Pydantic before anything is written.
  A place whose name already exists in the same city is skipped, so seeding can be run again safely.
- name_az_overrides.json (optional) fixes obvious problems in the OSM Azerbaijani names. places.json
  keeps the raw OSM value; an override that matches no place is an error.
"""

import csv
import sqlite3
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import Field, TypeAdapter, ValidationError

from travel_planner.db.repositories import (
    CityRepository,
    CountryRepository,
    CurrencyRepository,
    PlaceCategoryRepository,
    PlaceRepository,
)
from travel_planner.domain import (
    BoundingBox,
    City,
    Country,
    Currency,
    GeoPoint,
    IndoorOutdoor,
    Place,
    normalize_name,
)
from travel_planner.domain.common import CurrencyCode, DomainModel, NonEmptyStr


class SeedError(RuntimeError):
    """A seed file is missing or invalid. The message names the file, record and field."""


class SeedPlace(DomainModel):
    """One record of places.json."""

    city_id: int = Field(ge=1)
    name: NonEmptyStr
    """English name."""

    name_az: NonEmptyStr
    """Azerbaijani name: OSM name:az, else the local OSM name, else ``name``."""

    category: str = Field(pattern=r"^[a-z_]+$")
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    indoor_outdoor: IndoorOutdoor
    estimated_price_min: Decimal = Field(ge=0)
    estimated_price_max: Decimal = Field(ge=0)
    currency: CurrencyCode
    estimated_visit_duration_min: int = Field(ge=1, le=1440)
    description: str | None = None
    osm_type: Literal["node", "way", "relation"] | None = None
    osm_id: int | None = Field(default=None, ge=1)
    source: NonEmptyStr
    """Where name and coordinates come from, e.g. "OpenStreetMap (ODbL)" or "sample_data"."""

    price_source: NonEmptyStr = "sample_data"
    last_updated: date


class NameAzOverride(DomainModel):
    """One record of name_az_overrides.json: the place (city + English name) and its fixed name."""

    city_id: int = Field(ge=1)
    name: NonEmptyStr
    name_az: NonEmptyStr
    reason: NonEmptyStr


@dataclass
class SeedReport:
    inserted: dict[str, int] = field(default_factory=dict)
    skipped_duplicates: list[str] = field(default_factory=list)


def seed_database(conn: sqlite3.Connection, seed_dir: Path) -> SeedReport:
    """Validate places.json, then insert missing reference rows and new places (one transaction)."""
    places = apply_name_az_overrides(
        load_places(seed_dir / "places.json"), seed_dir / "name_az_overrides.json"
    )
    report = SeedReport()
    with conn:
        _seed_reference(conn, seed_dir, report)
        _seed_places(conn, places, report)
    return report


def load_places(path: Path) -> list[SeedPlace]:
    if not path.exists():
        raise SeedError(f"{path} not found")
    try:
        return TypeAdapter(list[SeedPlace]).validate_json(path.read_bytes())
    except ValidationError as exc:
        error = exc.errors()[0]
        where = "".join(f"[{p}]" if isinstance(p, int) else f".{p}" for p in error["loc"])
        raise SeedError(f"{path.name}{where}: {error['msg']}") from exc


def apply_name_az_overrides(places: list[SeedPlace], path: Path) -> list[SeedPlace]:
    """Replace ``name_az`` for the places listed in ``path``. A missing file means no overrides."""
    if not path.exists():
        return places
    try:
        overrides = TypeAdapter(list[NameAzOverride]).validate_json(path.read_bytes())
    except ValidationError as exc:
        raise SeedError(f"{path.name}: {exc.errors()[0]['msg']}") from exc
    by_key = {(o.city_id, normalize_name(o.name)): o for o in overrides}
    result = []
    for seed in places:
        override = by_key.pop((seed.city_id, normalize_name(seed.name)), None)
        result.append(
            seed if override is None else seed.model_copy(update={"name_az": override.name_az})
        )
    if by_key:
        unknown = ", ".join(f"'{o.name}' (city {o.city_id})" for o in by_key.values())
        raise SeedError(f"{path.name}: no place matches {unknown}")
    return result


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _seed_reference(conn: sqlite3.Connection, seed_dir: Path, report: SeedReport) -> None:
    currencies, countries = CurrencyRepository(conn), CountryRepository(conn)
    cities, categories = CityRepository(conn), PlaceCategoryRepository(conn)
    counts = dict.fromkeys(("currencies", "countries", "cities", "categories"), 0)
    try:
        for row in _read_csv(seed_dir / "currencies.csv"):
            if not currencies.exists(row["code"]):
                currencies.add(
                    Currency(code=row["code"], name=row["name"], minor_unit=row["minor_unit"])
                )
                counts["currencies"] += 1
        for row in _read_csv(seed_dir / "countries.csv"):
            if countries.get(row["code"]) is None:
                countries.add(Country(**{k: row[k] for k in ("code", "name", "default_currency")}))
                counts["countries"] += 1
        aliases: dict[int, list[tuple[str, str | None]]] = {}
        for row in _read_csv(seed_dir / "city_aliases.csv"):
            aliases.setdefault(int(row["city_id"]), []).append(
                (row["alias"], row["language"] or None)
            )
        for row in _read_csv(seed_dir / "cities.csv"):
            if cities.get(int(row["city_id"])) is None:
                cities.add(_city_from_row(row), aliases.get(int(row["city_id"]), []))
                counts["cities"] += 1
        existing = set(categories.list_all())
        for row in _read_csv(seed_dir / "categories.csv"):
            if row["category"] not in existing:
                categories.add(row["category"], row["description"])
                counts["categories"] += 1
    except (ValidationError, KeyError, ValueError) as exc:
        raise SeedError(f"invalid reference data in {seed_dir}: {exc}") from exc
    report.inserted.update(counts)


def _city_from_row(row: dict[str, str]) -> City:
    return City(
        city_id=int(row["city_id"]),
        country_code=row["country_code"],
        name=row["name"],
        name_az=row["name_az"] or None,
        location=GeoPoint(lat=float(row["lat"]), lon=float(row["lon"])),
        timezone=row["timezone"],
        bbox=BoundingBox(
            min_lat=float(row["bbox_min_lat"]),
            max_lat=float(row["bbox_max_lat"]),
            min_lon=float(row["bbox_min_lon"]),
            max_lon=float(row["bbox_max_lon"]),
        ),
        source=row["source"],
        last_updated=date.fromisoformat(row["last_updated"]),
    )


def _seed_places(conn: sqlite3.Connection, places: list[SeedPlace], report: SeedReport) -> None:
    repo = PlaceRepository(conn)
    rows = conn.execute("SELECT city_id, name FROM places").fetchall()
    seen = {(row[0], normalize_name(row[1])) for row in rows}
    next_id = (conn.execute("SELECT max(place_id) FROM places").fetchone()[0] or 0) + 1
    inserted = 0
    for index, seed in enumerate(places):
        key = (seed.city_id, normalize_name(seed.name))
        if key in seen:
            report.skipped_duplicates.append(
                f"places.json[{index}] '{seed.name}' (city {seed.city_id})"
            )
            continue
        try:
            place = Place(
                place_id=next_id,
                city_id=seed.city_id,
                name=seed.name,
                name_az=seed.name_az,
                category=seed.category,
                location=GeoPoint(lat=seed.lat, lon=seed.lon),
                indoor_outdoor=seed.indoor_outdoor,
                estimated_price_min=seed.estimated_price_min,
                estimated_price_max=seed.estimated_price_max,
                currency=seed.currency,
                estimated_visit_duration_min=seed.estimated_visit_duration_min,
                description=seed.description,
                osm_type=seed.osm_type,
                osm_id=seed.osm_id,
                source=f"{seed.source}; prices: {seed.price_source}",
                last_updated=seed.last_updated,
            )
        except ValidationError as exc:
            error = exc.errors()[0]
            raise SeedError(f"places.json[{index}] '{seed.name}': {error['msg']}") from exc
        repo.add(place)
        seen.add(key)
        next_id += 1
        inserted += 1
    report.inserted["places"] = inserted
