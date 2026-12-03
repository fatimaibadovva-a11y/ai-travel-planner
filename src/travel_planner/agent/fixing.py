"""Which places to swap when a plan is over budget.

Every possible swap (hotel, each restaurant, each attraction) gets an estimated saving: the price
for the group plus the taxi rides to its neighbours (straight line × detour factor). The estimate
only ranks the options; the graph keeps a swap only if the real cost estimate goes down. Nothing is
ever removed from the plan.
"""

import math
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass

from travel_planner.domain import Place, TripPlan
from travel_planner.tools.cost import TransportRules, hotel_rooms, stay_hotel_id
from travel_planner.tools.distance import DETOUR_FACTOR, haversine_km

MAX_SWAPS_PER_ROUND = 4


@dataclass(frozen=True)
class Swap:
    category: str
    old: Place
    new: Place
    day_number: int | None  # None = the hotel
    saving: float


def apply_swap(plan: TripPlan, swap: Swap) -> TripPlan:
    """Replace the hotel, or one place on one day; order and time slots stay."""
    if swap.day_number is None:
        return plan.model_copy(update={"hotel_place_id": swap.new.place_id})
    days = tuple(
        day.model_copy(
            update={
                "items": tuple(
                    item.model_copy(update={"place_id": swap.new.place_id})
                    if item.place_id == swap.old.place_id
                    else item
                    for item in day.items
                )
            }
        )
        if day.day_number == swap.day_number
        else day
        for day in plan.days
    )
    return plan.model_copy(update={"days": days})


def ranked_swaps(
    plan: TripPlan,
    places: Mapping[int, Place],
    candidates: Iterable[Place],
    travelers: int,
    rules: TransportRules,
    meals_per_day: int,
    bad_days: Collection[int],
    known_km: Mapping[tuple[int, int], float] | None = None,
) -> list[Swap]:
    """The best swap for every part of the plan, biggest estimated saving first.

    ``known_km``: road distances already measured for the rides of the plan. With them a place that
    is far by road, but not by air, is recognised.
    """
    known_km = known_km or {}
    pool = list(candidates)
    used = plan.place_ids()
    hotel_id = stay_hotel_id(plan)
    hotel = places[hotel_id] if hotel_id else None
    cars = math.ceil(travelers / rules.taxi_seats)

    def ride(a: Place | None, b: Place | None, bad: bool) -> float:
        if a is None or b is None or a.place_id == b.place_id:
            return 0.0
        straight = haversine_km(a.location, b.location) * DETOUR_FACTOR
        km = known_km.get((a.place_id, b.place_id), straight)
        limit = rules.walk_max_km_bad_weather if bad else rules.walk_max_km
        return 0.0 if km <= float(limit) else km * float(rules.taxi_price_per_km) * cars

    def best(old: Place, options: Iterable[Place], cost: dict[int, float]) -> tuple[Place, float]:
        new = min(options, key=lambda p: (cost[p.place_id], p.place_id), default=old)
        return new, cost[old.place_id] - cost[new.place_id]

    swaps: list[Swap] = []
    if hotel:

        def stay(place: Place) -> float:
            total = float(place.estimated_price_max) * plan.nights * hotel_rooms(travelers)
            for day in plan.days:
                stops = [places[i.place_id] for i in day.ordered_items]
                bad = day.day_number in bad_days
                if stops:
                    total += ride(place, stops[0], bad) + ride(stops[-1], place, bad)
            return total

        hotels = [p for p in pool if p.category == "hotel"]
        cost = {p.place_id: stay(p) for p in [hotel, *hotels]}
        new, saving = best(hotel, hotels, cost)
        swaps.append(Swap("hotel", hotel, new, None, saving))

    for day in plan.days:
        stops = [places[i.place_id] for i in day.ordered_items]
        bad = day.day_number in bad_days
        in_day = {p.place_id for p in stops}
        restaurants = sum(p.category == "restaurant" for p in stops)
        for index, old in enumerate(stops):
            if old.category not in ("restaurant", "attraction"):
                continue
            before = stops[index - 1] if index else hotel
            after = stops[index + 1] if index + 1 < len(stops) else hotel
            # The other meals of a day are priced at the average of its restaurants.
            meals = max(meals_per_day, restaurants) / restaurants if restaurants else 1
            weight = travelers * (meals if old.category == "restaurant" else 1)

            def visit(
                place: Place,
                before: Place | None = before,
                after: Place | None = after,
                weight: float = weight,
                bad: bool = bad,
            ) -> float:
                price = float(place.estimated_price_max) * weight
                return price + ride(before, place, bad) + ride(place, after, bad)

            same = [p for p in pool if p.category == old.category and p.place_id not in in_day]
            outdoor = old.indoor_outdoor.value == "outdoor"
            if bad and old.category == "attraction" and not outdoor:  # never worse for the weather
                same = [p for p in same if p.indoor_outdoor.value != "outdoor"]
            cost = {p.place_id: visit(p) for p in [old, *same]}
            new, saving = best(old, [p for p in same if p.place_id not in used], cost)
            if saving <= 0 and old.category == "restaurant":
                # No unused restaurant is cheaper: a cheap one from another day may come again.
                new, saving = best(old, same, cost)
            swaps.append(Swap(old.category, old, new, day.day_number, saving))
    return sorted((s for s in swaps if s.saving > 0), key=lambda s: -s.saving)
