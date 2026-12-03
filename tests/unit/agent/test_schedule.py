"""The day schedule: times, travel legs, group prices, totals and AZ/EN texts (pure Python)."""

from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from travel_planner.agent.schedule import build_schedule, hotel_price
from travel_planner.domain import DayPlan, Place, PlanItem, TripPlan
from travel_planner.tools._base import current_language
from travel_planner.tools.cost import CostEstimate, LegDistance, calculate_cost

SATURDAY = date(2026, 12, 12)
WEATHER = {
    "days": [{"date": "2026-12-12", "temp_max_c": 9.2, "temp_min_c": 1.0, "weather_code": 1}]
}


def place(place_id: int, category: str, price: str, minutes: int) -> Place:
    return Place.model_validate(
        {
            "place_id": place_id,
            "city_id": 1,
            "name": f"EN{place_id}",
            "name_az": f"AZ{place_id}",
            "category": category,
            "location": {"lat": 40.37, "lon": 49.83},
            "indoor_outdoor": "indoor",
            "estimated_price_min": "0",
            "estimated_price_max": price,
            "currency": "AZN",
            "estimated_visit_duration_min": minutes,
            "source": "test",
            "last_updated": "2026-12-01",
        }
    )


PLACES = {
    p.place_id: p
    for p in (
        place(1, "hotel", "80", 60),
        place(2, "attraction", "15", 60),
        place(3, "restaurant", "35", 75),
        place(4, "attraction", "0", 30),
        place(5, "restaurant", "12.35", 45),
        place(6, "attraction", "10", 300),
    )
}


def day(number: int, *stops: tuple[int, str]) -> DayPlan:
    items = tuple(
        PlanItem(place_id=pid, day=number, order=k, time_slot=slot)
        for k, (pid, slot) in enumerate(stops)
    )
    return DayPlan(day_number=number, items=items)


DAY_1 = day(1, (2, "morning"), (3, "afternoon"), (4, "afternoon"), (5, "evening"))
DAY_2 = day(2, (4, "morning"), (5, "evening"))


def schedule(
    *days: DayPlan, language: str = "az", travelers: int = 2
) -> tuple[list[dict[str, Any]], list[Any], CostEstimate]:
    plan = TripPlan(city="Baku", start_date=SATURDAY, hotel_place_id=1, days=days)
    legs = {
        (a, b): LegDistance(Decimal("2.33"), 7, a == 3) for a in PLACES for b in PLACES if a != b
    }
    token = current_language.set(language)
    try:
        cost = calculate_cost(plan, travelers, PLACES, legs, [PLACES[3]], 3, Decimal("0.8"))
    finally:
        current_language.reset(token)
    result, issues = build_schedule(plan, PLACES, travelers, cost, WEATHER, language)
    return result, issues, cost


def test_times_follow_durations_travel_lunch_and_dinner() -> None:
    days, issues, _ = schedule(DAY_1)

    assert [(r["time"], r["name"]) for r in days[0]["items"][:7]] == [
        ("09:30–10:30", "AZ2"),
        ("10:30–10:37", "Taksi: 2.33 km, 7 dəq"),
        ("13:00–14:15", "AZ3"),  # lunch waits for 13:00
        ("14:15–14:22", "Taksi: 2.33 km, 7 dəq (təxmini, düz xətt)"),
        ("14:22–14:52", "AZ4"),
        ("14:52–14:59", "Taksi: 2.33 km, 7 dəq"),
        ("19:00–19:45", "AZ5"),  # dinner waits for 19:00
    ]
    assert issues == []


def test_morning_restaurant_is_breakfast_only_as_the_first_stop() -> None:
    after_museum, _, _ = schedule(day(1, (2, "morning"), (5, "morning"), (3, "evening")))
    first_stop, _, _ = schedule(day(1, (5, "morning"), (2, "morning"), (3, "evening")))

    assert after_museum[0]["items"][2]["time"] == "13:00–13:45"  # lunch, not 10:37
    assert first_stop[0]["items"][0]["time"] == "09:30–10:15"  # breakfast
    assert first_stop[0]["items"][4]["time"] == "19:00–20:15"


def test_day_past_22_is_flagged() -> None:
    _, issues, _ = schedule(day(1, (2, "morning"), (5, "evening"), (6, "evening")))

    assert [(i.code, i.day_number) for i in issues] == [("day_ends_late", 1)]
    assert "00:52" in issues[0].message


def test_group_prices_and_leg_prices() -> None:
    days, _, _ = schedule(DAY_1)

    prices = {r["name"]: r["price"] for r in days[0]["items"]}
    assert prices["AZ2"] == "~30 AZN (2 nəfər)"
    assert prices["AZ5"] == "~24.70 AZN (2 nəfər)"
    assert prices["AZ4"] == "pulsuz"
    assert prices["Taksi: 2.33 km, 7 dəq"] == "~1.86 AZN"  # 2.33 × 0.8
    assert hotel_price(PLACES[1], 3, "AZN", "az") == "~160 AZN / gecə"  # 3 travelers: 2 rooms


def amount(label: str) -> Decimal:
    return Decimal(0) if label in ("pulsuz", "free") else Decimal(label.split()[0].lstrip("~"))


@pytest.mark.parametrize("travelers", [1, 3])
def test_rows_add_up_to_day_totals_and_day_totals_plus_hotel_to_the_trip_total(
    travelers: int,
) -> None:
    days, _, cost = schedule(DAY_1, DAY_2, travelers=travelers)

    for shown in days:
        assert sum(amount(r["price"]) for r in shown["items"]) == amount(shown["day_total"])
    assert sum(amount(d["day_total"]) for d in days) + cost.accommodation == cost.total
    assert cost.total == cost.accommodation + cost.meals + cost.activities + cost.transport


def test_changing_one_day_keeps_the_other_day_schedule_and_total() -> None:
    before, _, _ = schedule(DAY_1, DAY_2)
    after, _, _ = schedule(DAY_1, day(2, (6, "morning"), (3, "evening")))

    assert after[0] == before[0] and after[1] != before[1]


def test_texts_follow_the_request_language() -> None:
    az_days, _, az_cost = schedule(DAY_1, DAY_2, language="az")
    en_days, _, en_cost = schedule(DAY_1, DAY_2, language="en")

    assert az_days[0]["header"] == "12 dekabr 2026, şənbə · 🌤️ maks. 9.2° / min. 1.0°"
    assert en_days[0]["header"] == "Saturday, 12 December 2026 · 🌤️ max 9.2° / min 1.0°"
    assert az_days[1]["header"].endswith("hava proqnozu yoxdur")  # no forecast for day 2
    assert en_days[0]["items"][0]["price"] == "~30 AZN (2 people)"
    az, en = ([i.description for i in c.items] for c in (az_cost, en_cost))
    assert az[:3] == ["AZ1: 1 gecə × 1 otaq", "3 yemək/gün × 2 gün × 2 nəfər", "AZ2 × 2 nəfər"]
    assert en[:3] == ["EN1: 1 night × 1 room", "3 meals/day × 2 days × 2 people", "EN2 × 2 people"]
    assert az[-1].startswith("taksi ") and en[-1].startswith("taxi ")
