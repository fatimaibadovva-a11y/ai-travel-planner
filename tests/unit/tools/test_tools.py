"""Task 1.3 tool tests. HTTP is mocked with respx; the DB is a seeded temp file (see conftest)."""

import json
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
import respx

from tests.unit.tools.conftest import METEO, OSRM
from travel_planner.db.connection import connect
from travel_planner.domain import DayPlan, Place, PlanItem, TripPlan
from travel_planner.tools._base import current_run_id
from travel_planner.tools.cities import list_cities
from travel_planner.tools.cost import (
    BudgetCheck,
    CostItem,
    LegDistance,
    TransportRules,
    ValidateBudgetInput,
    calculate_cost,
    check_budget,
    estimate_cost,
    leg_cost,
)
from travel_planner.tools.distance import distance
from travel_planner.tools.places import search_places
from travel_planner.tools.plan_update import UpdateTripDayInput, replace_day
from travel_planner.tools.registry import ALL_TOOLS, export_schemas
from travel_planner.tools.weather import GetWeatherInput, fetch_weather, get_weather

# --- get_weather ---------------------------------------------------------------------------------


@respx.mock
def test_weather_returns_real_values_flags_bad_days_and_horizon() -> None:
    today = date(2026, 12, 2)
    respx.get(f"{METEO}/forecast").mock(
        return_value=httpx.Response(
            200,
            json={
                "daily": {
                    "time": ["2026-12-16", "2026-12-17"],
                    "temperature_2m_max": [8.1, 6.4],
                    "temperature_2m_min": [1.0, -0.5],
                    "precipitation_probability_max": [20, 85],
                    "precipitation_sum": [0.0, 7.2],
                    "weather_code": [3, 63],
                }
            },
        )
    )
    args = GetWeatherInput(
        city="Qəbələ", start_date=date(2026, 12, 16), end_date=date(2026, 12, 19)
    )

    result = fetch_weather(args, today=today)

    assert result.city == "Gabala" and result.source == "Open-Meteo"
    assert [(d.temp_max_c, d.is_bad_weather) for d in result.days] == [(8.1, False), (6.4, True)]
    assert result.out_of_horizon_dates == [date(2026, 12, 18), date(2026, 12, 19)]


@respx.mock
def test_weather_provider_failure_returns_tool_error_and_logs_it(tool_env: Path) -> None:
    respx.get(f"{METEO}/forecast").mock(return_value=httpx.Response(503))
    start = date.today() + timedelta(days=1)

    result = get_weather.invoke({"city": "Baku", "start_date": start, "end_date": start})

    assert result["code"] == "provider_unavailable" and result["retryable"] is True
    log = json.loads(
        (tool_env / "logs" / "agent.jsonl").read_text(encoding="utf-8").splitlines()[-1]
    )
    assert (log["tool"], log["status"]) == ("get_weather", "error")


@pytest.mark.live
def test_weather_live_open_meteo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPEN_METEO_BASE_URL", "https://api.open-meteo.com/v1")
    start = date.today() + timedelta(days=1)
    result = get_weather.invoke({"city": "Baku", "start_date": start, "end_date": start})
    assert result["source"] == "Open-Meteo" and len(result["days"]) == 1


# --- search_places -------------------------------------------------------------------------------


def test_search_places_applies_category_indoor_and_price_filters() -> None:
    result = search_places.invoke(
        {"city": "Gabala", "category": "attraction", "indoor_outdoor": "indoor", "max_price": 10}
    )
    places = result["places"]
    assert places and all(p["indoor_outdoor"] in ("indoor", "mixed") for p in places)
    assert all(Decimal(p["price_max"]) <= 10 for p in places)


def test_search_places_empty_result_is_explicit() -> None:
    result = search_places.invoke({"city": "Baku", "category": "hotel", "max_price": 1})
    assert result["places"] == []
    assert result["message"] == "no places matched"
    assert result["filters"]["max_price"] == 1


# --- list_cities ---------------------------------------------------------------------------------


