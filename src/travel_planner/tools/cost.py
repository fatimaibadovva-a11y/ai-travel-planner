"""estimate_cost and validate_budget: all money maths in Python with Decimal, never by the LLM.

Cost rules (sample data, all amounts are estimates):
- accommodation = hotel price_max × nights × rooms, one room per 2 travelers (rounded up)
- meals, per day = price_max × travelers for each restaurant in the plan, plus the remaining meals
  (up to MEALS_PER_DAY minus the meals the user removed from that day). Unless the day opens at a
  restaurant (that is its breakfast), the first of them is breakfast: included in the hotel price on
  a trip with nights, otherwise priced at the cheapest restaurant of the city. The others are priced
  at that day's average restaurant price (if none, the city average)
- activities = price_max × travelers for every attraction in the plan
- transport, for every ride of a day (hotel → first stop, between stops, last stop → hotel; no hotel
  rides on a trip without nights); the mode is chosen by code:
  - walk: up to WALK_MAX_KM of road (WALK_MAX_KM_BAD_WEATHER on bad-weather days), costs nothing
  - taxi: km × TAXI_PRICE_PER_KM, rounded, × cars (one car per TAXI_SEATS travelers)
  - public: PUBLIC_TRANSPORT_FARE × travelers; only if a fare is set, only when the budget fixer
    asks for it, and only where it is cheaper than the taxi
- not included: travel to and from the destination city

Every amount is worked out per day, so day totals + accommodation = trip total exactly, and changing
one day never changes the cost of another day.
"""

import math
import sqlite3
from collections.abc import Callable, Collection, Mapping
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal, NamedTuple

from langchain_core.tools import tool
from pydantic import BaseModel, Field

from travel_planner.config import Settings, load_settings
from travel_planner.db.repositories import PlaceRepository
from travel_planner.domain import DayPlan, ErrorCode, Place, TimeSlot, TripPlan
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


TransportMode = Literal["walk", "public", "taxi"]


class LegCost(BaseModel):
    """One ride of a day. ``mode`` is chosen by code from the distance, weather and group size."""

    mode: TransportMode
    distance_km: Decimal
    duration_min: int
    approximate: bool
    """Distance from the straight-line fallback, or a public-transport time (always a guess)."""

    fallback: bool = False
    """The distance did not come from OSRM."""

    method: Literal["osrm", "haversine"] = "osrm"
    """Where the distance came from; "haversine" is the labelled straight-line fallback."""

    cars: int = 0
    travelers_paid: int = 0
    """Travelers the amount covers: 0 when walking, otherwise the whole group."""

    amount: Decimal


class DayCost(BaseModel):
    day_number: int
    legs: list[LegCost]
    """Rides between consecutive stops, in order."""

    from_hotel: LegCost | None = None
    to_hotel: LegCost | None = None
    other_meals: int
    """Paid meals of the day that are not a restaurant in the plan."""

    breakfast_included: bool = False
    """Breakfast is in the hotel price (trips with nights), so it is not counted."""

    other_meals_amount: Decimal
    total: Decimal

    def rides(self) -> list[LegCost]:
        """Every ride of the day in order, hotel rides included."""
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


class TransportRules(NamedTuple):
    """Sample values from ``.env``; no price is written in code."""

    taxi_price_per_km: Decimal
    taxi_seats: int = 4
    walk_max_km: Decimal = Decimal("1.5")
    walk_max_km_bad_weather: Decimal = Decimal("0.5")
    walk_speed_kmh: Decimal = Decimal("4.5")
    public_fare: Decimal | None = None
    public_time_factor: Decimal = Decimal("1.5")


def transport_rules(settings: Settings) -> TransportRules:
    return TransportRules(
        taxi_price_per_km=settings.taxi_price_per_km,
        taxi_seats=settings.taxi_seats,
        walk_max_km=settings.walk_max_km,
        walk_max_km_bad_weather=settings.walk_max_km_bad_weather,
        walk_speed_kmh=settings.walk_speed_kmh,
        public_fare=settings.public_transport_fare,
        public_time_factor=settings.public_transport_time_factor,
    )


def leg_cost(
    leg: LegDistance, travelers: int, rules: TransportRules, bad_weather: bool, use_public: bool
) -> LegCost:
    """Choose the mode of one ride and price it."""
    common = {
        "distance_km": leg.km,
        "fallback": leg.approximate,
        "method": "haversine" if leg.approximate else "osrm",
    }
    if leg.km <= (rules.walk_max_km_bad_weather if bad_weather else rules.walk_max_km):
        return LegCost(
            mode="walk",
            duration_min=math.ceil(leg.km / rules.walk_speed_kmh * 60),
            approximate=leg.approximate,
            amount=_money(Decimal(0)),
            **common,
        )
    cars = math.ceil(travelers / rules.taxi_seats)
    taxi = _money(leg.km * rules.taxi_price_per_km) * cars
    if use_public and rules.public_fare is not None:
        fare = _money(rules.public_fare * travelers)
        if fare < taxi:
            return LegCost(
                mode="public",
                duration_min=math.ceil(leg.minutes * rules.public_time_factor),
                approximate=True,
                travelers_paid=travelers,
                amount=fare,
                **common,
            )
    return LegCost(
        mode="taxi",
        duration_min=leg.minutes,
        approximate=leg.approximate,
        cars=cars,
        travelers_paid=travelers,
        amount=taxi,
        **common,
    )


