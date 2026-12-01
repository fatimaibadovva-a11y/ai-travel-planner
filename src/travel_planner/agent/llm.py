"""Chat models built from `.env`. Model names live only in `.env`, never in code.

Each model key holds ``<provider>:<model name>``, for example ``MODEL_OPEN=groq:<model name>``.
Providers: ``anthropic`` (ChatAnthropic) and the OpenAI-compatible ``openai``, ``groq``,
``openrouter`` (ChatOpenAI with that provider's base URL).
"""

import os
from dataclasses import dataclass

from langchain_core.language_models.chat_models import BaseChatModel

from travel_planner.config import load_settings

MODEL_KEYS = ("MODEL_CLAUDE", "MODEL_SECOND", "MODEL_OPEN")
DEFAULT_MAX_TOKENS = 4096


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
    if type(llm).__name__ == "ChatAnthropic":
        return {"method": "json_schema"}
    return {}


def _require_key(env_name: str) -> str:
    value = os.environ.get(env_name, "").strip()
    if not value:
        raise LLMConfigError(f"{env_name} is not set in .env.")
    return value
