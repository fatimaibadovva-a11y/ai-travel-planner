"""The fixer picks swaps by real savings. The Gabala plan is the one gpt-6-luna made on d18f956."""

from collections import Counter
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest

from tests.unit.agent.test_graph import (  # noqa: F401  (env = autouse fixture)
    START,
    env,
    items,
    parsed,
    planning_llm,
    run,
)
from travel_planner.agent.fixing import apply_swap, ranked_swaps
from travel_planner.agent.graph import _load_places
from travel_planner.domain import TripPlan
from travel_planner.tools.cost import TransportRules

# 41-46 are all six restaurants of Gabala, 54 is the free waterfall about 60 road km away.
DAYS = [
    items((52, "morning"), (50, "morning"), (43, "afternoon"), (45, "evening")),
    items(
        (51, "morning"), (44, "afternoon"), (48, "afternoon"), (53, "afternoon"), (46, "evening")
    ),
    items((47, "morning"), (42, "afternoon"), (54, "afternoon"), (41, "evening")),
]
GABALA = {
    "hotel_place_id": 40,
    "days": [{"day_number": i, "items": day} for i, day in enumerate(DAYS, start=1)],
}
RULES = TransportRules(taxi_price_per_km=Decimal("0.8"))


def gabala(budget: int) -> dict[str, Any]:
    llm = planning_llm(budget=budget, plans=[GABALA])
    llm.structured["ParsedRequest"] = [parsed(city="Qəbələ", days=3, budget=budget)]
    for tool in llm.chat[0].tool_calls:
        tool["args"]["city"] = "Gabala"
        if tool["name"] == "get_weather":
            tool["args"]["end_date"] = (START + timedelta(days=2)).isoformat()
    return run(llm, "3 günlük Qəbələ səfəri, 2 nəfər")


def categories(state: dict[str, Any]) -> list[Counter[str]]:
    plan = TripPlan.model_validate(state["plan"])
    places = _load_places(plan.place_ids())
    return [Counter(places[i.place_id].category for i in day.items) for day in plan.days]


def test_gabala_gets_much_cheaper_without_removing_anything() -> None:
    before = Decimal(gabala(5000)["cost"]["total"])
    state = gabala(400)

    after = Decimal(state["cost"]["total"])
    plan = TripPlan.model_validate(state["plan"])
    assert state["fix_round"] <= 3 and after < before * Decimal("0.75")
    assert 41 not in plan.place_ids()  # the most expensive restaurant
    assert categories(state) == [
        Counter(attraction=2, restaurant=2),
        Counter(attraction=3, restaurant=2),
        Counter(attraction=2, restaurant=2),
    ]
    places = _load_places(plan.place_ids())
    for day in plan.days:  # a restaurant may come again on another day, never on the same day
        assert len({i.place_id for i in day.items}) == len(day.items)
    sights = [i.place_id for d in plan.days for i in d.items]
    sights = [pid for pid in sights if places[pid].category == "attraction"]
    assert len(set(sights)) == len(sights)
    assert plan.place_ids() <= set(state["allowed_place_ids"])


def test_fixer_stops_as_soon_as_the_plan_fits() -> None:
    generous = gabala(5000)
    budget = int(Decimal(generous["cost"]["total"])) - 20  # one good swap is enough

    state = gabala(budget)

    assert state["budget_check"]["within_budget"] is True
    assert (state["fix_round"], len(state["fix_log"])) == (1, 1)


def plan_of(*days: list[dict[str, Any]], hotel: int = 40) -> TripPlan:
    return TripPlan.model_validate(
        {
            "city": "Gabala",
            "start_date": START,
            "hotel_place_id": hotel,
            "days": [
                {
                    "day_number": n,
                    "items": [{**i, "day": n, "order": k} for k, i in enumerate(day)],
                }
                for n, day in enumerate(days, start=1)
            ],
        }
    )


def swaps(plan: TripPlan, candidates: range, bad: tuple[int, ...] = ()) -> Any:
    places = _load_places(plan.place_ids() | set(candidates))
    pool = [places[i] for i in candidates if i in places]
    return ranked_swaps(plan, places, pool, 2, RULES, 3, bad)


def test_a_free_but_far_place_is_swapped_for_a_near_one() -> None:
    plan = plan_of(items((54, "morning"), (44, "evening")), items((53, "morning"), (46, "evening")))

    best = next(s for s in swaps(plan, range(47, 55)) if s.old.place_id == 54)

    assert best.new.place_id not in plan.place_ids() and best.saving > 0
    changed = apply_swap(plan, best)
    assert changed.days[1] == plan.days[1] and len(changed.days[0].items) == 2


def test_measured_road_distances_make_a_far_place_the_first_swap() -> None:
    day_1 = items((47, "morning"), (54, "afternoon"))
    plan = plan_of(day_1, items((53, "morning"), (46, "evening")))
    places = _load_places(plan.place_ids() | set(range(47, 55)))
    pool = [places[i] for i in range(47, 55)]

    def first(way_back_km: float) -> int:
        known = {(47, 54): 2.0, (54, 40): way_back_km}
        found = ranked_swaps(plan, places, pool, 2, RULES, 3, (), known)
        return next(s.old.place_id for s in found if s.category == "attraction")

    assert first(2.0) == 47  # near: the 80 AZN ticket goes first
    assert first(170.0) == 54  # far by road: the 136 AZN ride goes first


def test_outdoor_place_on_a_bad_day_may_be_swapped_for_a_near_outdoor_one() -> None:
    plan = plan_of(items((54, "morning"), (44, "evening")), items((53, "morning"), (46, "evening")))
    new = [s.new for s in swaps(plan, range(48, 50), (1,)) if s.old.place_id == 54]
    assert new and new[0].indoor_outdoor.value == "outdoor"


def test_unused_restaurants_come_before_repeated_ones() -> None:
    plan = plan_of(items((41, "evening")), items((44, "evening")))
    with_unused = next(s for s in swaps(plan, range(41, 47)) if s.old.place_id == 41)
    assert with_unused.new.place_id not in (41, 44)  # 44 is the cheapest, but already used

    only_used = [s for s in swaps(plan, range(44, 45)) if s.old.place_id == 41]
    assert only_used[0].new.place_id == 44


@pytest.mark.parametrize("bad", [(), (1,)])
def test_bad_weather_days_get_no_outdoor_replacement(bad: tuple[int, ...]) -> None:
    plan = plan_of(items((47, "morning"), (44, "evening")), items((50, "morning"), (46, "evening")))
    new = [s.new for s in swaps(plan, range(47, 55), bad) if s.old.place_id == 47]
    assert new and (not bad or all(p.indoor_outdoor.value != "outdoor" for p in new))
