"""estimate_cost and validate_budget: all money maths in Python with Decimal, never by the LLM.

Cost rules (sample data, all amounts are estimates):
- accommodation = hotel price_max × nights × rooms, one room per 2 travelers (rounded up)
- meals, per day = price_max × travelers for each restaurant in the plan, plus the remaining meals
  (up to MEALS_PER_DAY) at that day's average restaurant price (if none, the city average)
- activities = price_max × travelers for every attraction in the plan
- transport = road km × TAXI_PRICE_PER_KM, rounded per leg, for every taxi ride of a day: hotel →
  first stop, between consecutive stops, last stop → hotel (no hotel rides on a trip without nights)
- not included: travel to and from the destination city

Every amount is worked out per day, so day totals + accommodation = trip total exactly, and changing
one day never changes the cost of another day.
"""

import math
import sqlite3
from collections.abc import Callable, Mapping
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal, NamedTuple

from langchain_core.tools import tool
from pydantic import BaseModel, Field

from travel_planner.config import load_settings
from travel_planner.db.repositories import PlaceRepository
from travel_planner.domain import DayPlan, ErrorCode, Place, TripPlan
from travel_planner.tools._base import (
    ToolCallError,
    current_language,
    open_db,
    resolve_city,
    run_tool,
)
from travel_planner.tools.distance import DistanceInput, measure_distance

CENT = Decimal("0.01")
CostCategory = Literal["accommodation", "meals", "activities", "transport"]


class CostItem(BaseModel):
    category: CostCategory
    description: str
    amount: Decimal
    place_id: int | None = None


class LegCost(BaseModel):
    """One taxi ride of a day."""

    distance_km: Decimal
    duration_min: int
    approximate: bool
    amount: Decimal


class DayCost(BaseModel):
    day_number: int
    legs: list[LegCost]
    """Rides between consecutive stops, in order."""

    from_hotel: LegCost | None = None
    to_hotel: LegCost | None = None
    other_meals: int
    """Meals of the day that are not a restaurant in the plan (e.g. breakfast)."""

    other_meals_amount: Decimal
    total: Decimal

    def rides(self) -> list[LegCost]:
        """Every taxi ride of the day in order, hotel rides included."""
        return [leg for leg in (self.from_hotel, *self.legs, self.to_hotel) if leg is not None]


class CostEstimate(BaseModel):
    accommodation: Decimal
    meals: Decimal
    activities: Decimal
    transport: Decimal
    total: Decimal
    currency: str
    is_estimate: bool = True
    transport_approximate: bool = False
    items: list[CostItem]
    days: list[DayCost]


Leg = tuple[int, int]


def stay_hotel_id(plan: TripPlan) -> int | None:
    """The hotel the group sleeps in; ``None`` on a trip without nights."""
    return plan.hotel_place_id if plan.nights > 0 else None


def hotel_rides(plan: TripPlan, day: DayPlan) -> tuple[Leg | None, Leg | None]:
    """(hotel → first stop, last stop → hotel); ``None`` where no ride is needed."""
    hotel, stops = stay_hotel_id(plan), [i.place_id for i in day.ordered_items]
    if hotel is None or not stops:
        return None, None
    return (
        (hotel, stops[0]) if stops[0] != hotel else None,
        (stops[-1], hotel) if stops[-1] != hotel else None,
    )


class LegDistance(NamedTuple):
    km: Decimal
    minutes: int
    approximate: bool


COST_TEXT = {
    "az": {
        "hotel": "{name}: {nights} gecə × {rooms} otaq",
        "meals": "{meals} yemək/gün × {days} gün × {travelers} nəfər",
        "activity": "{name} × {travelers} nəfər",
        "taxi": "taksi {km} km × {rate} {currency}/km",
    },
    "en": {
        "hotel": "{name}: {nights} night{s_nights} × {rooms} room{s_rooms}",
        "meals": "{meals} meals/day × {days} day{s_days} × {travelers} {people}",
        "activity": "{name} × {travelers} {people}",
        "taxi": "taxi {km} km × {rate} {currency}/km",
    },
}


def cost_text(key: str, **values: Any) -> str:
    """A cost description in the request language."""
    plurals = {f"s_{k}": "" if v == 1 else "s" for k, v in values.items()}
    people = "person" if values.get("travelers") == 1 else "people"
    template = COST_TEXT.get(current_language.get(), COST_TEXT["en"])[key]
    return template.format(**values, **plurals, people=people)


