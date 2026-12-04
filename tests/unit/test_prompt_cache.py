"""Prompt caching: what is sent to each provider, and how cached tokens are counted and priced."""

import json
from pathlib import Path
from typing import Any

import httpx2
import pytest
import yaml
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from tests.unit.agent.test_eval_runner import run_eval
from travel_planner.agent.graph import _tokens
from travel_planner.agent.llm import (
    CACHE_CONTROL,
    bind_loop_tools,
    cache_tokens,
    get_llm,
    with_cached_system,
)
from travel_planner.tools.registry import LLM_TOOLS

ROOT = Path(__file__).parents[2]


@pytest.fixture(autouse=True)
def models(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)  # no real .env is loaded
    for key in ("ANTHROPIC_BASE_URL", "ANTHROPIC_API_URL"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("MODEL_CLAUDE", "anthropic:claude-test")
    monkeypatch.setenv("MODEL_SECOND", "openrouter:vendor/test-model")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")


def loop_messages() -> list[Any]:
    """A planner request in the middle of its tool loop."""
    call = {"name": "get_weather", "args": {}, "id": "toolu_1", "type": "tool_call"}
    return [
        SystemMessage("system prompt"),
        HumanMessage("task"),
        AIMessage("", tool_calls=[call]),
        ToolMessage("{}", tool_call_id="toolu_1"),
    ]


ANTHROPIC_REPLY = {
    "id": "msg_1",
    "type": "message",
    "role": "assistant",
    "model": "claude-test",
    "content": [{"type": "text", "text": "READY"}],
    "stop_reason": "end_turn",
    "usage": {
        "input_tokens": 100,
        "cache_read_input_tokens": 800,
        "cache_creation_input_tokens": 50,
        "cache_creation": {"ephemeral_5m_input_tokens": 50},
        "output_tokens": 10,
    },
}
OPENAI_REPLY = {
    "id": "c",
    "object": "chat.completion",
    "created": 0,
    "model": "vendor/test-model",
    "choices": [
        {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}
    ],
}


@pytest.fixture(autouse=True)
def wire(monkeypatch: pytest.MonkeyPatch) -> list[bytes]:
    """The bodies the model SDKs send. They use httpx2, which respx does not intercept, so the
    transport itself is replaced; nothing reaches the network."""
    bodies: list[bytes] = []

    def handle(transport: Any, request: httpx2.Request) -> httpx2.Response:
        bodies.append(request.read())
        claude = request.url.host == "api.anthropic.com"
        return httpx2.Response(200, json=ANTHROPIC_REPLY if claude else OPENAI_REPLY)

    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", handle)
    return bodies


def count_markers(value: Any) -> int:
    if isinstance(value, dict):
        return ("cache_control" in value) + sum(count_markers(v) for v in value.values())
    if isinstance(value, list):
        return sum(count_markers(v) for v in value)
    return 0


def test_claude_loop_request_marks_system_last_tool_and_the_request_end(wire: list[bytes]) -> None:
    llm = get_llm("MODEL_CLAUDE")
    messages = loop_messages()

    bind_loop_tools(llm, LLM_TOOLS).invoke(with_cached_system(llm, messages))

    body = json.loads(wire[-1])
    assert body["system"] == [
        {"type": "text", "text": "system prompt", "cache_control": CACHE_CONTROL}
    ]
    assert [tool["name"] for tool in body["tools"]] == [tool.name for tool in LLM_TOOLS]
    assert body["tools"][-1]["cache_control"] == CACHE_CONTROL
    assert all("cache_control" not in tool for tool in body["tools"][:-1])
    assert body["cache_control"] == CACHE_CONTROL  # the API puts it on the last block
    assert count_markers(body) == 3  # the API allows 4
    assert messages[0].content == "system prompt"  # the stored message is not changed


def test_openai_compatible_request_has_no_cache_control(wire: list[bytes]) -> None:
    llm = get_llm("MODEL_SECOND")

    bind_loop_tools(llm, LLM_TOOLS).invoke(with_cached_system(llm, loop_messages()))

    sent = wire[-1].decode()
    assert "cache_control" not in sent
    assert json.loads(sent)["messages"][0] == {"role": "system", "content": "system prompt"}


def test_cached_input_still_counts_toward_the_token_limit() -> None:
    response = get_llm("MODEL_CLAUDE").invoke("hi")

    assert response.usage_metadata is not None
    assert response.usage_metadata["input_tokens"] == 950  # 100 new + 800 read + 50 written
    assert cache_tokens(response.usage_metadata) == (800, 50)
    assert _tokens(response) == 960


@pytest.mark.parametrize(
    ("details", "expected"),
    [
        (None, (0, 0)),
        ({"cache_read": 7}, (7, 0)),  # OpenAI-compatible
        ({"cache_creation": 40}, (0, 40)),
        ({"cache_creation": 0, "ephemeral_5m_input_tokens": 40}, (0, 40)),
        ({"cache_creation": 40, "ephemeral_5m_input_tokens": 40}, (0, 40)),  # counted once
    ],
)
def test_cache_tokens_reads_both_ways_of_reporting_writes(
    details: dict[str, int] | None, expected: tuple[int, int]
) -> None:
    assert cache_tokens({"input_token_details": details}) == expected


def test_cost_prices_cache_reads_and_writes_separately() -> None:
    usage = {
        "claude-x": {
            "input_tokens": 10_000,
            "output_tokens": 1_000,
            "input_token_details": {"cache_read": 6_000, "ephemeral_5m_input_tokens": 3_000},
        }
    }
    price = {"input_per_mtok": 2.0, "output_per_mtok": 10.0}
    cached = price | {"cache_read_per_mtok": 0.1, "cache_write_per_mtok": 2.5}

    # 1000 x 2 + 6000 x 0.1 + 3000 x 2.5 + 1000 x 10, per million
    assert run_eval._cost(usage, {"claude-x": cached}) == 0.0201
    # no cache prices listed: all 10000 input tokens at the input price
    assert run_eval._cost(usage, {"claude-x": price}) == 0.03


def test_price_list_has_a_cache_read_price_for_every_model() -> None:
    prices = yaml.safe_load((ROOT / "eval" / "prices.yaml").read_text())

    for name, price in prices.items():
        assert 0 < price["cache_read_per_mtok"] < price["input_per_mtok"], name
        if name.startswith("claude"):
            assert price["cache_write_per_mtok"] == pytest.approx(1.25 * price["input_per_mtok"])
