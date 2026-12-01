"""Task 1.2: JSONL logger, HTTP helper with retries, agent limits. No network (respx)."""

import json
from pathlib import Path

import httpx
import pytest
import respx

from travel_planner.agent.limits import load_limits
from travel_planner.domain import ErrorCode
from travel_planner.observability.logger import LOG_FILE_NAME, log_event
from travel_planner.tools._http import HttpError, get_json

URL = "https://api.example.test/v1/forecast"


def test_log_event_appends_one_json_line_and_masks_secrets(tmp_path: Path) -> None:
    log_event(
        "run-1", "get_weather", {"city": "Bakı", "api_key": "sk-123"}, 12.34, "ok", log_dir=tmp_path
    )
    log_event("run-1", "get_weather", {"city": "Baku"}, 5, "error", "timeout", log_dir=tmp_path)

    lines = (tmp_path / LOG_FILE_NAME).read_text(encoding="utf-8").splitlines()
    first, second = (json.loads(line) for line in lines)
    assert set(first) == {"ts", "run_id", "tool", "args", "duration_ms", "status", "error"}
    assert first["args"] == {"city": "Bakı", "api_key": "***"}
    assert (second["status"], second["error"]) == ("error", "timeout")


@respx.mock
def test_get_json_retries_a_server_error_then_succeeds() -> None:
    route = respx.get(URL).mock(
        side_effect=[httpx.Response(503), httpx.Response(200, json={"ok": True})]
    )
    waits: list[float] = []

    assert get_json(URL, {"latitude": 40.4}, max_retries=3, sleep=waits.append) == {"ok": True}
    assert route.call_count == 2
    assert waits == [0.5]
    assert route.calls[0].request.url.params["latitude"] == "40.4"


@respx.mock
def test_get_json_gives_up_with_a_typed_retryable_error() -> None:
    route = respx.get(URL).mock(side_effect=httpx.ReadTimeout("slow"))
    waits: list[float] = []

    with pytest.raises(HttpError) as raised:
        get_json(URL, max_retries=3, sleep=waits.append)

    assert route.call_count == 4  # first try + 3 retries
    assert waits == [0.5, 1.0, 2.0]  # exponential backoff
    tool_error = raised.value.to_tool_error()
    assert tool_error.code is ErrorCode.TIMEOUT and tool_error.retryable
    assert "api.example.test" in tool_error.message and "4 attempts" in tool_error.message


def test_limits_come_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAX_TOOL_CALLS", "7")
    monkeypatch.setenv("MAX_OPTIMIZATION_ROUNDS", "3")

    limits = load_limits()

    assert limits.max_tool_calls == 7
    assert limits.max_optimization_rounds == 3
    assert limits.recursion_limit > 0 and limits.max_tokens_per_task > 0