COST_TEXT = {
    "az": {
        "hotel": "{name}: {nights} gecə × {rooms} otaq",
        "meals": "{meals} yemək/gün × {days} gün × {travelers} nəfər",
        "breakfast": " (səhər yeməyi otelin qiymətinə daxildir)",
        "activity": "{name} × {travelers} nəfər",
        "taxi": "taksi {km} km × {rate} {currency}/km",
        "taxi_cars": "taksi {km} km × {rate} {currency}/km × {cars} maşın",
        "walk": "piyada {km} km",
        "public": "ictimai nəqliyyat: {rides} gediş × {rate} {currency} × {travelers} nəfər",
    },
    "en": {
        "hotel": "{name}: {nights} night{s_nights} × {rooms} room{s_rooms}",
        "meals": "{meals} meals/day × {days} day{s_days} × {travelers} {people}",
        "breakfast": " (breakfast is included in the hotel price)",
        "activity": "{name} × {travelers} {people}",
        "taxi": "taxi {km} km × {rate} {currency}/km",
        "taxi_cars": "taxi {km} km × {rate} {currency}/km × {cars} cars",
        "walk": "on foot {km} km",
        "public": "public transport: {rides} ride{s_rides} × {rate} {currency} × {travelers} "
        "{people}",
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


def is_breakfast_stop(index: int, place: Place, slot: TimeSlot) -> bool:
    """A restaurant that opens the day in the morning slot is that day's breakfast."""
    return index == 0 and slot is TimeSlot.MORNING and place.category == "restaurant"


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
    transport: TransportRules,
    bad_weather_days: Collection[int] = (),
    use_public_transport: bool = False,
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

    def ride(pair: Leg, day_number: int) -> LegCost:
        bad = day_number in bad_weather_days
        return leg_cost(legs[pair], travelers, transport, bad, use_public_transport)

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
        cheapest = min(p.estimated_price_max for p in (city_restaurants or pool))
        unplanned = max(meals_per_day - day.skipped_meals - len(restaurants), 0)
        has_breakfast = any(
            is_breakfast_stop(index, place, item.time_slot)
            for index, (place, item) in enumerate(zip(stops, day.ordered_items, strict=True))
        )
        breakfast_missing = unplanned > 0 and not has_breakfast
        breakfast_included = plan.nights > 0 and breakfast_missing
        other_meals = unplanned - breakfast_included
        breakfast = cheapest * travelers if breakfast_missing and plan.nights == 0 else Decimal(0)
        later_meals = unplanned - breakfast_missing
        other_meals_amount = _money(breakfast + average * travelers * later_meals)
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
            ride((start.place_id, end.place_id), day.day_number)
            for start, end in zip(stops, stops[1:], strict=False)
        ]
        first, last = hotel_rides(plan, day)
        days.append(
            DayCost(
                day_number=day.day_number,
                legs=day_legs,
                from_hotel=ride(first, day.day_number) if first else None,
                to_hotel=ride(last, day.day_number) if last else None,
                other_meals=other_meals,
                breakfast_included=breakfast_included,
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
            )
            + (cost_text("breakfast") if any(d.breakfast_included for d in days) else ""),
            amount=_money(meals_total),
        )
    )
    items += activities
    items += _transport_items(all_legs, transport, travelers, currency)

    def subtotal(category: str) -> Decimal:
        return sum((i.amount for i in items if i.category == category), Decimal(0))

    return CostEstimate(
        accommodation=subtotal("accommodation"),
        meals=subtotal("meals"),
        activities=subtotal("activities"),
        transport=subtotal("transport"),
        total=sum((i.amount for i in items), Decimal(0)),
        currency=currency,
        transport_approximate=any(leg.fallback for leg in all_legs),
        items=items,
        days=days,
    )


def _transport_items(
    legs: list[LegCost], rules: TransportRules, travelers: int, currency: str
) -> list[CostItem]:
    """One cost row per mode that is used (a trip without rides gets one row of 0)."""
    items = []
    for mode in ("taxi", "public", "walk"):
        rides = [leg for leg in legs if leg.mode == mode]
        if not rides and (mode != "taxi" or legs):
            continue
        cars = max((leg.cars for leg in rides), default=1)
        items.append(
            CostItem(
                category="transport",
                description=cost_text(
                    "taxi_cars" if mode == "taxi" and cars > 1 else mode,
                    km=_money(sum((leg.distance_km for leg in rides), Decimal(0))),
                    rate=rules.public_fare if mode == "public" else rules.taxi_price_per_km,
                    currency=currency,
                    cars=cars,
                    rides=len(rides),
                    travelers=travelers,
                ),
                amount=_money(sum((leg.amount for leg in rides), Decimal(0))),
            )
        )
    return items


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
    bad_weather_days: list[int] = Field(
        default_factory=list, description="Day numbers with bad weather: less walking."
    )
    use_public_transport: bool = Field(
        default=False, description="Use public transport where it is cheaper (needs a set fare)."
    )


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
        transport_rules(settings),
        args.bad_weather_days,
        args.use_public_transport,
    )


@tool("estimate_cost", args_schema=EstimateCostInput)
def estimate_cost(
    plan: TripPlan,
    travelers: int,
    bad_weather_days: list[int] | None = None,
    use_public_transport: bool = False,
) -> dict[str, Any]:
    """Calculate the estimated trip cost (accommodation, meals, activities, transport, total).

    Use this after every plan change; never add up prices yourself. All prices are sample
    estimates, so the answer must say so.
    """
    args = EstimateCostInput(
        plan=plan,
        travelers=travelers,
        bad_weather_days=bad_weather_days or [],
        use_public_transport=use_public_transport,
    )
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
