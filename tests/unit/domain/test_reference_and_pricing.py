from datetime import date
from typing import Any

import pytest
from pydantic import ValidationError

from travel_planner.domain import City, Place, PriceEstimate, normalize_name
from travel_planner.domain.reference import BoundingBox


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Bakı", "bakı"),
        ("  BAKI  ", "baki"),
        ("İsmayıllı", "ismayıllı"),  # capital dotted I must not leave a combining dot
        ("Şəki", "şəki"),
        ("New   York", "new york"),
        ("Straße", "strasse"),  # casefold, not lower
    ],
)
def test_normalize_name(raw: str, expected: str) -> None:
    assert normalize_name(raw) == expected


def city_data(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "city_id": 1,
        "country_code": "AZ",
        "name": "Testcity",
        "location": {"lat": 40.0, "lon": 49.0},
        "timezone": "Asia/Baku",
        "bbox": {"min_lat": 39.9, "max_lat": 40.1, "min_lon": 48.9, "max_lon": 49.1},
        "source": "test fixture",
        "last_updated": date(2026, 11, 30),
    }
    data.update(overrides)
    return data


def test_valid_city() -> None:
    city = City.model_validate(city_data())
    assert city.bbox.contains(city.location)


def test_city_centre_outside_bbox_is_rejected() -> None:
    with pytest.raises(ValidationError, match="outside its bounding box"):
        City.model_validate(city_data(location={"lat": 41.0, "lon": 49.0}))


def test_inverted_bbox_is_rejected() -> None:
    with pytest.raises(ValidationError):
        BoundingBox(min_lat=40.1, max_lat=39.9, min_lon=48.9, max_lon=49.1)


def estimate_data(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "city_id": 1,
        "kind": "meal",
        "tier": "budget",
        "unit": "per_meal",
        "amount_min": "8",
        "amount_expected": "12",
        "amount_max": "18",
        "currency": "AZN",
        "source": "test fixture",
        "last_updated": date(2026, 11, 30),
    }
    data.update(overrides)
    return data


def test_valid_price_estimate() -> None:
    assert PriceEstimate.model_validate(estimate_data()).unit == "per_meal"


@pytest.mark.parametrize(
    ("kind", "unit"),
    [("accommodation", "per_meal"), ("meal", "per_km"), ("intercity_transport", "per_ride")],
)
def test_price_estimate_unit_must_fit_kind(kind: str, unit: str) -> None:
    with pytest.raises(ValidationError, match="is not valid for"):
        PriceEstimate.model_validate(estimate_data(kind=kind, unit=unit))


def test_price_estimate_range_must_be_ordered() -> None:
    with pytest.raises(ValidationError):
        PriceEstimate.model_validate(estimate_data(amount_expected="20"))


def test_place_osm_type_and_id_must_be_set_together() -> None:
    base = {
        "place_id": 1,
        "city_id": 1,
        "name": "Example",
        "category": "museum",
        "location": {"lat": 40.0, "lon": 49.0},
        "indoor_outdoor": "indoor",
        "estimated_price_min": "0",
        "estimated_price_max": "0",
        "currency": "AZN",
        "estimated_visit_duration_min": 60,
        "source": "test fixture",
        "last_updated": date(2026, 11, 30),
    }
    assert Place.model_validate({**base, "osm_type": "way", "osm_id": 123}).osm_id == 123
    with pytest.raises(ValidationError, match="together"):
        Place.model_validate({**base, "osm_type": "way"})
