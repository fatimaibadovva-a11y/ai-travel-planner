"""Shared value types, enums and the base model for the domain layer.

The domain layer is the lowest layer: it must not import other travel_planner packages.
"""

from decimal import Decimal
from enum import StrEnum
from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
)


class DomainModel(BaseModel):
    """Base class for all domain models.

    - ``frozen``: instances are immutable, so a partial update cannot modify other days in place.
    - ``extra="forbid"``: unknown fields (e.g. invented by an LLM) are rejected, not dropped.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)


# --- ISO / IANA code types --------------------------------------------------------------------
# Only the *format* is checked here. Whether a code exists in our data (e.g. a supported currency)
# is checked against the database, so no country, currency or language list is hardcoded.


def _normalise_upper(value: object) -> object:
    return value.strip().upper() if isinstance(value, str) else value


def _normalise_lower(value: object) -> object:
    return value.strip().lower() if isinstance(value, str) else value


# Normalisation runs in a BeforeValidator because Pydantic checks ``pattern`` before ``to_upper``.
CurrencyCode = Annotated[
    str, BeforeValidator(_normalise_upper), StringConstraints(pattern=r"^[A-Z]{3}$")
]
"""ISO 4217 alphabetic currency code, e.g. ``AZN``. Lowercase input is normalised to uppercase."""

CountryCode = Annotated[
    str, BeforeValidator(_normalise_upper), StringConstraints(pattern=r"^[A-Z]{2}$")
]
"""ISO 3166-1 alpha-2 country code, e.g. ``AZ``."""

LanguageCode = Annotated[
    str, BeforeValidator(_normalise_lower), StringConstraints(pattern=r"^[a-z]{2}$")
]
"""ISO 639-1 language code, e.g. ``az`` or ``en``."""


def _validate_timezone(value: str) -> str:
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"'{value}' is not a valid IANA timezone, e.g. 'Asia/Baku'") from exc
    return value


Timezone = Annotated[
    str, StringConstraints(strip_whitespace=True), AfterValidator(_validate_timezone)
]
"""IANA timezone name, e.g. ``Asia/Baku``."""

NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
"""A short, non-blank text value such as a name or a label."""


# --- Value objects ----------------------------------------------------------------------------


class Money(DomainModel):
    """An amount in a specific currency. Always ``Decimal``, never ``float``."""

    amount: Decimal = Field(ge=0)
    currency: CurrencyCode


class GeoPoint(DomainModel):
    """WGS 84 coordinates in decimal degrees."""

    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


# --- Enums ------------------------------------------------------------------------------------


class Pace(StrEnum):
    RELAXED = "relaxed"
    MODERATE = "moderate"
    INTENSE = "intense"


class AccommodationTier(StrEnum):
    BUDGET = "budget"
    MID_RANGE = "mid_range"
    UPSCALE = "upscale"


class Mobility(StrEnum):
    FULL = "full"
    LIMITED = "limited"
    WHEELCHAIR = "wheelchair"


class IndoorOutdoor(StrEnum):
    INDOOR = "indoor"
    OUTDOOR = "outdoor"
    MIXED = "mixed"


class PriceStatus(StrEnum):
    """A price is ``estimated`` unless a provider has confirmed it."""

    ESTIMATED = "estimated"
    CONFIRMED = "confirmed"


class CostCategory(StrEnum):
    ACCOMMODATION = "accommodation"
    MEALS = "meals"
    ACTIVITIES = "activities"
    LOCAL_TRANSPORT = "local_transport"
    INTERCITY_TRANSPORT = "intercity_transport"
    OTHER = "other"


class RouteProfile(StrEnum):
    DRIVING = "driving"
    WALKING = "walking"
    CYCLING = "cycling"


class ItemKind(StrEnum):
    ACTIVITY = "activity"
    MEAL = "meal"
    TRANSIT = "transit"
    FREE_TIME = "free_time"


class Severity(StrEnum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"
