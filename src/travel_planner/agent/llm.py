"""Chat models built from `.env`. Model names live only in `.env`, never in code.

Each model key holds ``<provider>:<model name>``, for example ``MODEL_OPEN=groq:<model name>``.
Providers: ``anthropic`` (ChatAnthropic) and the OpenAI-compatible ``openai``, ``groq``,
``openrouter`` (ChatOpenAI with that provider's base URL).

Prompt caching: Claude requests carry cache breakpoints, added here only when a request is built
(the stored messages stay plain). OpenAI-compatible providers cache long prompts on their own and
get no ``cache_control``.
"""

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import BaseMessage, SystemMessage
from langchain_core.runnables import Runnable
from langchain_core.tools import BaseTool

from travel_planner.config import load_settings

MODEL_KEYS = ("MODEL_CLAUDE", "MODEL_SECOND", "MODEL_OPEN")
DEFAULT_MAX_TOKENS = 4096
CACHE_CONTROL = {"type": "ephemeral"}
"""A Claude prompt-cache breakpoint (5-minute TTL). A request may carry at most 4; ours carry at
most 3: the last tool, the system block and, in a tool loop, the last block of the request."""


@dataclass(frozen=True)
class _Provider:
    api_key_env: str
    base_url: str | None  # None = the client's default endpoint


OPENAI_COMPATIBLE = {
    "openai": _Provider("OPENAI_API_KEY", None),
    "groq": _Provider("GROQ_API_KEY", "https://api.groq.com/openai/v1"),
    "openrouter": _Provider("OPENROUTER_API_KEY", "https://openrouter.ai/api/v1"),
}


class LLMConfigError(ValueError):
    """A model key is missing, malformed, or its provider's API key is not set."""


def model_spec(model_key: str) -> tuple[str, str]:
    """Return ``(provider, model name)`` for a key like ``MODEL_OPEN`` or ``open``."""
    load_settings()  # loads .env
    key = model_key.upper()
    if not key.startswith("MODEL_"):
        key = f"MODEL_{key}"
    value = os.environ.get(key, "").strip()
    if not value:
        raise LLMConfigError(f"{key} is empty; set it in .env as <provider>:<model name>.")
    provider, sep, name = value.partition(":")
    provider = provider.strip().lower()
    if not sep or not name.strip():
        raise LLMConfigError(f"{key} must look like <provider>:<model name>, got '{value}'.")
    if provider != "anthropic" and provider not in OPENAI_COMPATIBLE:
        known = ", ".join(["anthropic", *OPENAI_COMPATIBLE])
        raise LLMConfigError(f"{key}: unknown provider '{provider}'; use one of: {known}.")
    return provider, name.strip()


def get_llm(model_key: str = "MODEL_CLAUDE") -> BaseChatModel:
    """Build the chat model for ``model_key`` with temperature 0."""
    provider, name = model_spec(model_key)
    max_tokens = int(os.environ.get("LLM_MAX_TOKENS") or DEFAULT_MAX_TOKENS)

    if provider == "anthropic":
        from langchain_anthropic import ChatAnthropic

        # No temperature: current Claude models reject non-default sampling values, and the
        # 2026-10-21 API version rejects temperature/top_p/top_k on every model.
        api_key = _require_key("ANTHROPIC_API_KEY")
        return ChatAnthropic(model=name, max_tokens=max_tokens, api_key=api_key)

    from langchain_openai import ChatOpenAI

    spec = OPENAI_COMPATIBLE[provider]
    return ChatOpenAI(
        model=name,
        temperature=0,
        max_tokens=max_tokens,
        api_key=_require_key(spec.api_key_env),
        base_url=spec.base_url,
    )


def structured_output_kwargs(llm: BaseChatModel) -> dict[str, str]:
    """Options for ``with_structured_output``.

    Claude: use structured outputs (``json_schema``); current models reject the forced tool
    choice that the default ``function_calling`` method sends. Others: library default.
    """
    if uses_cache_breakpoints(llm):
        return {"method": "json_schema"}
    return {}


def uses_cache_breakpoints(llm: BaseChatModel) -> bool:
    """True for Claude, the only provider here that takes ``cache_control``."""
    return type(llm).__name__ == "ChatAnthropic"


def bind_loop_tools(llm: BaseChatModel, tools: Sequence[BaseTool]) -> Runnable:
    """``llm.bind_tools`` for a tool loop.

    Claude: the last tool definition gets a breakpoint, and the top-level ``cache_control`` puts one
    on the last block of every request, so each call of the loop reads what the call before sent.
    """
    if not uses_cache_breakpoints(llm):
        return llm.bind_tools(tools)
    from langchain_anthropic import convert_to_anthropic_tool

    marked: list[dict[str, Any]] = [dict(convert_to_anthropic_tool(tool)) for tool in tools]
    marked[-1]["cache_control"] = CACHE_CONTROL
    return llm.bind_tools(marked).bind(cache_control=CACHE_CONTROL)


def with_cached_system(llm: BaseChatModel, messages: Sequence[BaseMessage]) -> list[BaseMessage]:
    """The messages to send: for Claude the leading system prompt carries a breakpoint.

    The text is unchanged and the given messages are not modified.
    """
    result = list(messages)
    if (
        uses_cache_breakpoints(llm)
        and result
        and isinstance(result[0], SystemMessage)
        and isinstance(result[0].content, str)
    ):
        block = {"type": "text", "text": result[0].content, "cache_control": CACHE_CONTROL}
        result[0] = result[0].model_copy(update={"content": [block]})
    return result


def cache_tokens(usage: Mapping[str, Any]) -> tuple[int, int]:
    """``(read from cache, written to cache)`` from LangChain ``usage_metadata``.

    Both are already part of ``input_tokens``. For Claude, LangChain reports writes under the TTL
    keys and sets ``cache_creation`` to 0.
    """
    details = usage.get("input_token_details") or {}
    by_ttl = sum(
        int(details.get(key) or 0)
        for key in ("ephemeral_5m_input_tokens", "ephemeral_1h_input_tokens")
    )
    written = by_ttl or int(details.get("cache_creation") or 0)
    return int(details.get("cache_read") or 0), written


def _require_key(env_name: str) -> str:
    value = os.environ.get(env_name, "").strip()
    if not value:
        raise LLMConfigError(f"{env_name} is not set in .env.")
    return value
