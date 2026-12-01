"""Pydantic models for the JSON seed files in data/seed/ (ADR-0010), plus JSON read/write helpers.

These models check the *shape* of each file (types, required fields, value pairs). Business rules
(e.g. a city centre inside its bounding box) are checked when records become domain models.
"""

import json
import os
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal, TypeVar

from pydantic import Field, TypeAdapter, ValidationError, model_validator

from travel_planner.domain.common import (
    CountryCode,
    CurrencyCode,
    DomainModel,
    GeoPoint,
    IndoorOutdoor,
    LanguageCode,
    NonEmptyStr,
    Timezone,
)
from travel_planner.domain.pricing import PriceKind, PriceTier, PriceUnit
from travel_planner.domain.reference import BoundingBox

ModelT = TypeVar("ModelT", bound=DomainModel)


class SeedFileError(ValueError):
    """A seed file is missing, is not valid JSON, or does not match its schema."""


# --- hand-edited inputs --------------------------------------------------------------------------


class SeedCurrency(DomainModel):
    code: CurrencyCode
    name: NonEmptyStr
    minor_unit: int = Field(ge=0, le=4)
    source: NonEmptyStr
    last_updated: date


class SeedCountry(DomainModel):
    code: CountryCode
    name: NonEmptyStr
    default_currency: CurrencyCode
    source: NonEmptyStr
    last_updated: date


class SeedCategory(DomainModel):
    """A place category and the OSM tags that map to it. File order is the matching priority."""

    category: str = Field(pattern=r"^[a-z_]+$")
    description: NonEmptyStr
    osm_selectors: tuple[str, ...] = Field(min_length=1)
    """``key=value`` OSM tags, e.g. ``"tourism=museum"``."""

    indoor_outdoor: IndoorOutdoor
    default_visit_duration_min: int = Field(ge=1, le=1440)

    @model_validator(mode="after")
    def _check_selectors(self) -> "SeedCategory":
        for selector in self.osm_selectors:
            key, sep, value = selector.partition("=")
            if not (key and sep and value):
                raise ValueError(f"selector '{selector}' must look like 'key=value'")
        return self

    def matches(self, tags: dict[str, str]) -> bool:
        return any(
            tags.get(key) == value
            for key, _, value in (selector.partition("=") for selector in self.osm_selectors)
        )


class AliasInput(DomainModel):
    alias: NonEmptyStr
    language: LanguageCode | None = None


class SeedCitySource(DomainModel):
    """Which OSM objects describe a city. Edited by hand."""

    city_id: int = Field(ge=1)
    country_code: CountryCode
    osm_place_node: int = Field(ge=1)
    osm_boundary_relation: int = Field(ge=1)
    timezone: Timezone
    extra_aliases: tuple[AliasInput, ...] = ()
    notes: str | None = None


# --- generated (and completed by the developer) --------------------------------------------------


class SeedAlias(AliasInput):
    source: NonEmptyStr


class SeedCity(DomainModel):
    city_id: int = Field(ge=1)
    country_code: CountryCode
    name: NonEmptyStr
    location: GeoPoint
    timezone: Timezone
    bbox: BoundingBox
    aliases: tuple[SeedAlias, ...] = ()
    osm_place_node: int | None = None
    osm_boundary_relation: int | None = None
    source: NonEmptyStr
    last_updated: date


class SeedPlace(DomainModel):
    """A place record. Prices may still be ``null``; such places are skipped when seeding."""

    place_id: int = Field(ge=1)
    city_id: int = Field(ge=1)
    osm_type: Literal["node", "way", "relation"] | None = None
    osm_id: int | None = Field(default=None, ge=1)
    name: NonEmptyStr
    name_local: str | None = None
    category: str = Field(pattern=r"^[a-z_]+$")
    location: GeoPoint
    indoor_outdoor: IndoorOutdoor
    estimated_visit_duration_min: int = Field(ge=1, le=1440)
    opening_hours: str | None = None
    description: str | None = None
    osm_fee: str | None = None
    osm_charge: str | None = None
    wikidata: str | None = None
    estimated_price_min: Decimal | None = Field(default=None, ge=0)
    estimated_price_max: Decimal | None = Field(default=None, ge=0)
    currency: CurrencyCode
    price_source: str | None = None
    price_last_updated: date | None = None
    source: NonEmptyStr
    last_updated: date

    @model_validator(mode="after")
    def _check_price_fields(self) -> "SeedPlace":
        prices = (self.estimated_price_min, self.estimated_price_max)
        if (prices[0] is None) != (prices[1] is None):
            raise ValueError("set both estimated_price_min and estimated_price_max, or neither")
        if self.has_price and not (self.price_source and self.price_last_updated):
            raise ValueError("a price needs price_source and price_last_updated")
        return self

    @property
    def has_price(self) -> bool:
        return self.estimated_price_min is not None


class SeedPriceEstimate(DomainModel):
    """A typical price. Amounts may still be ``null`` in a fresh template."""

    city_id: int = Field(ge=1)
    city_name: str
    kind: PriceKind
    tier: PriceTier
    unit: PriceUnit
    amount_min: Decimal | None = Field(default=None, ge=0)
    amount_expected: Decimal | None = Field(default=None, ge=0)
    amount_max: Decimal | None = Field(default=None, ge=0)
    currency: CurrencyCode
    source: str | None = None
    last_updated: date | None = None

    @model_validator(mode="after")
    def _check_amount_fields(self) -> "SeedPriceEstimate":
        amounts = (self.amount_min, self.amount_expected, self.amount_max)
        filled = sum(amount is not None for amount in amounts)
        if filled not in (0, 3):
            raise ValueError("set all of amount_min, amount_expected and amount_max, or none")
        if filled and not (self.source and self.last_updated):
            raise ValueError("amounts need a source and last_updated")
        return self

    @property
    def has_amounts(self) -> bool:
        return self.amount_min is not None

    @property
    def key(self) -> tuple[int, str, str, str]:
        return (self.city_id, self.kind.value, self.tier.value, self.unit.value)


# --- read / write --------------------------------------------------------------------------------


def load_seed_file(path: Path, model: type[ModelT]) -> list[ModelT]:
    """Parse a JSON array of ``model`` records. Errors name the file, index and field."""
    if not path.exists():
        raise SeedFileError(f"{path.name}: file not found in {path.parent}")
    try:
        return TypeAdapter(list[model]).validate_json(path.read_bytes())  # type: ignore[valid-type]
    except ValidationError as exc:
        error = exc.errors()[0]
        location = "".join(f"[{p}]" if isinstance(p, int) else f".{p}" for p in error["loc"])
        more = f" (and {exc.error_count() - 1} more errors)" if exc.error_count() > 1 else ""
        raise SeedFileError(f"{path.name}{location}: {error['msg']}{more}") from exc


def write_seed_file(path: Path, records: Sequence[DomainModel]) -> None:
    """Write records as pretty UTF-8 JSON, atomically. The caller decides the record order."""
    data = [record.model_dump(mode="json") for record in records]
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    tmp_path = path.with_name(path.name + ".tmp")
    tmp_path.write_text(text, encoding="utf-8")
    os.replace(tmp_path, path)
