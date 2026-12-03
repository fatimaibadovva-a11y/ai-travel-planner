"""Task 2.3: api.py streams progress events, then a structured result (fake LLM, no network)."""

import sqlite3
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver

from tests.unit.agent.fake_llm import ScriptedLLM
from tests.unit.agent.test_graph import TODAY, env, items, parsed, planning_llm  # noqa: F401
from travel_planner import api
from travel_planner.agent.graph import build_graph


def use_llm(monkeypatch: pytest.MonkeyPatch, llm: ScriptedLLM) -> None:
    graph = build_graph(llm, InMemorySaver(), today=lambda: TODAY)
    monkeypatch.setattr(
        api, "get_graph", lambda model_key="MODEL_CLAUDE", prompt_version="v1": graph
    )


def test_plan_trip_streams_node_and_tool_names_then_the_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_llm(monkeypatch, planning_llm(budget=5000))

    events = list(api.plan_trip("2 günlük Bakı səfəri, 2 nəfər, 5000 AZN", "t1"))

    progress = [e for e in events if e["type"] == "progress"]
    nodes = [e["node"] for e in progress]
    assert nodes[0] == "parse_request" and "compute" in nodes and nodes[-1] == "final"
    tools = {t for e in progress if e["node"] == "tools" for t in e["tools"]}
    assert {"get_weather", "search_places"} <= tools
    result = events[-1]["result"]
    assert result["status"] == "done" and result["answer"].endswith("FINAL ANSWER")
    assert [d["day_number"] for d in result["data"]["plan"]["days"]] == [1, 2]
    assert result["data"]["budget_check"]["within_budget"] is True


def test_day_change_waits_for_approval_and_rejection_keeps_the_plan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    llm = planning_llm(budget=5000)
    use_llm(monkeypatch, llm)
    before = api.final_result(api.plan_trip("2 günlük Bakı səfəri", "t1"))["data"]["plan"]
    llm.structured["ParsedRequest"] = [parsed(intent="update_day", update_day_number=2)]
    llm.structured["DayChoice"] = [{"items": items((13, "morning"), (5, "evening"))}]
    llm.chat.append(AIMessage("KEPT"))

    pending = api.final_result(api.update_day("ikinci günü dəyiş", "t1"))
    assert pending["status"] == "needs_approval"
    assert pending["pending_approval"]["day_number"] == 2 and pending["pending_approval"]["new_day"]

    rejected = api.final_result(api.approve_update("t1", approved=False))
    assert rejected["status"] == "done" and rejected["data"]["plan"] == before


def test_recursion_limit_returns_a_safe_limit_result(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_RECURSION_LIMIT", "3")
    use_llm(monkeypatch, planning_llm(budget=5000))

    result: dict[str, Any] = api.final_result(api.plan_trip("2 günlük Bakı səfəri", "t1"))

    assert result["status"] == "limit"
    assert "limit" in result["answer"].lower()


class OpenAIAuthenticationError(Exception):
    __module__ = "openai"
    status_code = 401


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (
            OpenAIAuthenticationError("sk-or-v1-abcdef123456 plain-secret-value"),
            "LLM 401",
        ),
        (sqlite3.OperationalError("database is locked"), "DB"),
        (RuntimeError("boom"), "APP"),
    ],
)
def test_failure_shows_a_code_and_logs_a_masked_traceback(
    error: Exception,
    code: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    env: Path,  # noqa: F811
) -> None:
    class FailingLLM(ScriptedLLM):
        def with_structured_output(self, *args: Any, **kwargs: Any) -> Any:
            raise error

    monkeypatch.setenv("OPENROUTER_API_KEY", "plain-secret-value")
    use_llm(monkeypatch, FailingLLM())

    result = api.final_result(api.plan_trip("2 günlük Bakı səfəri", "t1"))

    assert result["status"] == "error" and result["answer"].endswith(f"({code})")
    assert "Traceback" in caplog.text and type(error).__name__ in caplog.text
    jsonl = (env.parent / "logs" / "agent.jsonl").read_text(encoding="utf-8")
    for text in (caplog.text, jsonl, result["answer"]):
        assert "abcdef123456" not in text and "plain-secret-value" not in text


def test_missing_model_setting_is_a_result_not_a_crash(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MODEL_SECOND", "")

    result = api.final_result(api.plan_trip("salam", "t1", "MODEL_SECOND"))

    assert result["status"] == "error" and result["answer"].endswith("(LLM)")


def test_changed_api_key_rebuilds_the_graph(monkeypatch: pytest.MonkeyPatch) -> None:
    """A corrected secret must reach a model that already failed with the old key."""
    monkeypatch.setenv("MODEL_SECOND", "openrouter:some/model")
    monkeypatch.setenv("OPENROUTER_API_KEY", "old")
    first = api.get_graph("MODEL_SECOND")
    assert api.get_graph("MODEL_SECOND") is first

    monkeypatch.setenv("OPENROUTER_API_KEY", "new")

    assert api.get_graph("MODEL_SECOND") is not first