def test_list_cities_returns_cities_with_places_and_counts(tool_env: Path) -> None:
    result = list_cities.invoke({})

    cities = {c["name_en"]: c for c in result["cities"]}
    assert cities["Sheki"]["name_az"] == "Şəki"
    assert cities["Sheki"]["places"] == {"attraction": 8, "hotel": 4, "restaurant": 6}
    assert "Tbilisi" not in cities and "Shusha" not in cities  # known names without places
    log = (tool_env / "logs" / "agent.jsonl").read_text(encoding="utf-8").splitlines()[-1]
    assert (json.loads(log)["tool"], json.loads(log)["status"]) == ("list_cities", "ok")


def test_list_cities_with_an_empty_database_is_an_empty_list(tool_env: Path) -> None:
    conn = connect(tool_env / "test.db")
    with conn:
        conn.execute("DELETE FROM places")
    conn.close()

    assert list_cities.invoke({}) == {"cities": []}


# --- distance ------------------------------------------------------------------------------------


@respx.mock
def test_distance_uses_osrm_road_distance() -> None:
    respx.get(url__startswith=f"{OSRM}/route/v1/driving/").mock(
        return_value=httpx.Response(
            200, json={"code": "Ok", "routes": [{"distance": 4321.0, "duration": 600.0}]}
        )
    )
    result = distance.invoke({"from_place_id": 1, "to_place_id": 2})
    assert (result["distance_km"], result["duration_min"]) == (4.32, 10.0)
    assert (result["method"], result["approximate"]) == ("osrm", False)


@respx.mock
def test_distance_falls_back_to_labelled_haversine() -> None:
    respx.get(url__startswith=f"{OSRM}/route/v1/driving/").mock(return_value=httpx.Response(500))
    result = distance.invoke({"from_place_id": 1, "to_place_id": 2})
    assert (result["method"], result["approximate"]) == ("haversine", True)
    assert result["distance_km"] > 0


def three_stop_plan() -> TripPlan:
    stops = [(11, "morning"), (5, "afternoon"), (12, "afternoon"), (8, "evening")]
    items = tuple(
        PlanItem(place_id=pid, day=1, order=k, time_slot=slot)
        for k, (pid, slot) in enumerate(stops)
    )
    return TripPlan(
        city="Baku", start_date=date(2026, 12, 10), days=(DayPlan(day_number=1, items=items),)
    )


@respx.mock
def test_one_run_asks_osrm_once_per_leg() -> None:
    route = respx.get(url__startswith=f"{OSRM}/route/v1/driving/").mock(
        return_value=httpx.Response(
            200, json={"code": "Ok", "routes": [{"distance": 1000.0, "duration": 120.0}]}
        )
    )
    token = current_run_id.set("run-cache")
    try:
        first = estimate_cost.invoke({"plan": three_stop_plan(), "travelers": 2})
        second = estimate_cost.invoke({"plan": three_stop_plan(), "travelers": 2})
        assert first == second and first["transport_approximate"] is False
        assert route.call_count == 3  # 4 stops, 3 legs, 2 rounds
    finally:
        current_run_id.reset(token)

    token = current_run_id.set("another-run")
    try:
        estimate_cost.invoke({"plan": three_stop_plan(), "travelers": 2})
    finally:
        current_run_id.reset(token)
    assert route.call_count == 6  # another run does not share the cache


@respx.mock
def test_dead_osrm_is_retried_for_one_leg_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTP_MAX_RETRIES", "2")
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    monkeypatch.setattr("travel_planner.tools._http.BACKOFF_BASE_S", 0)
    route = respx.get(url__startswith=f"{OSRM}/route/v1/driving/").mock(
        return_value=httpx.Response(503)
    )
    token = current_run_id.set("run-dead-osrm")
    try:
        cost = estimate_cost.invoke({"plan": three_stop_plan(), "travelers": 2})
        leg = distance.invoke({"from_place_id": 8, "to_place_id": 11})
    finally:
        current_run_id.reset(token)

    assert route.call_count == 3  # one leg: 1 try + 2 retries
    assert [x["approximate"] for x in cost["days"][0]["legs"]] == [True, True, True]
    assert (leg["method"], leg["approximate"]) == ("haversine", True)


