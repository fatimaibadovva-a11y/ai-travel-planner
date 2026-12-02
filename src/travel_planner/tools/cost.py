"""estimate_cost and validate_budget: all money maths in Python with Decimal, never by the LLM.

Cost rules (sample data, all amounts are estimates):
- accommodation = hotel price_max × nights × rooms, one room per 2 travelers (rounded up)
- meals = average restaurant price_max × travelers × MEALS_PER_DAY × days
  (restaurants in the plan; if none, all restaurants of the city)
- activities = price_max × travelers for every attraction in the plan
- transport = road km between consecutive places of each day × TAXI_PRICE_PER_KM
"""

import math
import sqlite3
from collections.abc import Callable, Mapping
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal

from langchain_core.tools import tool
from pydantic import BaseModel, Field

from travel_planner.config import load_settings
from travel_planner.db.repositories import PlaceRepository
from travel_planner.domain import ErrorCode, Place, TripPlan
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


Leg = tuple[int, int]
LegDistance = tuple[Decimal, bool]  # (km, approximate)


def _money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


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
    rooms = math.ceil(travelers / 2)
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
                description=(
                    f"{hotel.display_name(current_language.get())}: "
                    f"{plan.nights} nights × {rooms} rooms"
                ),
                amount=_money(hotel.estimated_price_max * plan.nights * rooms),
                place_id=hotel.place_id,
            )
        )

    plan_items = [item for day in plan.days for item in day.items]
    restaurants = [
        places[i.place_id] for i in plan_items if places[i.place_id].category == "restaurant"
    ]
    pool = restaurants or city_restaurants
    if not pool:
        raise ToolCallError(ErrorCode.NOT_FOUND, f"No restaurant prices known for {plan.city}.")
    average = sum((p.estimated_price_max for p in pool), Decimal(0)) / len(pool)
    items.append(
        CostItem(
            category="meals",
            description=f"{meals_per_day} meals/day × {len(plan.days)} days × {travelers} "
            f"travelers at {_money(average)} average",
            amount=_money(average * travelers * meals_per_day * len(plan.days)),
        )
    )

    for item in plan_items:
        place = places[item.place_id]
        if place.category == "attraction":
            items.append(
                CostItem(
                    category="activities",
                    description=f"{place.display_name(current_language.get())} × {travelers}",
                    amount=_money(place.estimated_price_max * travelers),
                    place_id=place.place_id,
                )
            )

    total_km, approximate = Decimal(0), False
    for day in plan.days:
        ordered = day.ordered_items
        for a, b in zip(ordered, ordered[1:], strict=False):
            km, approx = legs[(a.place_id, b.place_id)]
            total_km += km
            approximate = approximate or approx
    items.append(
        CostItem(
            category="transport",
            description=f"taxi {_money(total_km)} km × {taxi_price_per_km}/km",
            amount=_money(total_km * taxi_price_per_km),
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
        currency=currencies.pop() if currencies else "",
        transport_approximate=approximate,
        items=items,
    )


def leg_distances(
    plan: TripPlan, measure: Callable[[int, int], LegDistance] | None = None
) -> dict[Leg, LegDistance]:
    """Road km for each consecutive pair of places in a day (OSRM, or labelled fallback)."""

    def default_measure(a: int, b: int) -> LegDistance:
        result = measure_distance(DistanceInput(from_place_id=a, to_place_id=b))
        return Decimal(str(result.distance_km)), result.approximate

    measure = measure or default_measure
    legs: dict[Leg, LegDistance] = {}
    for day in plan.days:
        ordered = day.ordered_items
        for a, b in zip(ordered, ordered[1:], strict=False):
            if (a.place_id, b.place_id) not in legs:
                legs[(a.place_id, b.place_id)] = measure(a.place_id, b.place_id)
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
