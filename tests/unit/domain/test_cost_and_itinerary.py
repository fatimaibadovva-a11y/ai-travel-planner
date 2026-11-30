from datetime import date, time
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from travel_planner.domain import (
    CostBreakdown,
    CostLineItem,
    ItemKind,
    Itinerary,
    ItineraryDay,
    ItineraryItem,
    Severity,
    ValidationIssue,
    ValidationResult,
)


def line_item(**overrides: Any) -> CostLineItem:
    data: dict[str, Any] = {
        "category": "meals",
        "description": "Lunch",
        "amount_min": "10",
        "amount_expected": "15",
        "amount_max": "20",
        "currency": "AZN",
        "source": "test fixture",
    }
    data.update(overrides)
    return CostLineItem.model_validate(data)


def test_cost_line_item_range_must_be_ordered() -> None:
    with pytest.raises(ValidationError, match="amount_min <= amount_expected <= amount_max"):
        line_item(amount_expected="25")


def test_cost_line_item_rejects_negative_amount() -> None:
    with pytest.raises(ValidationError):
        line_item(amount_min="-1")


def test_breakdown_totals_use_exact_decimal_arithmetic() -> None:
    breakdown = CostBreakdown(
        currency="AZN",
        items=(
            line_item(amount_min="0.1", amount_expected="0.1", amount_max="0.1"),
            line_item(amount_min="0.2", amount_expected="0.2", amount_max="0.2"),
        ),
    )
    assert breakdown.total_expected == Decimal("0.3")


def test_empty_breakdown_totals_are_zero() -> None:
    breakdown = CostBreakdown(currency="AZN")
    assert breakdown.total_min == breakdown.total_expected == breakdown.total_max == Decimal(0)


def test_breakdown_rejects_mixed_currencies() -> None:
    with pytest.raises(ValidationError, match="convert these currencies first: EUR"):
        CostBreakdown(currency="AZN", items=(line_item(), line_item(currency="EUR")))


def item(start: str, end: str, **overrides: Any) -> ItineraryItem:
    data: dict[str, Any] = {
        "kind": "activity",
        "title": "Visit",
        "place_id": 1,
        "start_time": time.fromisoformat(start),
        "end_time": time.fromisoformat(end),
    }
    data.update(overrides)
    return ItineraryItem.model_validate(data)


def day(number: int, day_date: date, items: tuple[ItineraryItem, ...] = ()) -> ItineraryDay:
    return ItineraryDay(
        day_number=number, date=day_date, city="Baku", timezone="Asia/Baku", items=items
    )


def test_item_must_end_after_it_starts() -> None:
    with pytest.raises(ValidationError, match="not after"):
        item("12:00", "11:00")


def test_activity_requires_place_id() -> None:
    with pytest.raises(ValidationError, match="place_id"):
        item("10:00", "11:00", place_id=None)


def test_meal_without_place_id_is_allowed() -> None:
    meal = item("13:00", "14:00", kind="meal", title="Lunch", place_id=None)
    assert meal.kind is ItemKind.MEAL


def test_overlapping_items_are_rejected() -> None:
    with pytest.raises(ValidationError, match="without overlap"):
        day(1, date(2027, 5, 1), (item("10:00", "12:00"), item("11:30", "13:00")))


def test_back_to_back_items_are_allowed() -> None:
    result = day(1, date(2027, 5, 1), (item("10:00", "12:00"), item("12:00", "13:00")))
    assert len(result.items) == 2


def test_itinerary_days_must_be_numbered_in_order() -> None:
    with pytest.raises(ValidationError, match="numbered"):
        Itinerary(days=(day(1, date(2027, 5, 1)), day(3, date(2027, 5, 2))))


def test_itinerary_days_must_be_consecutive() -> None:
    with pytest.raises(ValidationError, match="consecutive"):
        Itinerary(days=(day(1, date(2027, 5, 1)), day(2, date(2027, 5, 3))))


def test_itinerary_needs_at_least_one_day() -> None:
    with pytest.raises(ValidationError):
        Itinerary(days=())


def test_get_day_returns_day_or_explains_range() -> None:
    itinerary = Itinerary(days=(day(1, date(2027, 5, 1)), day(2, date(2027, 5, 2))))
    assert itinerary.get_day(2).date == date(2027, 5, 2)
    with pytest.raises(KeyError, match="days 1 to 2"):
        itinerary.get_day(3)


def test_replacing_one_day_leaves_other_days_equal() -> None:
    original = Itinerary(
        days=(
            day(1, date(2027, 5, 1), (item("10:00", "11:00"),)),
            day(2, date(2027, 5, 2), (item("10:00", "11:00"),)),
            day(3, date(2027, 5, 3), (item("10:00", "11:00"),)),
        )
    )
    new_day_2 = day(2, date(2027, 5, 2), (item("15:00", "16:00", place_id=7),))
    updated = original.model_copy(update={"days": (original.days[0], new_day_2, original.days[2])})

    assert updated.days[0] == original.days[0]
    assert updated.days[2] == original.days[2]
    assert updated.days[1] != original.days[1]
    assert original.days[1].items[0].place_id == 1  # original object is unchanged


def test_validation_result_is_valid_only_without_errors() -> None:
    warning = ValidationIssue(code="rain_risk", message="Rain likely", severity=Severity.WARNING)
    error = ValidationIssue(code="over_budget", message="Over by 50 AZN", severity=Severity.ERROR)

    assert ValidationResult(issues=(warning,)).is_valid is True
    result = ValidationResult(issues=(warning, error))
    assert result.is_valid is False
    assert result.errors == (error,)