@respx.mock
def test_rejected_leg_does_not_switch_osrm_off() -> None:
    route = respx.get(url__startswith=f"{OSRM}/route/v1/driving/").mock(
        side_effect=[
            httpx.Response(400, json={"code": "NoRoute"}),
            httpx.Response(
                200, json={"code": "Ok", "routes": [{"distance": 1000.0, "duration": 120.0}]}
            ),
        ]
    )
    token = current_run_id.set("run-no-route")
    try:
        methods = [
            distance.invoke({"from_place_id": a, "to_place_id": b})["method"]
            for a, b in ((1, 2), (2, 3))
        ]
    finally:
        current_run_id.reset(token)
    assert methods == ["haversine", "osrm"] and route.call_count == 2


def test_same_place_is_exact_and_not_labelled_osrm() -> None:
    result = distance.invoke({"from_place_id": 1, "to_place_id": 1})
    assert (result["distance_km"], result["method"], result["approximate"], result["source"]) == (
        0.0,
        "haversine",
        False,
        "same place",
    )


# --- estimate_cost and validate_budget ----------------------------------------------------------


def place(place_id: int, category: str, price_max: str) -> Place:
    return Place.model_validate(
        {
            "place_id": place_id,
            "city_id": 1,
            "name": f"{category} {place_id}",
            "category": category,
            "location": {"lat": 40.37, "lon": 49.83},
            "indoor_outdoor": "indoor",
            "estimated_price_min": "0",
            "estimated_price_max": price_max,
            "currency": "AZN",
            "estimated_visit_duration_min": 60,
            "source": "test",
            "last_updated": "2026-12-01",
        }
    )


def two_day_plan() -> TripPlan:
    day1 = DayPlan(
        day_number=1,
        items=(
            PlanItem(place_id=2, day=1, order=0, time_slot="afternoon"),
            PlanItem(place_id=3, day=1, order=1, time_slot="evening"),
        ),
    )
    day2 = DayPlan(day_number=2, items=(PlanItem(place_id=3, day=2, order=0, time_slot="morning"),))
    return TripPlan(city="Baku", start_date=date(2026, 12, 10), hotel_place_id=1, days=(day1, day2))


def test_estimate_cost_with_known_numbers() -> None:
    places = {
        1: place(1, "hotel", "100"),
        2: place(2, "attraction", "10"),
        3: place(3, "restaurant", "20"),
    }

    cost = calculate_cost(
        two_day_plan(),
        travelers=3,
        places=places,
        legs={
            (1, 2): LegDistance(Decimal("2"), 4, False),
            (2, 3): LegDistance(Decimal("5"), 10, False),
            (3, 1): LegDistance(Decimal("3"), 6, False),
            (1, 3): LegDistance(Decimal("4"), 8, False),
        },
        city_restaurants=[],
        meals_per_day=3,
        transport=TransportRules(taxi_price_per_km=Decimal("0.8")),
    )

    assert cost.accommodation == Decimal("200.00")  # 100 × 1 night × 2 rooms (3 travelers)
    # Day 1: breakfast is in the hotel price; the dinner and one other meal are paid (120).
    # Day 2 opens at a restaurant, so that is its breakfast and all three meals are paid (180).
    assert cost.meals == Decimal("300.00")
    assert [(d.breakfast_included, d.other_meals) for d in cost.days] == [(True, 1), (False, 2)]
    assert cost.activities == Decimal("30.00")  # 10 × 3 travelers
    # Day 1: hotel → 2 → 3 → hotel = 2 + 5 + 3 km; day 2: hotel → 3 → hotel = 4 + 3 km; × 0.8
    assert cost.transport == Decimal("13.60")
    assert [sum(leg.distance_km for leg in d.rides()) for d in cost.days] == [10, 7]
    assert cost.total == Decimal("543.60") and cost.is_estimate
    assert sum(d.total for d in cost.days) + cost.accommodation == cost.total


