"""The simple trip plan used by the agent: which place on which day, in which order and time slot.

Places are referenced only by ``place_id`` (from ``search_places``). Times and costs are not stored
here; costs are always computed in Python from the plan.
"""

from datetime import date, timedelta
from enum import StrEnum

from pydantic import Field, model_validator

from travel_planner.domain.common import DomainModel, NonEmptyStr


class TimeSlot(StrEnum):
    MORNING = "morning"
    AFTERNOON = "afternoon"
    EVENING = "evening"


class PlanItem(DomainModel):
    place_id: int = Field(ge=1)
    day: int = Field(ge=1)
    order: int = Field(ge=0)
    time_slot: TimeSlot


class DayPlan(DomainModel):
    day_number: int = Field(ge=1)
    items: tuple[PlanItem, ...] = ()
    skipped_meals: int = Field(default=0, ge=0)
    """Meals the user removed from this day; they are not counted as "other meals" either."""

    @model_validator(mode="after")
    def _check_items(self) -> "DayPlan":
        wrong_day = [item.place_id for item in self.items if item.day != self.day_number]
        if wrong_day:
            raise ValueError(f"items {wrong_day} do not belong to day {self.day_number}")
        orders = [item.order for item in self.items]
        if len(orders) != len(set(orders)):
            raise ValueError(f"day {self.day_number} has duplicate item order values")
        return self

    @property
    def ordered_items(self) -> tuple[PlanItem, ...]:
        return tuple(sorted(self.items, key=lambda item: item.order))


class TripPlan(DomainModel):
    city: NonEmptyStr
    start_date: date
    hotel_place_id: int | None = Field(default=None, ge=1)
    days: tuple[DayPlan, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _check_days(self) -> "TripPlan":
        numbers = [day.day_number for day in self.days]
        if numbers != list(range(1, len(self.days) + 1)):
            raise ValueError(f"days must be numbered 1..{len(self.days)} in order, got {numbers}")
        return self

    @property
    def nights(self) -> int:
        """A trip of N days has N - 1 nights (e.g. 3 days → 2 nights)."""
        return len(self.days) - 1

    @property
    def end_date(self) -> date:
        return self.start_date + timedelta(days=len(self.days) - 1)

    def place_ids(self) -> set[int]:
        ids = {item.place_id for day in self.days for item in day.items}
        if self.hotel_place_id is not None:
            ids.add(self.hotel_place_id)
        return ids