def _money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def group_price(place: Place, travelers: int) -> Decimal:
    """Price of one restaurant or attraction visit for the whole group."""
    return _money(place.estimated_price_max * travelers)


def hotel_rooms(travelers: int) -> int:
    return math.ceil(travelers / 2)


def calculate_cost(
    plan: TripPlan,
    travelers: int,
    places: Mapping[int, Place],
    legs: Mapping[Leg, LegDistance],
    city_restaurants: list[Place],
    meals_per_day: int,
    taxi_price_per_km: Decimal,
) -> CostEstimate:
    """Pure calculation from already loaded places and leg distances (easy to test)."""
    unknown = sorted(plan.place_ids() - set(places))
    if unknown:
        raise ToolCallError(ErrorCode.NOT_FOUND, f"Unknown place_id {unknown} in the plan.")
    currencies = {places[pid].currency for pid in plan.place_ids()}
    if len(currencies) > 1:
        raise ToolCallError(
            ErrorCode.INVALID_INPUT, f"Places use different currencies: {currencies}."
        )

    items: list[CostItem] = []
    language = current_language.get()
    rooms = hotel_rooms(travelers)
    if plan.nights > 0:
        if plan.hotel_place_id is None:
            raise ToolCallError(
                ErrorCode.INVALID_INPUT,
                f"The plan has {plan.nights} nights but no hotel_place_id; choose a hotel.",
            )
        hotel = places[plan.hotel_place_id]
        items.append(
            CostItem(
                category="accommodation",
                description=cost_text(
                    "hotel", name=hotel.display_name(language), nights=plan.nights, rooms=rooms
                ),
                amount=_money(hotel.estimated_price_max * plan.nights * rooms),
                place_id=hotel.place_id,
            )
        )

    def ride(pair: Leg) -> LegCost:
        leg = legs[pair]
        return LegCost(
            distance_km=leg.km,
            duration_min=leg.minutes,
            approximate=leg.approximate,
            amount=_money(leg.km * taxi_price_per_km),
        )

    activities: list[CostItem] = []
    days: list[DayCost] = []
    meals_total = Decimal(0)
    for day in plan.days:
        stops = [places[i.place_id] for i in day.ordered_items]
        restaurants = [p for p in stops if p.category == "restaurant"]
        pool = restaurants or city_restaurants
        if not pool:
            raise ToolCallError(ErrorCode.NOT_FOUND, f"No restaurant prices known for {plan.city}.")
        average = sum((p.estimated_price_max for p in pool), Decimal(0)) / len(pool)
        other_meals = max(meals_per_day - len(restaurants), 0)
        other_meals_amount = _money(average * travelers * other_meals)
        meals = sum((group_price(p, travelers) for p in restaurants), other_meals_amount)
        visits = [
            CostItem(
                category="activities",
                description=cost_text(
                    "activity", name=p.display_name(language), travelers=travelers
                ),
                amount=group_price(p, travelers),
                place_id=p.place_id,
            )
            for p in stops
            if p.category == "attraction"
        ]
        day_legs = [
            ride((start.place_id, end.place_id))
            for start, end in zip(stops, stops[1:], strict=False)
        ]
        first, last = hotel_rides(plan, day)
        days.append(
            DayCost(
                day_number=day.day_number,
                legs=day_legs,
                from_hotel=ride(first) if first else None,
                to_hotel=ride(last) if last else None,
                other_meals=other_meals,
                other_meals_amount=other_meals_amount,
                total=sum((i.amount for i in visits), meals),
            )
        )
        days[-1].total += sum((leg.amount for leg in days[-1].rides()), Decimal(0))
        meals_total += meals
        activities += visits

    all_legs = [leg for d in days for leg in d.rides()]
    currency = currencies.pop() if currencies else ""
    items.append(
        CostItem(
            category="meals",
            description=cost_text(
                "meals", meals=meals_per_day, days=len(plan.days), travelers=travelers
            ),
            amount=_money(meals_total),
        )
    )
    items += activities
    items.append(
        CostItem(
            category="transport",
            description=cost_text(
                "taxi",
                km=_money(sum((leg.distance_km for leg in all_legs), Decimal(0))),
                rate=taxi_price_per_km,
                currency=currency,
            ),
            amount=_money(sum((leg.amount for leg in all_legs), Decimal(0))),
        )
    )

    def subtotal(category: str) -> Decimal:
        return sum((i.amount for i in items if i.category == category), Decimal(0))

    return CostEstimate(
        accommodation=subtotal("accommodation"),
        meals=subtotal("meals"),
        activities=subtotal("activities"),
        transport=subtotal("transport"),
        total=sum((i.amount for i in items), Decimal(0)),
        currency=currency,
        transport_approximate=any(leg.approximate for leg in all_legs),
        items=items,
        days=days,
    )


