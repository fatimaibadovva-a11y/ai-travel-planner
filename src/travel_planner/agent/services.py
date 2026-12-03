"""What the user must know when Open-Meteo or OSRM failed, and the guard against invented weather.

All notes are written by code. There is no weather fallback: without a forecast, the LLM's text must
not contain weather facts, and this module removes them.
"""

import re
from collections.abc import Collection, Iterable
from datetime import date, timedelta
from typing import Any

MONTHS = {
    "az": "yanvar fevral mart aprel may iyun iyul avqust sentyabr oktyabr noyabr dekabr",
    "en": "january february march april may june july august september october november december",
}
NOTES = {
    "weather_unavailable": {
        "az": "Hava proqnozu alınmadı (Open-Meteo əlçatan deyil). Plan havanı nəzərə almadan "
        "qurulub.",
        "en": "The weather forecast is unavailable (Open-Meteo could not be reached). The plan "
        "does not take the weather into account.",
    },
    "weather_unavailable_question": {
        "az": "Hava proqnozu alınmadı (Open-Meteo əlçatan deyil).",
        "en": "The weather forecast is unavailable (Open-Meteo could not be reached).",
    },
    "weather_partial": {
        "az": "Bu tarixlər üçün proqnoz yoxdur: {dates}.",
        "en": "No forecast for these dates: {dates}.",
    },
    "routing_fallback": {
        "az": "Marşrut xidməti (OSRM) cavab vermədi; məsafə və vaxtlar düz xətt üzrə təxminidir, "
        "taksi xərci də təxminidir.",
        "en": "The routing service (OSRM) did not respond; distances, times and taxi costs are "
        "straight-line estimates.",
    },
    "weather_not_asked": {
        "az": "Hava barədə yalnız proqnozdan məlumat verirəm: şəhəri və tarixi yazın.",
        "en": "I only give weather from the forecast: please name the city and the date.",
    },
}

_NUMBERS = re.compile(
    r"°|\d\s*(?:dərəcə|degree|celsi)\w*"
    r"|(?:yağıntı|yağış|ehtimal|precipitation|chance|rain)\w*[^.\n]{0,30}\d+\s*%"
    r"|\d+\s*%[^.\n]{0,30}(?:yağıntı|yağış|ehtimal|precipitation|chance|rain)"
    r"|[☀🌤⛅☁🌧🌨⛈🌫🌦❄]",
    re.IGNORECASE,
)
_WORDS = re.compile(
    r"\b(?:yağış\w*|yağmur\w*|qar|qarlı|qar yağ\w*|günəşli|buludlu\w*|bulud\w*|külək\w*|duman\w*|"
    r"şaxta\w*|isti olacaq|soyuq olacaq|"
    r"rain|rainy|rains|raining|rainfall|showers?|snow|snowy|snowing|snowfall|sunny|sunshine|"
    r"clouds?|cloudy|overcast|winds?|windy|foggy|storms?|stormy|thunder\w*)\b",
    re.IGNORECASE,
)
_TIMED_LINE = re.compile(r"^[\s\-*|•]*\d{1,2}:\d{2}")
_PARTS = re.compile(r"((?<=[.!?])\s+|\s+·\s+)")


def weather_status(weather: dict[str, Any] | None, dates: Iterable[date]) -> dict[str, Any]:
    """``ok``, ``partial`` (with the dates that have no forecast) or ``unavailable``."""
    if not weather or not (weather.get("days") or weather.get("out_of_horizon_dates")):
        return {"status": "unavailable", "missing_dates": []}
    known = {day["date"] for day in weather.get("days", [])}
    missing = [d.isoformat() for d in dates if d.isoformat() not in known]
    return {"status": "partial" if missing else "ok", "missing_dates": missing}


def weather_failure(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Code and short message of the last failed get_weather call (no keys, no stack trace)."""
    last = results[-1] if results else {}
    return {
        "code": last.get("code", "no_forecast"),
        "reason": last.get("message", "get_weather returned no forecast"),
    }


def routing_status(cost: dict[str, Any] | None) -> dict[str, Any]:
    rides = [
        ride
        for day in (cost or {}).get("days", [])
        for ride in (day.get("from_hotel"), *day["legs"], day.get("to_hotel"))
        if ride
    ]
    approximate = sum(bool(ride.get("fallback")) for ride in rides)
    return {"status": "fallback" if approximate else "ok", "approximate_legs": approximate}


def service_notes(
    weather: dict[str, Any] | None, routing: dict[str, Any] | None, question: bool = False
) -> list[dict[str, Any]]:
    """``[{service, status, message_az, message_en}]`` for everything that is not normal."""

    def note(service: str, status: str, key: str, **values: str) -> dict[str, Any]:
        messages = {f"message_{lang}": NOTES[key][lang].format(**values) for lang in ("az", "en")}
        return {"service": service, "status": status, **messages}

    notes = []
    if weather and weather["status"] == "unavailable":
        key = "weather_unavailable_question" if question else "weather_unavailable"
        notes.append(note("weather", "unavailable", key))
    elif weather and weather["status"] == "partial":
        dates = ", ".join(weather["missing_dates"])
        notes.append(note("weather", "partial", "weather_partial", dates=dates))
    if routing and routing["status"] == "fallback":
        notes.append(note("routing", "fallback", "routing_fallback"))
    return notes


def _day_markers(day: date, number: int | None) -> re.Pattern[str]:
    """How an answer may refer to a day: "5 dekabr", "December 5", "2026-12-05", "Day 2" ..."""
    names = [MONTHS[lang].split()[day.month - 1] for lang in ("az", "en")]
    forms = [day.isoformat()]
    for name in names:
        forms += [rf"{day.day}(?:st|nd|rd|th)?\s+{name}", rf"{name}\s+{day.day}(?!\d)"]
    if number:
        forms += [rf"{number}-\w{{2}}\s+gün", rf"day\s+{number}(?!\d)", rf"gün\s+{number}(?!\d)"]
    return re.compile(rf"(?<!\d)(?:{'|'.join(forms)})", re.IGNORECASE)


def remove_weather_facts(
    text: str, missing: Collection[date] | None = None, start: date | None = None, days: int = 0
) -> str:
    """Drop sentences with weather facts.

    ``missing=None``: no forecast at all, so every weather fact goes. Otherwise only facts in the
    parts of the text about the ``missing`` days of the trip (``start``, ``days``).
    """
    trip = [start + timedelta(days=i) for i in range(days)] if start else []
    markers = [(day, _day_markers(day, i)) for i, day in enumerate(trip, start=1)]
    current: date | None = None
    lines = []
    for line in text.split("\n"):
        pieces = _PARTS.split(line)
        kept = ""
        removed = False
        for index in range(0, len(pieces), 2):
            piece = pieces[index]
            separator = pieces[index - 1] if index else ""
            current = next((day for day, marker in markers if marker.search(piece)), current)
            unknown = missing is None or (current is not None and current in missing)
            # Words such as "Rain" may be part of a place name in a schedule row ("13:00 ...").
            fact = _NUMBERS.search(piece) or (not _TIMED_LINE.match(line) and _WORDS.search(piece))
            if unknown and fact:
                removed = True
            else:
                kept += (separator if kept else "") + piece
        if not removed or re.search(r"\w", kept):
            lines.append(kept)
    return "\n".join(lines).strip()
