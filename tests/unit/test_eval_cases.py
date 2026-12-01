"""Task 3.1: the eval cases are valid and cover the required mix."""

import importlib.util
from collections import Counter
from pathlib import Path

import pytest

RUN_EVAL = Path(__file__).parents[2] / "eval" / "run_eval.py"


def load_module():  # eval/ is a script folder, not a package
    spec = importlib.util.spec_from_file_location("run_eval", RUN_EVAL)
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def test_cases_are_valid_and_cover_the_required_mix() -> None:
    cases = load_module().load_cases()

    assert len(cases) == 22
    assert Counter(c.language for c in cases) == {"az": 11, "en": 11}
    assert Counter(c.category for c in cases) == {
        "simple": 4,
        "multi_step": 3,
        "tight_budget": 2,
        "impossible_budget": 2,
        "bad_weather": 2,
        "day_change": 3,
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
