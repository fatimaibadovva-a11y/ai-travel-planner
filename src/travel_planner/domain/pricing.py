"""Typical price estimates per city, used by the cost estimator."""

from datetime import date
from decimal import Decimal
from enum import StrEnum

from pydantic import Field, model_validator

from travel_planner.domain.common import AccommodationTier, CurrencyCode, DomainModel, NonEmptyStr

PriceTier = AccommodationTier
"""Price tiers (budget / mid_range / upscale) apply to meals and transport too, not only lodging."""


class PriceKind(StrEnum):
    ACCOMMODATION = "accommodation"
    MEAL = "meal"
    LOCAL_TRANSPORT = "local_transport"
    INTERCITY_TRANSPORT = "intercity_transport"


class PriceUnit(StrEnum):
    PER_NIGHT = "per_night"
    PER_MEAL = "per_meal"
    PER_RIDE = "per_ride"
    PER_KM = "per_km"


ALLOWED_UNITS: dict[PriceKind, frozenset[PriceUnit]] = {
    PriceKind.ACCOMMODATION: frozenset({PriceUnit.PER_NIGHT}),
    PriceKind.MEAL: frozenset({PriceUnit.PER_MEAL}),
    PriceKind.LOCAL_TRANSPORT: frozenset({PriceUnit.PER_RIDE, PriceUnit.PER_KM}),
    PriceKind.INTERCITY_TRANSPORT: frozenset({PriceUnit.PER_KM}),
}


class PriceEstimate(DomainModel):
    """A typical price range. Always an estimate, with its source and date."""

    city_id: int = Field(ge=1)
    kind: PriceKind
    tier: PriceTier
    unit: PriceUnit
    amount_min: Decimal = Field(ge=0)
    amount_expected: Decimal = Field(ge=0)
    amount_max: Decimal = Field(ge=0)
    currency: CurrencyCode
    source: NonEmptyStr
    last_updated: date

    @model_validator(mode="after")
    def _check(self) -> "PriceEstimate":
        if not self.amount_min <= self.amount_expected <= self.amount_max:
            raise ValueError("amounts must satisfy amount_min <= amount_expected <= amount_max")
        if self.unit not in ALLOWED_UNITS[self.kind]:
            allowed = ", ".join(sorted(ALLOWED_UNITS[self.kind]))
            raise ValueError(f"unit '{self.unit}' is not valid for '{self.kind}'; use: {allowed}")
        return self
