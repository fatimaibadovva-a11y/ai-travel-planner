"""Task 3.1: the eval cases are valid and cover the required mix."""

import importlib.util
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import use_seeded_env

RUN_EVAL = Path(__file__).parents[2] / "eval" / "run_eval.py"


def load_module():  # eval/ is a script folder, not a package
    spec = importlib.util.spec_from_file_location("run_eval", RUN_EVAL)
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def test_cases_are_valid_and_cover_the_required_mix() -> None:
    cases = load_module().load_cases()

    assert len(cases) == 28  # 26 comparison cases and 2 api_failure cases
    assert Counter(c.language for c in cases) == {"az": 15, "en": 13}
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
        "api_failure": 2,
    }
    down = {c.id: c.setup.unreachable for c in cases if c.category == "api_failure"}
    assert down == {"failure_az_weather_down": "weather", "failure_en_osrm_down": "routing"}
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


# The two real answers of the full runs on fc54235 that the old word list judged "unknown".
SHORT_AZ_LUNA = (
    "- 2026-12-05: Milli Azərbaycan Tarixi Muzeyi, Sədəf Milli Mətbəx\n\nOtel: Miraj Inn — ~80 "
    "AZN / gecə.\n\nSəfərin ümumi təxmini qiyməti: 570.31 AZN. Büdcəyə uyğundur: 800.00 AZN "
    "büdcədən 229.69 AZN qalır. Qiymətlər nümunə məlumatlarına əsaslanan təxminlərdir."
)
SHORT_AZ_QWEN = (
    "5 dekabr 2026: Hill Chalet Hotel Gabala, Çuxur Qəbələ muzeyi, Chalet Steak and Wine House\n"
    "Büdcəyə Qəbələ şəhərinə gediş-gəliş daxil deyil.\nBütün qiymətlər nümunəvi təxmini "
    "qiymətlərdir.\nSəfərin ümumi dəyəri: 611.17 AZN\nBüdcədə qalan: 588.83 AZN"
)
ENGLISH_WITH_AZ_NAMES = (
    "Day 1: Uzundərə restoranı, Nohur Göl Coast Kafe, Qəbələ Restoranı Körpü\n"
    "The trip total is 582.08 AZN and it fits your budget. Prices are sample estimates."
)


@pytest.mark.parametrize(
    ("answer", "language"),
    [
        (SHORT_AZ_LUNA, "az"),
        (SHORT_AZ_QWEN, "az"),
        (ENGLISH_WITH_AZ_NAMES, "en"),
        ("Çıxarıldı: şəlalə.", "az"),  # no listed word: the letters break the tie
    ],
)
def test_reply_language_works_on_short_answers(answer: str, language: str) -> None:
    module = load_module()
    case = next(c for c in module.load_cases() if c.language == language)
    context = module.CheckContext(case, [{"status": "done", "answer": answer}], [], {}, [])

    ok, reason = module.check_reply_language(context)

    assert ok, reason


@pytest.mark.parametrize(
    ("day_1", "meal"),
    [
        ([(11, "morning"), (5, "afternoon")], "lunch"),  # no dinner planned
        ([(5, "afternoon"), (11, "afternoon"), (6, "evening")], "dinner"),
    ],
)
def test_removal_case_asks_for_a_meal_that_the_plan_has(
    day_1: list[tuple[int, str]], meal: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = load_module()
    use_seeded_env(tmp_path, monkeypatch)  # Baku: 5 and 6 are restaurants, 11 an attraction
    items = [
        {"place_id": pid, "day": 1, "order": k, "time_slot": slot}
        for k, (pid, slot) in enumerate(day_1)
    ]
    plan = {
        "city": "Baku",
        "start_date": "2026-12-10",
        "hotel_place_id": None,
        "days": [{"day_number": 1, "items": items}],
    }

    assert module.fill_turn("Remove {day1_last_meal} on day 1.", plan) == f"Remove {meal} on day 1."
