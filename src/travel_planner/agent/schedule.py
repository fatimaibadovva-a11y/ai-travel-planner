"""The concrete day schedule: times, travel legs, group prices and day totals.

Everything here is computed in Python from the plan and the cost estimate. The UI tabs and the final
answer both show these rows, so their numbers are always the same. Texts use the request language.
"""

from collections.abc import Mapping
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from travel_planner.domain import (
    DayPlan,
    GeoPoint,
    IndoorOutdoor,
    Place,
    PlanItem,
    Severity,
    TimeSlot,
    TripPlan,
    ValidationIssue,
)
from travel_planner.tools.cost import CostEstimate, LegCost, group_price, hotel_rides, hotel_rooms
from travel_planner.tools.distance import haversine_km

DAY_START = 9 * 60 + 30
LUNCH = 13 * 60
DINNER = 19 * 60
DAY_END = 22 * 60
MIN_FREE_TIME = 30

TEXT = {
    "az": {
        "free": "pulsuz",
        "people": "{n} nəfər",
        "per_night": "gecə",
        "leg": "",
        "from_hotel": "Oteldən · ",
        "to_hotel": "Otelə qayıdış · ",
        "ride": "{mode}: {km} km, {min} dəq",
        "walk": "🚶 Piyada",
        "public": "🚌 İctimai nəqliyyat",
        "taxi": "🚕 Taksi",
        "guess": " (təxmini)",
        "excluded": "Büdcəyə {city} şəhərinə gediş-gəliş daxil deyil.",
        "approximate": " (təxmini, düz xətt)",
        "free_time": "Sərbəst vaxt",
        "free_before_lunch": "Sərbəst vaxt / nahara hazırlıq",
        "free_before_dinner": "Sərbəst vaxt / şam yeməyinə hazırlıq",
        "other_meals": "Digər yeməklər (cədvəldən kənar): {n}",
        "breakfast": "Səhər yeməyi: otelin qiymətinə daxildir",
        "temp": "maks. {max}° / min. {min}°",
        "no_forecast": "Hava: proqnoz yoxdur",
        "outdoor": "Gün {n}: pis hava gözlənilir, amma bu yerlər açıq havadadır: {names}.",
        "late": "Gün {n} saat 22:00-dan sonra bitir ({end}).",
    },
    "en": {
        "free": "free",
        "people": "{n} people",
        "per_night": "night",
        "leg": "",
        "from_hotel": "From the hotel · ",
        "to_hotel": "Back to the hotel · ",
        "ride": "{mode}: {km} km, {min} min",
        "walk": "🚶 On foot",
        "public": "🚌 Public transport",
        "taxi": "🚕 Taxi",
        "guess": " (approximate)",
        "excluded": "The budget does not include travel to and from {city}.",
        "approximate": " (approximate, straight line)",
        "free_time": "Free time",
        "free_before_lunch": "Free time / before lunch",
        "free_before_dinner": "Free time / before dinner",
        "other_meals": "Other meals (not scheduled): {n}",
        "breakfast": "Breakfast: included in the hotel price",
        "temp": "max {max}° / min {min}°",
        "no_forecast": "Weather: no forecast",
        "outdoor": "Day {n}: bad weather is expected, but these places are outdoors: {names}.",
        "late": "Day {n} ends after 22:00 ({end}).",
    },
}
WEEKDAYS = {
    "az": (
        "bazar ertəsi",
        "çərşənbə axşamı",
        "çərşənbə",
        "cümə axşamı",
        "cümə",
        "şənbə",
        "bazar",
    ),
    "en": ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
}
MONTHS = {
    "az": [
        "yanvar",
        "fevral",
        "mart",
        "aprel",
        "may",
        "iyun",
        "iyul",
        "avqust",
        "sentyabr",
        "oktyabr",
        "noyabr",
        "dekabr",
    ],
    "en": [
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
    ],
}


def clock(minutes: int) -> str:
    return f"{minutes // 60 % 24:02d}:{minutes % 60:02d}"


def price_label(amount: Decimal, currency: str, language: str, travelers: int | None = None) -> str:
    """E.g. "~24 AZN (2 nəfər)", or "pulsuz" / "free" for 0."""
    if amount == 0:
        return TEXT[language]["free"]
    number = f"{amount:.0f}" if amount == amount.to_integral_value() else f"{amount:.2f}"
    text = f"~{number} {currency}"
    if travelers is None:
        return text
    people = "1 person" if (language, travelers) == ("en", 1) else TEXT[language]["people"]
    return f"{text} ({people.format(n=travelers)})"