def leg_distances(
    plan: TripPlan, measure: Callable[[int, int], LegDistance] | None = None
) -> dict[Leg, LegDistance]:
    """Road km and minutes of every taxi ride, hotel rides included (OSRM or labelled fallback)."""

    def default_measure(a: int, b: int) -> LegDistance:
        result = measure_distance(DistanceInput(from_place_id=a, to_place_id=b))
        return LegDistance(
            Decimal(str(result.distance_km)), math.ceil(result.duration_min), result.approximate
        )

    measure = measure or default_measure
    legs: dict[Leg, LegDistance] = {}
    for day in plan.days:
        stops = [item.place_id for item in day.ordered_items]
        first, last = hotel_rides(plan, day)
        for pair in (first, *zip(stops, stops[1:], strict=False), last):
            if pair and pair not in legs:
                legs[pair] = measure(*pair)
    return legs


def _city_restaurants(conn: sqlite3.Connection, city_name: str) -> list[Place]:
    city = resolve_city(conn, city_name)
    return PlaceRepository(conn).search(city.city_id, limit=100, categories=["restaurant"])


class EstimateCostInput(BaseModel):
    plan: TripPlan
    travelers: int = Field(ge=1, le=50)


def compute_cost(args: EstimateCostInput) -> CostEstimate:
    settings = load_settings()
    with open_db() as conn:
        places = PlaceRepository(conn).get_many(args.plan.place_ids())
        city_restaurants = _city_restaurants(conn, args.plan.city)
    unknown = sorted(args.plan.place_ids() - set(places))
    if unknown:
        raise ToolCallError(ErrorCode.NOT_FOUND, f"Unknown place_id {unknown} in the plan.")
    return calculate_cost(
        args.plan,
        args.travelers,
        places,
        leg_distances(args.plan),
        city_restaurants,
        settings.meals_per_day,
        settings.taxi_price_per_km,
    )


@tool("estimate_cost", args_schema=EstimateCostInput)
def estimate_cost(plan: TripPlan, travelers: int) -> dict[str, Any]:
    """Calculate the estimated trip cost (accommodation, meals, activities, transport, total).

    Use this after every plan change; never add up prices yourself. All prices are sample
    estimates, so the answer must say so.
    """
    args = EstimateCostInput(plan=plan, travelers=travelers)
    return run_tool("estimate_cost", args, lambda: compute_cost(args))


class ValidateBudgetInput(BaseModel):
    total: Decimal = Field(ge=0, description="Total from estimate_cost.")
    budget: Decimal = Field(gt=0, description="The user's budget.")
    currency: str = Field(min_length=3, max_length=3)
    items: list[CostItem] = Field(default_factory=list, description="Items from estimate_cost.")


class BudgetCheck(BaseModel):
    within_budget: bool
    excess: Decimal
    remaining: Decimal
    currency: str
    top_cost_items: list[CostItem]


def check_budget(args: ValidateBudgetInput) -> BudgetCheck:
    difference = args.budget - args.total
    return BudgetCheck(
        within_budget=difference >= 0,
        excess=_money(max(-difference, Decimal(0))),
        remaining=_money(max(difference, Decimal(0))),
        currency=args.currency.upper(),
        top_cost_items=sorted(args.items, key=lambda item: item.amount, reverse=True)[:3],
    )


@tool("validate_budget", args_schema=ValidateBudgetInput)
def validate_budget(
    total: Decimal, budget: Decimal, currency: str, items: list[CostItem] | None = None
) -> dict[str, Any]:
    """Check whether the estimated total fits the budget and list the 3 most expensive items.

    Use this right after estimate_cost. If within_budget is false, replace the top cost items
    with cheaper places (max 3 rounds) or explain why the budget is not enough.
    """
    args = ValidateBudgetInput(total=total, budget=budget, currency=currency, items=items or [])
    return run_tool("validate_budget", args, lambda: check_budget(args))
