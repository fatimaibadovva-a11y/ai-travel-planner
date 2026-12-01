"""get_weather: daily forecast from Open-Meteo. The only source of weather data for the agent."""

from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from langchain_core.tools import tool
from pydantic import BaseModel, Field, model_validator

from travel_planner.config import load_settings
from travel_planner.domain import ErrorCode
from travel_planner.tools._base import ToolCallError, open_db, resolve_city, run_tool
from travel_planner.tools._http import get_json

SOURCE = "Open-Meteo"
FORECAST_HORIZON_DAYS = 16
"""Open-Meteo daily forecasts cover today plus the next 15 days."""
MAX_SPAN_DAYS = 30
BAD_WEATHER_PROBABILITY_PCT = 60
# WMO weather codes: drizzle/rain/freezing rain 51-67, snow 71-77, rain showers 80-82,
# snow showers 85-86, thunderstorm 95-99.
BAD_WEATHER_CODES = frozenset(
    [*range(51, 68), *range(71, 78), *range(80, 83), 85, 86, *range(95, 100)]
)
DAILY_FIELDS = (
    "temperature_2m_max,temperature_2m_min,precipitation_probability_max,"
    "precipitation_sum,weather_code"
)


class GetWeatherInput(BaseModel):
    city: str = Field(description="City name in English or Azerbaijani, e.g. 'Gabala' or 'Qəbələ'.")
    start_date: date = Field(description="First trip day (YYYY-MM-DD).")
    end_date: date = Field(description="Last trip day (YYYY-MM-DD), on or after start_date.")

    @model_validator(mode="after")
    def _check_range(self) -> "GetWeatherInput":
        if self.end_date < self.start_date:
            raise ValueError("end_date must be on or after start_date")
        if (self.end_date - self.start_date).days + 1 > MAX_SPAN_DAYS:
            raise ValueError(f"the date range can be at most {MAX_SPAN_DAYS} days")
        return self


class WeatherDayOut(BaseModel):
    date: date
    temp_max_c: float
    temp_min_c: float
    precipitation_probability: int | None
    precipitation_mm: float
    weather_code: int
    is_bad_weather: bool


class WeatherResult(BaseModel):
    city: str
    days: list[WeatherDayOut]
    source: str = SOURCE
    fetched_at: datetime
    out_of_horizon_dates: list[date]
    """Requested dates without a forecast (in the past or beyond the 16-day horizon)."""


def is_bad_weather(probability_pct: int | None, weather_code: int) -> bool:
    return (
        probability_pct is not None and probability_pct >= BAD_WEATHER_PROBABILITY_PCT
    ) or weather_code in BAD_WEATHER_CODES


def fetch_weather(args: GetWeatherInput, today: date | None = None) -> WeatherResult:
    with open_db() as conn:
        city = resolve_city(conn, args.city)
    local_today = today or datetime.now(ZoneInfo(city.timezone)).date()
    horizon_end = local_today + timedelta(days=FORECAST_HORIZON_DAYS - 1)

    requested = [
        args.start_date + timedelta(days=i)
        for i in range((args.end_date - args.start_date).days + 1)
    ]
    in_horizon = [d for d in requested if local_today <= d <= horizon_end]
    out_of_horizon = [d for d in requested if d not in in_horizon]

    days: list[WeatherDayOut] = []
    if in_horizon:
        payload = get_json(
            f"{load_settings().open_meteo_base_url}/forecast",
            {
                "latitude": city.location.lat,
                "longitude": city.location.lon,
                "daily": DAILY_FIELDS,
                "timezone": city.timezone,
                "start_date": in_horizon[0].isoformat(),
                "end_date": in_horizon[-1].isoformat(),
            },
        )
        days = _parse_daily(payload)
    return WeatherResult(
        city=city.name,
        days=days,
        fetched_at=datetime.now(UTC),
        out_of_horizon_dates=out_of_horizon,
    )


def _parse_daily(payload: dict[str, Any]) -> list[WeatherDayOut]:
    try:
        daily = payload["daily"]
        rows = zip(
            daily["time"],
            daily["temperature_2m_max"],
            daily["temperature_2m_min"],
            daily["precipitation_probability_max"],
            daily["precipitation_sum"],
            daily["weather_code"],
            strict=True,
        )
        return [
            WeatherDayOut(
                date=day,
                temp_max_c=t_max,
                temp_min_c=t_min,
                precipitation_probability=prob,
                precipitation_mm=rain or 0.0,
                weather_code=code,
                is_bad_weather=is_bad_weather(prob, code),
            )
            for day, t_max, t_min, prob, rain, code in rows
        ]
    except (KeyError, TypeError, ValueError) as exc:
        raise ToolCallError(
            ErrorCode.PROVIDER_UNAVAILABLE,
            "Open-Meteo returned an unexpected forecast format; weather is unavailable.",
            retryable=True,
        ) from exc


@tool("get_weather", args_schema=GetWeatherInput)
def get_weather(city: str, start_date: date, end_date: date) -> dict[str, Any]:
    """Get the real daily weather forecast (Open-Meteo) for a city and date range.

    Use this before planning any day, and never guess weather. Returns per day: max/min
    temperature, precipitation probability and amount, weather code and is_bad_weather, plus the
    source, fetch time and dates beyond the forecast horizon (tell the user about those).
    """
    args = GetWeatherInput(city=city, start_date=start_date, end_date=end_date)
    return run_tool("get_weather", args, lambda: fetch_weather(args))