def weather_icon(code: int) -> str:
    """Icon for a WMO weather code (Open-Meteo)."""
    for limit, icon in ((0, "☀️"), (2, "🌤️"), (3, "☁️"), (48, "🌫️"), (67, "🌧️"), (77, "🌨️")):
        if code <= limit:
            return icon
    return "🌧️" if code <= 82 else "🌨️" if code <= 86 else "⛈️"


def optimize_day(day: DayPlan, places: Mapping[int, Place], hotel: Place | None) -> DayPlan:
    """Visit the stops between the meals in nearest-neighbour order (straight-line distance).

    Restaurants keep their position, so lunch and dinner stay where they were, and places never move
    across a meal. The first stop is the one nearest to the hotel; without a hotel it is kept. Time
    slots belong to the position. Nearest neighbour can be worse than the planner's order; then the
    planner's order is kept.
    """
    before = [item.place_id for item in day.ordered_items]
    here: GeoPoint | None = hotel.location if hotel else None
    after: list[int] = []
    segment: list[int] = []

    def visit_segment() -> None:
        nonlocal here
        while segment:
            start = here
            chosen = (
                segment[0]
                if start is None
                else min(segment, key=lambda pid: haversine_km(start, places[pid].location))
            )
            segment.remove(chosen)
            after.append(chosen)
            here = places[chosen].location

    for place_id in before:
        if places[place_id].category != "restaurant":
            segment.append(place_id)
            continue
        visit_segment()
        after.append(place_id)
        here = places[place_id].location
    visit_segment()

    def length(ids: list[int]) -> float:
        base = [hotel.location] if hotel else []  # leave the hotel and come back
        points = base + [places[pid].location for pid in ids] + base
        return sum(haversine_km(a, b) for a, b in zip(points, points[1:], strict=False))

    if length(after) >= length(before):
        return day
    return day.model_copy(  # keeps skipped_meals
        update={
            "items": tuple(
                PlanItem(place_id=pid, day=day.day_number, order=k, time_slot=item.time_slot)
                for k, (pid, item) in enumerate(zip(after, day.ordered_items, strict=True))
            )
        }
    )


def optimize_route(plan: TripPlan, places: Mapping[int, Place]) -> TripPlan:
    hotel = places[plan.hotel_place_id] if plan.hotel_place_id else None
    days = tuple(optimize_day(day, places, hotel) for day in plan.days)
    return plan.model_copy(update={"days": days})


def meal_anchors(stops: list[tuple[Place, TimeSlot]]) -> dict[int, int]:
    """Earliest start per stop index: lunch 13:00, dinner 19:00.

    A morning restaurant that opens the day is breakfast and has none. Of the others, with two or
    more the first is lunch and the last is dinner; with one, its time slot decides.
    """
    meals = [
        (i, slot)
        for i, (place, slot) in enumerate(stops)
        if place.category == "restaurant" and not (i == 0 and slot is TimeSlot.MORNING)
    ]
    if len(meals) == 1:
        index, slot = meals[0]
        return {index: DINNER if slot is TimeSlot.EVENING else LUNCH}
    return {meals[0][0]: LUNCH, meals[-1][0]: DINNER} if meals else {}


ROLES = ("breakfast", "morning", "lunch", "afternoon", "dinner", "evening")
ROLE_TEXT = {
    "az": {
        "breakfast": "səhər yeməyi",
        "morning": "səhər",
        "lunch": "nahar",
        "afternoon": "günorta",
        "dinner": "şam yeməyi",
        "evening": "axşam",
    },
    "en": {role: role for role in ROLES},
}


def item_roles(day: DayPlan, places: Mapping[int, Place]) -> list[tuple[PlanItem, str]]:
    """Each item of the day with its role: lunch / dinner for the meal restaurants (the same rule
    as the schedule), breakfast for a morning restaurant that opens the day, otherwise the slot."""
    items = day.ordered_items
    anchors = meal_anchors([(places[i.place_id], i.time_slot) for i in items])
    roles = []
    for index, item in enumerate(items):
        if index in anchors:
            role = "lunch" if anchors[index] == LUNCH else "dinner"
        elif places[item.place_id].category == "restaurant" and (index, item.time_slot) == (
            0,
            TimeSlot.MORNING,
        ):
            role = "breakfast"
        else:
            role = item.time_slot.value
        roles.append((item, role))
    return roles