def test_trip_without_nights_has_no_hotel_rides() -> None:
    places = {2: place(2, "attraction", "10"), 3: place(3, "restaurant", "20")}
    plan = two_day_plan()
    legs = {(2, 3): LegDistance(Decimal("5"), 10, False)}  # a hotel ride would be a KeyError

    for hotel_id in (None, 1):
        one_day = plan.model_copy(update={"days": plan.days[:1], "hotel_place_id": hotel_id})
        known = places | {1: place(1, "hotel", "100")}
        rules = TransportRules(taxi_price_per_km=Decimal("0.8"))
        cost = calculate_cost(one_day, 3, known, legs, [], 3, rules)

        assert cost.transport == Decimal("4.00") and cost.accommodation == 0
        assert cost.days[0].from_hotel is None and cost.days[0].to_hotel is None
        # No night, so breakfast is paid: at the cheapest restaurant (20), 3 travelers
        assert not cost.days[0].breakfast_included
        assert cost.meals == Decimal("180.00")  # lunch 60 + breakfast 60 + 1 other meal 60


def test_day_that_opens_at_a_restaurant_gets_no_second_breakfast() -> None:
    places = {1: place(1, "hotel", "100"), 3: place(3, "restaurant", "20")}
    cheap = place(4, "restaurant", "10")
    first = PlanItem(place_id=3, day=1, order=0, time_slot="morning")
    opens = DayPlan(day_number=1, items=(first,))
    plan = TripPlan(city="Baku", start_date=date(2026, 12, 10), days=(opens,))
    legs = {(1, 3): leg("1"), (3, 1): leg("1")}
    rules = TransportRules(taxi_price_per_km=Decimal("0.8"))

    day_trip = calculate_cost(plan, 3, places, legs, [cheap], 3, rules)
    second = DayPlan(day_number=2, items=(first.model_copy(update={"day": 2}),))
    stay = plan.model_copy(update={"hotel_place_id": 1, "days": (opens, second)})
    overnight = calculate_cost(stay, 3, places, legs, [cheap], 3, rules)

    # The two meals outside the plan are lunch and dinner: the day's average, never free or cheapest
    assert day_trip.meals == Decimal("180.00") and overnight.meals == Decimal("360.00")
    assert not any(d.breakfast_included for d in overnight.days)
    assert "breakfast" not in next(i for i in overnight.items if i.category == "meals").description


RULES = TransportRules(taxi_price_per_km=Decimal("0.8"))


def leg(km: str, minutes: int = 10, fallback: bool = False) -> LegDistance:
    return LegDistance(Decimal(km), minutes, fallback)


@pytest.mark.parametrize(
    ("km", "bad_weather", "mode", "amount", "minutes"),
    [
        ("0.8", False, "walk", "0.00", 11),  # 0.8 km at 4.5 km/h
        ("1.5", False, "walk", "0.00", 20),  # the limit itself is walked
        ("3", False, "taxi", "2.40", 10),
        ("0.8", True, "taxi", "0.64", 10),  # bad weather: walk only up to 0.5 km
        ("0.5", True, "walk", "0.00", 7),
    ],
)
def test_short_rides_are_walked_depending_on_the_weather(
    km: str, bad_weather: bool, mode: str, amount: str, minutes: int
) -> None:
    ride = leg_cost(leg(km), 2, RULES, bad_weather, use_public=False)
    assert (ride.mode, ride.amount, ride.duration_min) == (mode, Decimal(amount), minutes)


def test_five_travelers_need_two_taxis() -> None:
    four, five = (leg_cost(leg("3"), n, RULES, False, False) for n in (4, 5))
    assert (four.cars, four.amount) == (1, Decimal("2.40"))
    assert (five.cars, five.amount, five.travelers_paid) == (2, Decimal("4.80"), 5)


def test_public_transport_needs_a_fare_and_must_be_cheaper() -> None:
    with_fare = RULES._replace(public_fare=Decimal("0.60"))

    bus = leg_cost(leg("5"), 2, with_fare, False, use_public=True)
    assert (bus.mode, bus.amount, bus.duration_min) == ("public", Decimal("1.20"), 15)
    assert bus.approximate is True and bus.fallback is False
    assert leg_cost(leg("5"), 2, with_fare, False, use_public=False).mode == "taxi"
    assert leg_cost(leg("5"), 2, RULES, False, use_public=True).mode == "taxi"  # no fare set
    assert leg_cost(leg("2"), 4, with_fare, False, use_public=True).mode == "taxi"  # 2.40 > 1.60
    assert leg_cost(leg("1"), 2, with_fare, False, use_public=True).mode == "walk"


