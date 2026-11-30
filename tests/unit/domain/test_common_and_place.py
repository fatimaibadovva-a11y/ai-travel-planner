from datetime import UTC, date, datetime
from typing import Any

import pytest
from pydantic import ValidationError

from travel_planner.domain import ErrorCode, GeoPoint, Place, ToolError, WeatherDay
from travel_planner.domain.itinerary import ItineraryDay


@pytest.mark.parametrize(("lat", "lon"), [(91, 0), (-91, 0), (0, 181), (0, -181)])
def test_coordinates_out_of_range_are_rejected(lat: float, lon: float) -> None:
    with pytest.raises(ValidationError):
        GeoPoint(lat=lat, lon=lon)


def test_valid_timezone_is_accepted() -> None:
    day = ItineraryDay(day_number=1, date=date(2027, 5, 1), city="Baku", timezone="Asia/Baku")
    assert day.timezone == "Asia/Baku"


@pytest.mark.parametrize("timezone", ["Baku", "Asia/Nowhere", "UTC+4", ""])
def test_invalid_timezone_is_rejected(timezone: str) -> None:
    with pytest.raises(ValidationError):
        ItineraryDay(day_number=1, date=date(2027, 5, 1), city="Baku", timezone=timezone)


def valid_place_data(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "place_id": 1,
        "city_id": 1,
        "name": "Example Museum",
        "category": "museum",
        "location": {"lat": 40.0, "lon": 49.0},
        "indoor_outdoor": "indoor",
        "estimated_price_min": "5",
        "estimated_price_max": "10",
        "currency": "AZN",
        "estimated_visit_duration_min": 90,
        "source": "test fixture",
        "last_updated": date(2026, 11, 30),
    }
    data.update(overrides)
    return data


def test_valid_place() -> None:
    place = Place.model_validate(valid_place_data())
    assert place.location.lat == 40.0


def test_place_with_min_price_above_max_is_rejected() -> None:
    with pytest.raises(ValidationError, match="greater than"):
        Place.model_validate(valid_place_data(estimated_price_min="20"))


@pytest.mark.parametrize("duration", [0, -10, 24 * 60 + 1])
def test_place_with_invalid_duration_is_rejected(duration: int) -> None:
    with pytest.raises(ValidationError):
        Place.model_validate(valid_place_data(estimated_visit_duration_min=duration))


def test_place_without_source_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Place.model_validate(valid_place_data(source=" "))


def valid_weather_data(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "date": date(2027, 5, 1),
        "temp_max_c": 22.5,
        "temp_min_c": 14.0,
        "precipitation_probability_pct": 30,
        "precipitation_sum_mm": 1.2,
        "weather_code": 3,
        "source": "test fixture",
        "fetched_at": datetime(2026, 11, 30, 12, 0, tzinfo=UTC),
    }
    data.update(overrides)
    return data


def test_valid_weather_day() -> None:
    assert WeatherDay.model_validate(valid_weather_data()).weather_code == 3


def test_weather_with_min_above_max_is_rejected() -> None:
    with pytest.raises(ValidationError, match="greater than"):
        WeatherDay.model_validate(valid_weather_data(temp_min_c=30))


def test_weather_fetched_at_must_have_timezone() -> None:
    with pytest.raises(ValidationError):
        WeatherDay.model_validate(valid_weather_data(fetched_at=datetime(2026, 11, 30, 12, 0)))


def test_tool_error_requires_a_message() -> None:
    with pytest.raises(ValidationError):
        ToolError(code=ErrorCode.NOT_FOUND, message="")


def test_tool_error_defaults_to_not_retryable() -> None:
    error = ToolError(
        code=ErrorCode.NOT_FOUND,
        message="City 'Baki' not found. Use the English name, e.g. 'Baku'.",
    )
    assert error.retryable is False
    assert error.details == {}
