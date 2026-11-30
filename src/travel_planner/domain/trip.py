"""The user's travel request, after it has been fully extracted and validated."""

from datetime import date

from pydantic import Field, model_validator

from travel_planner.domain.common import (
    AccommodationTier,
    CountryCode,
    DomainModel,
    LanguageCode,
    Mobility,
    Money,
    NonEmptyStr,
    Pace,
)

MAX_TRIP_DAYS = 30
MAX_TRAVELERS = 50


class DestinationRequest(DomainModel):
    """One destination as the user named it. It is resolved to a database city later."""

    city: NonEmptyStr
    country_code: CountryCode | None = None


class TripRequest(DomainModel):
    """A complete, validated trip request.

    Essential fields (destinations, dates, travelers, budget + currency) have no defaults.
    A request with missing essentials is represented by a separate draft model in the agent layer.
    """

    destinations: tuple[DestinationRequest, ...] = Field(min_length=1)
    """Ordered list of destinations; more than one means a multi-city trip."""

    start_date: date
    end_date: date
    travelers: int = Field(ge=1, le=MAX_TRAVELERS)
    budget: Money
    interests: tuple[NonEmptyStr, ...] = ()
    pace: Pace = Pace.MODERATE
    accommodation_tier: AccommodationTier | None = None
    food_preferences: tuple[NonEmptyStr, ...] = ()
    mobility: Mobility = Mobility.FULL
    includes_outbound_transport: bool = False
    """Whether the budget must also cover travel to the first and from the last destination (D4)."""

    language: LanguageCode
    """Language the user wrote in; replies use the same language."""

    @model_validator(mode="after")
    def _check_consistency(self) -> "TripRequest":
        if self.end_date < self.start_date:
            raise ValueError(
                f"end_date {self.end_date} is before start_date {self.start_date}; "
                "the trip must end on or after the day it starts"
            )
        if self.duration_days > MAX_TRIP_DAYS:
            raise ValueError(
                f"trip is {self.duration_days} days long; the maximum is {MAX_TRIP_DAYS} days"
            )
        if self.budget.amount <= 0:
            raise ValueError("budget amount must be greater than zero")
        return self

    @property
    def duration_days(self) -> int:
        """Number of calendar days, counting both the start and the end date."""
        return (self.end_date - self.start_date).days + 1
