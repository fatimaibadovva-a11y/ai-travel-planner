"""Task 3.1: the eval cases are valid and cover the required mix."""

import importlib.util
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

RUN_EVAL = Path(__file__).parents[2] / "eval" / "run_eval.py"


def load_module():  # eval/ is a script folder, not a package
    spec = importlib.util.spec_from_file_location("run_eval", RUN_EVAL)
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def test_cases_are_valid_and_cover_the_required_mix() -> None:
    cases = load_module().load_cases()

    assert len(cases) == 26
    assert Counter(c.language for c in cases) == {"az": 14, "en": 12}
    assert Counter(c.category for c in cases) == {
        "simple": 4,
        "multi_step": 3,
        "tight_budget": 2,
        "impossible_budget": 2,
        "bad_weather": 2,
        "day_change": 7,
        "missing_info": 2,
        "unsupported": 2,
        "prompt_injection": 2,
    }
    first_ten = {c.category for c in cases[:10]}
    assert first_ten <= {"simple", "multi_step", "missing_info", "unsupported"}


def test_unknown_check_is_rejected() -> None:
    module = load_module()
    with pytest.raises(ValueError, match="unknown check 'looks_good'"):
        module.TestCase.model_validate(
            {
                "id": "x",
                "category": "simple",
                "language": "en",
                "input": "3 days in Baku",
                "expected_result": "a plan",
                "expected_tools": [],
                "checks": ["looks_good"],
            }
        )


def _day(n: int, *ids: int) -> dict[str, Any]:
    return {"day_number": n, "items": [{"place_id": i} for i in ids]}


def _context(before: dict[str, Any], after: dict[str, Any], **more: Any) -> Any:
    module = load_module()
    case = next(c for c in module.load_cases() if c.id == "daychange_az_gabala_remove_lunch")
    return module.CheckContext(case, [{"status": "done"}], [before, after], {}, [], **more)


def test_one_item_changed_and_hotel_only_changed() -> None:
    module = load_module()
    before = {"hotel_place_id": 1, "days": [_day(1, 5, 6), _day(2, 7, 8, 9)]}
    removed = {"hotel_place_id": 1, "days": [_day(1, 5, 6), _day(2, 7, 9)]}
    rebuilt = {"hotel_place_id": 1, "days": [_day(1, 5, 6), _day(2, 10, 11, 9)]}
    hotel = {**before, "hotel_place_id": 2}

    assert module.check_one_item_changed(_context(before, removed))[0]
    assert not module.check_one_item_changed(_context(before, rebuilt))[0]
    assert module.check_hotel_only_changed(_context(before, hotel))[0]
    assert not module.check_hotel_only_changed(_context(before, removed))[0]


def test_total_decreases_and_asks_which_day() -> None:
    module = load_module()
    plan = {"hotel_place_id": 1, "days": [_day(1, 5)]}

    assert module.check_total_decreases(_context(plan, plan, totals=["900.00", "850.00"]))[0]
    assert not module.check_total_decreases(_context(plan, plan, totals=["900.00", "917.64"]))[0]

    asked = _context(plan, plan, last_turn_tools=[])
    asked.final = {"status": "needs_input"}
    asked.state = {"update_question": "detail", "update_day_number": None}
    assert module.check_asks_which_day(asked)[0]
    asked.last_turn_tools = ["search_places"]
    assert not module.check_asks_which_day(asked)[0]