def day_lines(
    day: DayPlan, places: Mapping[int, Place], language: str, role_language: str | None = None
) -> list[str]:
    """E.g. ["lunch: Sədəf", "afternoon: Qız Qalası"]: role, then the place name in ``language``.

    The role stays an English key (the UI translates it) unless ``role_language`` is given.
    """
    labels = ROLE_TEXT[role_language] if role_language else ROLE_TEXT["en"]
    return [
        f"{labels[role]}: {places[item.place_id].display_name(language)}"
        for item, role in item_roles(day, places)
    ]


def day_name(number: int, language: str) -> str:
    """ "1-ci gün" / "Day 1" (a trip has at most 14 days)."""
    if language != "az":
        return f"Day {number}"
    endings = {3: "cü", 4: "cü", 6: "cı", 9: "cu", 10: "cu", 13: "cü", 14: "cü"}
    return f"{number}-{endings.get(number, 'ci')} gün"


def ride_changes(
    plan: TripPlan,
    places: Mapping[int, Place],
    before: CostEstimate,
    after: CostEstimate,
    language: str,
) -> list[str]:
    """One line per ride whose mode changed, e.g. "1-ci gün: A → B 🚌 ... (4.2 km, 12 dəq)"."""
    text = TEXT[language]
    minutes = "dəq" if language == "az" else "min"
    lines = []
    for day, old, new in zip(plan.days, before.days, after.days, strict=True):
        stops = [item.place_id for item in day.ordered_items]
        first, last = hotel_rides(plan, day)
        pairs = [pair for pair in (first, *zip(stops, stops[1:], strict=False), last) if pair]
        for (a, b), was, now in zip(pairs, old.rides(), new.rides(), strict=True):
            if was.mode != now.mode:
                route = f"{places[a].display_name(language)} → {places[b].display_name(language)}"
                details = f"({now.distance_km} km, {now.duration_min} {minutes})"
                name = day_name(day.day_number, language)
                lines.append(f"{name}: {route} {text[now.mode]} {details}")
    return lines


def ride_row(leg: LegCost, key: str, start: int, currency: str, language: str) -> dict[str, Any]:
    text = TEXT[language]
    km = f"≈{leg.distance_km}" if leg.fallback else leg.distance_km
    name = text[key] + text["ride"].format(mode=text[leg.mode], km=km, min=leg.duration_min)
    if leg.approximate:
        name += text["approximate" if leg.fallback else "guess"]
    return {
        "time": f"{clock(start)}–{clock(start + leg.duration_min)}",
        "name": name,
        "category": "leg",
        "mode": leg.mode,
        "indoor_outdoor": "",
        "price": f"0 {currency}"
        if leg.mode == "walk"
        else price_label(leg.amount, currency, language),
    }


def budget_note(city: str, language: str) -> str:
    """What the budget leaves out; shown with every cost."""
    return TEXT[language]["excluded"].format(city=city)


