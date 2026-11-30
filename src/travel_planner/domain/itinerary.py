"""The day-by-day itinerary: items inside days inside an itinerary."""

from datetime import date, time, timedelta

from pydantic import Field, model_validator

from travel_planner.domain.common import DomainModel, ItemKind, NonEmptyStr, Timezone
from travel_planner.domain.cost import CostBreakdown
from travel_planner.domain.route import RouteLeg
from travel_planner.domain.weather import WeatherDay


class ItineraryItem(DomainModel):
    """One scheduled entry in a day, in the local time of the day's city."""

    kind: ItemKind
    title: NonEmptyStr
    place_id: int | None = Field(default=None, ge=1)
    """Database place. Required for activities, so the planner can only use real places."""

    start_time: time
    end_time: time
    route_from_previous: RouteLeg | None = None
    notes: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def _check_item(self) -> "ItineraryItem":
        if self.end_time <= self.start_time:
            raise ValueError(
                f"item '{self.title}' ends at {self.end_time}, which is not after "
                f"its start time {self.start_time}"
            )
        if self.kind is ItemKind.ACTIVITY and self.place_id is None:
            raise ValueError(f"activity '{self.title}' must reference a place_id from the database")
        return self


class ItineraryDay(DomainModel):
    """One day of the trip, in one city."""

    day_number: int = Field(ge=1)
    date: date
    city: NonEmptyStr
    timezone: Timezone
    items: tuple[ItineraryItem, ...] = ()
    weather: WeatherDay | None = None

    @model_validator(mode="after")
    def _check_day(self) -> "ItineraryDay":
        for previous, current in zip(self.items, self.items[1:], strict=False):
            if current.start_time < previous.end_time:
                raise ValueError(
                    f"day {self.day_number}: '{current.title}' starts at {current.start_time}, "
                    f"before '{previous.title}' ends at {previous.end_time}; "
                    "items must be in time order without overlap"
                )
        if self.weather is not None and self.weather.date != self.date:
            raise ValueError(
                f"day {self.day_number} is {self.date} but its weather is for {self.weather.date}"
            )
        return self


class Itinerary(DomainModel):
    """A complete plan: consecutive days numbered from 1, plus its cost breakdown."""

    days: tuple[ItineraryDay, ...] = Field(min_length=1)
    cost_breakdown: CostBreakdown | None = None

    @model_validator(mode="after")
    def _check_days(self) -> "Itinerary":
        first_date = self.days[0].date
        for index, day in enumerate(self.days):
            expected_number = index + 1
            expected_date = first_date + timedelta(days=index)
            if day.day_number != expected_number:
                raise ValueError(
                    f"day at position {expected_number} has day_number {day.day_number}; "
                    "days must be numbered 1, 2, 3, ... in order"
                )
            if day.date != expected_date:
                raise ValueError(
                    f"day {day.day_number} has date {day.date}, expected {expected_date}; "
                    "days must be consecutive"
                )
        return self

    def get_day(self, day_number: int) -> ItineraryDay:
        """Return the day with this number, or raise ``KeyError`` with a helpful message."""
        if not 1 <= day_number <= len(self.days):
            raise KeyError(
                f"day {day_number} does not exist; this itinerary has days 1 to {len(self.days)}"
            )
        return self.days[day_number - 1]