def test_mixed_modes_still_add_up_and_are_split_in_the_cost_items() -> None:
    places = {
        1: place(1, "hotel", "100"),
        2: place(2, "attraction", "10"),
        3: place(3, "restaurant", "20"),
    }
    legs = {(1, 2): leg("1"), (2, 3): leg("6", fallback=True), (3, 1): leg("9"), (1, 3): leg("1.2")}
    rules = RULES._replace(public_fare=Decimal("1.00"))

    cost = calculate_cost(
        two_day_plan(), 5, places, legs, [], 3, rules, [2], use_public_transport=True
    )

    modes = [[ride.mode for ride in day.rides()] for day in cost.days]
    assert modes == [["walk", "public", "public"], ["taxi", "public"]]  # day 2: bad weather
    split = [i for i in cost.items if i.category == "transport"]
    assert [i.amount for i in split] == [Decimal("1.92"), Decimal("15.00"), Decimal("0.00")]
    assert sum(i.amount for i in split) == cost.transport and cost.transport_approximate is True
    assert sum(d.total for d in cost.days) + cost.accommodation == cost.total


def test_validate_budget_over_and_under() -> None:
    items = [
        CostItem(category="accommodation", description="hotel", amount=Decimal("300")),
        CostItem(category="meals", description="meals", amount=Decimal("150")),
        CostItem(category="transport", description="taxi", amount=Decimal("10")),
        CostItem(category="activities", description="museum", amount=Decimal("20")),
    ]
    over: BudgetCheck = check_budget(
        ValidateBudgetInput(
            total=Decimal("480"), budget=Decimal("400"), currency="AZN", items=items
        )
    )
    under = check_budget(
        ValidateBudgetInput(total=Decimal("380"), budget=Decimal("400"), currency="azn")
    )

    assert (over.within_budget, over.excess) == (False, Decimal("80.00"))
    assert [i.amount for i in over.top_cost_items] == [
        Decimal("300"),
        Decimal("150"),
        Decimal("20"),
    ]
    assert (under.within_budget, under.remaining, under.currency) == (True, Decimal("20.00"), "AZN")


# --- update_trip_day -----------------------------------------------------------------------------


def test_update_trip_day_keeps_other_days_equal() -> None:
    plan = two_day_plan()
    third = DayPlan(
        day_number=3, items=(PlanItem(place_id=2, day=3, order=0, time_slot="morning"),)
    )
    plan = plan.model_copy(update={"days": (*plan.days, third)})
    new_day_2 = DayPlan(
        day_number=2, items=(PlanItem(place_id=2, day=2, order=0, time_slot="evening"),)
    )

    updated = replace_day(UpdateTripDayInput(plan=plan, day_number=2, new_day=new_day_2))

    assert updated.days[0] == plan.days[0] and updated.days[2] == plan.days[2]
    assert updated.days[1] == new_day_2 != plan.days[1]
    assert updated.model_copy(update={"days": plan.days}) == plan  # nothing else changed


# --- registry ------------------------------------------------------------------------------------


def test_registry_exports_mcp_shaped_schemas() -> None:
    schemas = export_schemas()
    assert [s["name"] for s in schemas] == [t.name for t in ALL_TOOLS]
    assert len(schemas) == 7
    assert all(s["description"] and s["inputSchema"]["type"] == "object" for s in schemas)


@pytest.mark.parametrize(
    ("language", "expected"), [("az", "Şirvanşahlar Sarayı"), ("en", "Palace of the Shirvanshahs")]
)
def test_search_places_uses_the_request_language_for_names(language: str, expected: str) -> None:
    from travel_planner.tools._base import current_language

    token = current_language.set(language)
    try:
        result = search_places.invoke({"city": "Baku", "category": "attraction", "limit": 20})
    finally:
        current_language.reset(token)
    names = [p["name"] for p in result["places"]]
    assert any(name.startswith(expected) for name in names), names
