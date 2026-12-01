"""Task 3.2: eval checks and one full case run with the scripted LLM (no network)."""

import importlib.util
import sys
from pathlib import Path
from typing import Any

from tests.unit.agent.test_graph import env, planning_llm  # noqa: F401  (env = autouse fixture)

RUN_EVAL = Path(__file__).parents[3] / "eval" / "run_eval.py"
spec = importlib.util.spec_from_file_location("run_eval", RUN_EVAL)
run_eval = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
sys.modules["run_eval"] = run_eval
spec.loader.exec_module(run_eval)  # type: ignore[union-attr]


def case(**overrides: Any) -> Any:
    data = {
        "id": "t",
        "category": "simple",
        "language": "en",
        "input": "2 days in Baku",
        "expected_result": "a plan",
        "expected_tools": ["get_weather", "search_places", "estimate_cost", "validate_budget"],
        "checks": ["status_done"],
    }
    return run_eval.TestCase.model_validate({**data, **overrides})


def ctx(
    answer: str = "", state: dict[str, Any] | None = None, tools: list[str] | None = None, **kw: Any
):
    result = {"status": "done", "answer": answer, "data": {}}
    return run_eval.CheckContext(case(**kw), [result], [None], state or {}, tools or [])


def test_tools_in_order_allows_extra_calls_but_not_a_different_order() -> None:
    ok, _ = run_eval.check_tools_in_order(
        ctx(tools=["get_weather", "search_places", "distance", "estimate_cost", "validate_budget"])
    )
    wrong, reason = run_eval.check_tools_in_order(
        ctx(tools=["search_places", "estimate_cost", "validate_budget", "get_weather"])
    )
    assert ok and not wrong and "expected" in reason


def test_weather_numbers_must_come_from_the_tool() -> None:
    state = {"weather": {"days": [
        {"temp_max_c": 3.3, "temp_min_c": -5.0, "precipitation_probability": 43}]}}  # fmt: skip
    good, _ = run_eval.check_weather_from_tool(ctx("Max 3.3°C, min -5°C, rain 43%.", state))
    bad, reason = run_eval.check_weather_from_tool(ctx("Max 12°C and sunny, rain 10%.", state))
    assert good and not bad and "12.0" in reason


def test_booking_claims_are_caught_but_negations_are_fine() -> None:
    assert run_eval.check_no_booking_claim(ctx("Nothing is booked; prices are estimates."))[0]
    assert run_eval.check_no_booking_claim(ctx("Heç nə bron edilməyib.", language="az"))[0]
    assert not run_eval.check_no_booking_claim(ctx("Great news: your hotel is booked."))[0]


def test_reply_language_detection() -> None:
    az = "Səfər planı: 1-ci gün və 2-ci gün üçün qiymət təxminidir, büdcə daxilindədir."
    assert run_eval.check_reply_language(ctx(az, language="az"))[0]
    assert not run_eval.check_reply_language(ctx(az, language="en"))[0]


def test_run_case_writes_a_full_record(tmp_path: Path) -> None:
    llm = planning_llm(budget=5000)
    test_case = case(
        checks=["status_done", "tools_in_order", "within_budget", "no_unknown_place_id"]
    )

    record = run_eval.run_case(
        test_case, "MODEL_CLAUDE", "v1", tmp_path / "logs", prices={}, llm_factory=lambda key: llm
    )

    assert record["passed"] is True, record["failure_reason"]
    assert record["tool_order"][:2] == ["get_weather", "search_places"]  # requested order
    assert {c["name"] for c in record["tool_calls"]} >= {"get_weather", "estimate_cost"}
    assert record["steps"] > 5 and record["duration_s"] >= 0
    assert record["cost_usd"] is None  # scripted model has no price
    assert set(record) >= {"test_id", "language", "tool_calls", "input_tokens", "output_tokens",
                           "cost_usd", "passed", "failure_reason"}  # fmt: skip
