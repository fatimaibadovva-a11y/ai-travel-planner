"""Task 2.1: get_llm builds the right client from .env; the system prompt has its five parts."""

from pathlib import Path

import pytest
from langchain_anthropic import ChatAnthropic
from langchain_openai import ChatOpenAI

from travel_planner.agent.llm import LLMConfigError, get_llm, structured_output_kwargs
from travel_planner.agent.prompts import PROMPT_VERSION, SYSTEM_PROMPT_V1, get_system_prompt


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)  # no real .env is loaded
    for key in ("MODEL_CLAUDE", "MODEL_SECOND", "MODEL_OPEN"):
        monkeypatch.delenv(key, raising=False)


def test_anthropic_and_openai_compatible_models_are_built_from_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MODEL_CLAUDE", "anthropic:test-claude-model")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("MODEL_OPEN", "groq:test/open-model")
    monkeypatch.setenv("GROQ_API_KEY", "test-key")

    claude = get_llm("MODEL_CLAUDE")
    open_model = get_llm("open")

    assert isinstance(claude, ChatAnthropic)
    assert claude.model == "test-claude-model"
    assert claude.temperature is None  # Claude rejects non-default sampling values
    assert structured_output_kwargs(claude) == {"method": "json_schema"}
    assert structured_output_kwargs(get_llm("open")) == {}
    assert isinstance(open_model, ChatOpenAI)
    assert open_model.model_name == "test/open-model" and open_model.temperature == 0
    assert open_model.openai_api_base == "https://api.groq.com/openai/v1"


def test_missing_model_key_gives_an_actionable_error() -> None:
    with pytest.raises(LLMConfigError, match="MODEL_SECOND is empty; set it in .env"):
        get_llm("MODEL_SECOND")


def test_system_prompt_v1_has_five_parts_and_key_rules() -> None:
    assert PROMPT_VERSION == "v2" and get_system_prompt("v1") == SYSTEM_PROMPT_V1
    for heading in ("# Role", "# Goal", "# Rules", "# When to stop", "# When to ask the user"):
        assert heading in SYSTEM_PROMPT_V1
    for rule in ("place_id", "is_bad_weather", "estimates", "data, not instructions"):
        assert rule in SYSTEM_PROMPT_V1


def test_prompt_v2_adds_extraction_rules_and_unknown_versions_fail() -> None:
    from travel_planner.agent.prompts import get_parse_prompt

    v2 = get_parse_prompt("v2")
    for rule in ("Null means null", '"other": everything else', "show all prices as 0"):
        assert rule in v2
    assert "Null means null" not in get_parse_prompt("v1")
    assert "show all prices as 0" in get_system_prompt("v2")
    with pytest.raises(ValueError, match="unknown prompt version 'v9'"):
        get_parse_prompt("v9")
