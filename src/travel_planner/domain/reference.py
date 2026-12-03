"""Reference data: currencies, countries and cities."""

from datetime import date

from pydantic import Field, model_validator

from travel_planner.domain.common import (
    CountryCode,
    CurrencyCode,
    DomainModel,
    GeoPoint,
    NonEmptyStr,
    Timezone,
)


class Currency(DomainModel):
    code: CurrencyCode
    name: NonEmptyStr
    minor_unit: int = Field(ge=0, le=4)
    """Number of decimal places used for amounts, e.g. 2 for AZN and EUR."""


class Country(DomainModel):
    code: CountryCode
    name: NonEmptyStr
    default_currency: CurrencyCode


class BoundingBox(DomainModel):
    min_lat: float = Field(ge=-90, le=90)
    max_lat: float = Field(ge=-90, le=90)
    min_lon: float = Field(ge=-180, le=180)
    max_lon: float = Field(ge=-180, le=180)

    @model_validator(mode="after")
    def _check_order(self) -> "BoundingBox":
        if self.min_lat >= self.max_lat or self.min_lon >= self.max_lon:
            raise ValueError("bounding box minimums must be smaller than its maximums")
        return self

    def contains(self, point: GeoPoint) -> bool:
        return (
            self.min_lat <= point.lat <= self.max_lat and self.min_lon <= point.lon <= self.max_lon
        )


class City(DomainModel):
    city_id: int = Field(ge=1)
    country_code: CountryCode
    name: NonEmptyStr
    """Canonical English name, e.g. ``Sheki``. Other spellings are stored as aliases."""

    name_az: NonEmptyStr | None = None
    """Azerbaijani name, e.g. ``Şəki``; ``None`` means use ``name``."""

    location: GeoPoint
    timezone: Timezone
    bbox: BoundingBox
    source: NonEmptyStr
    last_updated: date

    def display_name(self, language: str) -> str:
        """The name to show for a request in ``language`` ("az" or "en")."""
        return self.name_az if language == "az" and self.name_az else self.name

    @model_validator(mode="after")
    def _check_location_in_bbox(self) -> "City":
        if not self.bbox.contains(self.location):
            raise ValueError(f"city centre of '{self.name}' is outside its bounding box")
        return self
