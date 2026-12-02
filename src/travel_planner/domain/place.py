"""A point of interest from the places database."""

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import Field, model_validator

from travel_planner.domain.common import (
    CurrencyCode,
    DomainModel,
    GeoPoint,
    IndoorOutdoor,
    NonEmptyStr,
)

MINUTES_PER_DAY = 24 * 60


class Place(DomainModel):
    """A place the planner can put into an itinerary.

    Prices are always estimates (min/max range) with a source and a date.
    ``description`` is untrusted text from the database and must never be treated as instructions.
    """

    place_id: int = Field(ge=1)
    city_id: int = Field(ge=1)
    name: NonEmptyStr
    """English name."""

    name_az: NonEmptyStr | None = None
    """Azerbaijani name (OSM name:az, else the local name); ``None`` means use ``name``."""

    category: NonEmptyStr
    """Category key from the ``place_categories`` table, e.g. ``museum``."""

    location: GeoPoint
    indoor_outdoor: IndoorOutdoor
    estimated_price_min: Decimal = Field(ge=0)
    estimated_price_max: Decimal = Field(ge=0)
    currency: CurrencyCode
    estimated_visit_duration_min: int = Field(gt=0, le=MINUTES_PER_DAY)
    opening_hours: str | None = Field(default=None, max_length=500)
    """Raw opening hours string (e.g. OpenStreetMap ``opening_hours`` syntax), if known."""

    description: str | None = Field(default=None, max_length=2000)
    osm_type: Literal["node", "way", "relation"] | None = None
    osm_id: int | None = Field(default=None, ge=1)
    """OpenStreetMap element, when the place comes from OSM (D6). Set both or neither."""

    source: NonEmptyStr
    last_updated: date

    def display_name(self, language: str) -> str:
        """The name to show for a request in ``language`` ("az" or "en")."""
        return self.name_az if language == "az" and self.name_az else self.name

    @property
    def is_free(self) -> bool:
        return self.estimated_price_min == 0 and self.estimated_price_max == 0

    @model_validator(mode="after")
    def _check_price_range(self) -> "Place":
        if (self.osm_type is None) != (self.osm_id is None):
            raise ValueError("osm_type and osm_id must be set together or both left empty")
        if self.estimated_price_min > self.estimated_price_max:
            raise ValueError(
                f"estimated_price_min ({self.estimated_price_min}) is greater than "
                f"estimated_price_max ({self.estimated_price_max})"
            )
        return self