def build_schedule(
    plan: TripPlan,
    places: Mapping[int, Place],
    travelers: int,
    cost: CostEstimate,
    weather: Mapping[str, Any] | None,
    language: str,
) -> tuple[list[dict[str, Any]], list[ValidationIssue]]:
    """One dict per day (header, rows, total) plus an issue for every day that runs past 22:00."""
    text = TEXT[language]
    forecasts = {d["date"]: d for d in (weather or {}).get("days", [])}
    days: list[dict[str, Any]] = []
    issues: list[ValidationIssue] = []
    for day, day_cost in zip(plan.days, cost.days, strict=True):
        stops = [(places[i.place_id], i.time_slot) for i in day.ordered_items]
        anchors = meal_anchors(stops)
        rows: list[dict[str, Any]] = []
        now = DAY_START
        for index, (place, _) in enumerate(stops):
            leg = day_cost.legs[index - 1] if index else day_cost.from_hotel
            if leg:
                key = "leg" if index else "from_hotel"
                rows.append(ride_row(leg, key, now, cost.currency, language))
                now += leg.duration_min
            anchor = anchors.get(index, 0)
            start = max(now, anchor)
            if start - now >= MIN_FREE_TIME:
                key = {LUNCH: "free_before_lunch", DINNER: "free_before_dinner"}
                rows.append(
                    {
                        "time": f"{clock(now)}–{clock(start)}",
                        "name": text[key.get(anchor, "free_time")],
                        "category": "free_time",
                        "indoor_outdoor": "",
                        "price": "",
                    }
                )
            now = start + place.estimated_visit_duration_min
            rows.append(
                {
                    "time": f"{clock(start)}–{clock(now)}",
                    "name": place.display_name(language),
                    "category": place.category,
                    "indoor_outdoor": place.indoor_outdoor.value,
                    # A hotel is paid per night, not per visit.
                    "price": ""
                    if place.category == "hotel"
                    else price_label(
                        group_price(place, travelers), cost.currency, language, travelers
                    ),
                }
            )
        if leg := day_cost.to_hotel:
            rows.append(ride_row(leg, "to_hotel", now, cost.currency, language))
            now += leg.duration_min
        if day_cost.breakfast_included:
            rows.append(
                {
                    "time": "",
                    "name": text["breakfast"],
                    "category": "other_meals",
                    "indoor_outdoor": "",
                    "price": "",
                }
            )
        if day_cost.other_meals:
            rows.append(
                {
                    "time": "",
                    "name": text["other_meals"].format(n=day_cost.other_meals),
                    "category": "other_meals",
                    "indoor_outdoor": "",
                    "price": price_label(
                        day_cost.other_meals_amount, cost.currency, language, travelers
                    ),
                }
            )
        if now > DAY_END:
            issues.append(
                ValidationIssue(
                    code="day_ends_late",
                    message=text["late"].format(n=day.day_number, end=clock(now)),
                    severity=Severity.WARNING,
                    day_number=day.day_number,
                )
            )
        day_date = plan.start_date + timedelta(days=day.day_number - 1)
        days.append(
            {
                "day_number": day.day_number,
                "date": day_date.isoformat(),
                "header": day_header(day_date, forecasts.get(day_date.isoformat()), language),
                "items": rows,
                "day_total": f"~{day_cost.total} {cost.currency}",
            }
        )
    return days, issues


def outdoor_attractions(day: DayPlan, places: Mapping[int, Place]) -> list[Place]:
    return [
        places[i.place_id]
        for i in day.ordered_items
        if places[i.place_id].category == "attraction"
        and places[i.place_id].indoor_outdoor is IndoorOutdoor.OUTDOOR
    ]


def weather_issues(
    plan: TripPlan, places: Mapping[int, Place], bad_days: set[int], language: str
) -> list[ValidationIssue]:
    """A warning for every bad-weather day that still has outdoor attractions."""
    issues = []
    for day in plan.days:
        outdoor = outdoor_attractions(day, places) if day.day_number in bad_days else []
        if outdoor:
            names = ", ".join(p.display_name(language) for p in outdoor)
            issues.append(
                ValidationIssue(
                    code="outdoor_in_bad_weather",
                    message=TEXT[language]["outdoor"].format(n=day.day_number, names=names),
                    severity=Severity.WARNING,
                    day_number=day.day_number,
                )
            )
    return issues


def day_header(day_date: date, forecast: Mapping[str, Any] | None, language: str) -> str:
    """E.g. "12 dekabr 2026, şənbə · 🌤️ maks. 9.2° / min. 1.0°"."""
    weekday, month = WEEKDAYS[language][day_date.weekday()], MONTHS[language][day_date.month - 1]
    day = f"{day_date.day} {month} {day_date.year}"
    title = f"{day}, {weekday}" if language == "az" else f"{weekday}, {day}"
    if forecast is None:
        return f"{title} · {TEXT[language]['no_forecast']}"
    temperature = TEXT[language]["temp"].format(
        max=forecast["temp_max_c"], min=forecast["temp_min_c"]
    )
    return f"{title} · {weather_icon(forecast['weather_code'])} {temperature}"


def hotel_price(hotel: Place, travelers: int, currency: str, language: str) -> str:
    """E.g. "~80 AZN / gecə" for all rooms of the group."""
    nightly = hotel.estimated_price_max * hotel_rooms(travelers)
    return f"{price_label(nightly, currency, language)} / {TEXT[language]['per_night']}"
