from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from travel_planner.domain import Mobility, Pace, TripRequest
from travel_planner.domain.trip import MAX_TRIP_DAYS


def valid_trip_data(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "destinations": [{"city": "Sheki", "country_code": "AZ"}],
        "start_date": date(2027, 5, 1),
        "end_date": date(2027, 5, 3),
        "travelers": 2,
        "budget": {"amount": "400", "currency": "AZN"},
        "language": "az",
    }
    data.update(overrides)
    return data


def test_valid_request_uses_defaults_for_optional_fields() -> None:
    trip = TripRequest.model_validate(valid_trip_data())

    assert trip.duration_days == 3
    assert trip.budget.amount == Decimal("400")
    assert trip.pace is Pace.MODERATE
    assert trip.mobility is Mobility.FULL
    assert trip.includes_outbound_transport is False
    assert trip.interests == ()


def test_one_day_trip_is_allowed() -> None:
    trip = TripRequest.model_validate(valid_trip_data(end_date=date(2027, 5, 1)))
    assert trip.duration_days == 1


def test_codes_are_normalised() -> None:
    trip = TripRequest.model_validate(
        valid_trip_data(
            budget={"amount": "100", "currency": " eur "},
            language="EN",
            destinations=[{"city": "Baku", "country_code": "az"}],
        )
    )
    assert trip.budget.currency == "EUR"
    assert trip.language == "en"
    assert trip.destinations[0].country_code == "AZ"


def test_end_before_start_is_rejected() -> None:
    with pytest.raises(ValidationError, match="before start_date"):
        TripRequest.model_validate(valid_trip_data(end_date=date(2027, 4, 30)))


def test_trip_longer_than_maximum_is_rejected() -> None:
    with pytest.raises(ValidationError, match="maximum"):
        TripRequest.model_validate(
            valid_trip_data(start_date=date(2027, 1, 1), end_date=date(2027, 1, MAX_TRIP_DAYS + 1))
        )


@pytest.mark.parametrize("amount", ["-1", "-0.01"])
def test_negative_budget_is_rejected(amount: str) -> None:
    with pytest.raises(ValidationError):
        TripRequest.model_validate(valid_trip_data(budget={"amount": amount, "currency": "AZN"}))


def test_zero_budget_is_rejected() -> None:
    with pytest.raises(ValidationError, match="greater than zero"):
        TripRequest.model_validate(valid_trip_data(budget={"amount": "0", "currency": "AZN"}))


@pytest.mark.parametrize("currency", ["AZ", "AZNN", "A1N", "", "manat"])
def test_invalid_currency_code_is_rejected(currency: str) -> None:
    with pytest.raises(ValidationError):
        TripRequest.model_validate(valid_trip_data(budget={"amount": "100", "currency": currency}))


@pytest.mark.parametrize("travelers", [0, -1, 51])
def test_traveler_count_out_of_range_is_rejected(travelers: int) -> None:
    with pytest.raises(ValidationError):
        TripRequest.model_validate(valid_trip_data(travelers=travelers))


def test_request_without_destinations_is_rejected() -> None:
    with pytest.raises(ValidationError):
        TripRequest.model_validate(valid_trip_data(destinations=[]))


def test_blank_city_is_rejected() -> None:
    with pytest.raises(ValidationError):
        TripRequest.model_validate(valid_trip_data(destinations=[{"city": "   "}]))


def test_unknown_field_is_rejected() -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        TripRequest.model_validate(valid_trip_data(hotel_name="Invented Hotel"))


def test_request_is_immutable() -> None:
    trip = TripRequest.model_validate(valid_trip_data())
    with pytest.raises(ValidationError):
        trip.travelers = 5  # type: ignore[misc]
