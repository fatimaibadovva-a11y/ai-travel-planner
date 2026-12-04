"""The only entry point for the UI and the eval runner.

Each function returns an iterator of events:
- ``{"type": "progress", "node": ..., "tools": [...]}`` while the graph runs (node and tool names
  only: no prompts, no chain-of-thought, no secrets), then
- one final ``{"type": "result", "result": {...}}``.
Use ``final_result(events)`` when only the result is needed.
"""

import hmac
import logging
import os
import re
import sqlite3
import traceback
import uuid
from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from langchain_core.messages import AIMessage, ToolMessage
from langgraph.errors import GraphRecursionError
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command

from travel_planner.agent.graph import (
    LIMIT_TEXT,
    build_graph,
    describe_state,
    graph_config,
    sqlite_checkpointer,
)
from travel_planner.agent.llm import MODEL_KEYS, LLMConfigError, get_llm, model_spec
from travel_planner.agent.prompts import PROMPT_VERSION
from travel_planner.agent.verdict import budget_sentence
from travel_planner.config import load_settings
from travel_planner.db.bootstrap import ensure_database
from travel_planner.observability.logger import log_event
from travel_planner.tools._base import current_run_id

Status = Literal[
    "done",
    "over_budget",  # a plan is shown, but it does not fit the budget
    "budget_unchecked",  # a plan is shown, but its budget could not be checked
    "needs_input",
    "needs_approval",
    "limit",
    "error",
]
VERDICT_STATUS: dict[str, Status] = {"over": "over_budget", "unchecked": "budget_unchecked"}
DEFAULT_MODEL_KEY = "MODEL_CLAUDE"
UI_DEFAULT_MODEL = "MODEL_SECOND"  # the cheapest model, because the online demo link is public

# Tools that nodes call from code (the planner's own tool calls are read from its messages).
NODE_TOOLS = {
    "compute": ["estimate_cost", "validate_budget"],
    "fixer": ["search_places"],
    "update_day": ["search_places", "estimate_cost", "validate_budget"],
    "approve": ["update_trip_day"],
}
ERROR_TEXT = {
    "az": "Xəta baş verdi, plan hazırlana bilmədi. Bir az sonra yenidən cəhd edin.",
    "en": "Something went wrong and the plan could not be made. Please try again later.",
}


logger = logging.getLogger(__name__)
_KEY_PATTERN = re.compile(r"\b(sk|gsk)[-_][\w-]{6,}")
_LLM_MODULES = ("openai", "anthropic", "langchain", "httpx")


def get_graph(
    model_key: str = DEFAULT_MODEL_KEY, prompt_version: str = PROMPT_VERSION
) -> CompiledStateGraph:
    """The graph for a model, rebuilt when its settings change.

    Streamlit applies edited secrets without a restart. A graph cached only by model key would keep
    the old API key until the next reboot (401 for that model, while other models work).
    """
    model_spec(model_key)  # loads .env and fails early with a clear message
    config = tuple(
        sorted((k, v) for k, v in os.environ.items() if k.endswith("_API_KEY") or k in MODEL_KEYS)
    )
    return _build_graph(model_key, prompt_version, hash(config))


@lru_cache(maxsize=8)
def _build_graph(model_key: str, prompt_version: str, config_hash: int) -> CompiledStateGraph:
    settings = load_settings()
    return build_graph(
        get_llm(model_key),
        sqlite_checkpointer(settings.checkpoint_db_path),
        prompt_version=prompt_version,
    )


def mask_secrets(text: str) -> str:
    """Remove API keys (and the demo password) from text that goes to a log."""
    for name, value in os.environ.items():
        if (name.endswith("_API_KEY") or name == "DEMO_PASSWORD") and len(value) >= 4:
            text = text.replace(value, "***")
    return _KEY_PATTERN.sub("***", text)


def error_code(exc: BaseException) -> str:
    """Short code for the UI, without details: "DB", "LLM", "LLM 401" (HTTP status) or "APP"."""
    if isinstance(exc, sqlite3.Error):
        return "DB"
    if isinstance(exc, LLMConfigError) or type(exc).__module__.startswith(_LLM_MODULES):
        status = getattr(exc, "status_code", None)
        return f"LLM {status}" if isinstance(status, int) else "LLM"
    return "APP"


def _report(run_id: str, thread_id: str, exc: Exception) -> str:
    """Log the masked traceback to stderr (Streamlit Cloud logs) and JSONL; return the UI code."""
    code = error_code(exc)
    trace = mask_secrets("".join(traceback.format_exception(exc)))
    logger.error("run %s failed (%s)\n%s", run_id, code, trace)
    log_event(run_id, "graph", {"thread_id": thread_id}, 0, "error", mask_secrets(repr(exc))[:500])
    return code


def plan_trip(
    text: str, thread_id: str, model_key: str = DEFAULT_MODEL_KEY
) -> Iterator[dict[str, Any]]:
    """Plan a trip from free text (or continue one after the agent asked a question)."""
    yield from _run({"request_text": text}, thread_id, model_key)


def update_day(
    text: str, thread_id: str, model_key: str = DEFAULT_MODEL_KEY
) -> Iterator[dict[str, Any]]:
    """Ask to change one day of the current plan; ends with status ``needs_approval``."""
    yield from _run({"request_text": text}, thread_id, model_key)


def approve_update(
    thread_id: str, approved: bool, model_key: str = DEFAULT_MODEL_KEY
) -> Iterator[dict[str, Any]]:
    """Approve or reject the pending day change; on approval the full cost is recalculated."""
    yield from _run(Command(resume=approved), thread_id, model_key)


def model_options() -> dict[str, tuple[str, str] | None]:
    """``{model key: (provider, model name)}`` from `.env` for the UI; ``None`` = key not set."""
    options: dict[str, tuple[str, str] | None] = {}
    for key in MODEL_KEYS:
        try:
            options[key] = model_spec(key)
        except LLMConfigError:
            options[key] = None
    return options


def demo_models() -> dict[str, tuple[str, str] | None]:
    """Models the UI may offer: the cheapest one first, others only if ALLOWED_MODELS names them."""
    options = model_options()
    extra = [k for k in load_settings().allowed_models if k in options and k != UI_DEFAULT_MODEL]
    return {key: options[key] for key in (UI_DEFAULT_MODEL, *dict.fromkeys(extra))}


def max_requests_per_session() -> int:
    return load_settings().max_requests_per_session


def password_required() -> bool:
    """A demo gate for a public link, not user authentication. Off when DEMO_PASSWORD is empty."""
    return bool(load_settings().demo_password)


def password_ok(typed: str) -> bool:
    return hmac.compare_digest(typed.encode(), load_settings().demo_password.encode())


def prepare_database(seed_dir: Path) -> bool:
    """Create and seed the database if it does not exist yet (fresh container)."""
    return ensure_database(load_settings().database_path, seed_dir)


def final_result(events: Iterator[dict[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for event in events:
        if event["type"] == "result":
            result = event["result"]
    return result


def _run(graph_input: Any, thread_id: str, model_key: str) -> Iterator[dict[str, Any]]:
    run_id = uuid.uuid4().hex[:12]
    try:
        graph = get_graph(model_key)
    except Exception as exc:  # e.g. a missing API key: there is no graph and no state to read
        yield {"type": "result", "result": _no_graph(thread_id, run_id, exc)}
        return
    token = current_run_id.set(run_id)
    config = graph_config(thread_id)
    failure: Status | None = None
    code = ""
    try:
        for chunk in graph.stream(graph_input, config, stream_mode="updates"):
            for node, update in chunk.items():
                if node == "__interrupt__":
                    yield {"type": "progress", "node": "approve", "tools": ["waiting for approval"]}
                else:
                    yield {"type": "progress", "node": node, "tools": _tool_names(node, update)}
    except GraphRecursionError:
        failure = "limit"
        log_event(run_id, "graph", {"thread_id": thread_id}, 0, "error", "recursion limit reached")
    except Exception as exc:  # the UI must always get a result; details go to the logs
        failure = "error"
        code = _report(run_id, thread_id, exc)
    finally:
        current_run_id.reset(token)
    yield {"type": "result", "result": _result(graph, config, thread_id, run_id, failure, code)}


def _no_graph(thread_id: str, run_id: str, exc: Exception) -> dict[str, Any]:
    code = _report(run_id, thread_id, exc)
    return {
        "status": "error",
        "intent": None,
        "budget_verdict": None,
        "service_notes": [],
        "day_change_error": None,
        "result_kind": "text",
        "changed_day": None,
        "answer": f"{ERROR_TEXT['az']} · {ERROR_TEXT['en']} ({code})",  # language not known yet
        "language": "az",
        "thread_id": thread_id,
        "run_id": run_id,
        "pending_approval": None,
        "data": {},
    }


ResultKind = Literal["plan", "approval", "day_updated", "day_rejected", "text"]


def result_kind(values: dict[str, Any], status: str) -> ResultKind:
    """What the UI shows under the answer.

    plan: the full plan · approval: the old and the new day with the cost impact · day_updated:
    the changed day (the full plan only on request) · day_rejected and text: the answer only.
    """
    intent = values.get("intent")
    if status == "needs_approval":
        return "approval"
    if status in ("limit", "error", "needs_input") or values.get("day_change_error"):
        return "text"
    if intent == "update_day" and values.get("update_approved") is True:
        return "day_updated"
    if intent == "update_day" and values.get("update_approved") is False:
        return "day_rejected"
    if intent == "plan" and values.get("plan"):
        return "plan"
    return "text"


def _tool_names(node: str, update: dict[str, Any] | None) -> list[str]:
    names: list[str] = list(NODE_TOOLS.get(node, []))
    if node == "improve_plan" and (update or {}).get("tool_calls"):  # only if it had to search
        names.append("search_places")
    for message in (update or {}).get("messages", []):
        if isinstance(message, AIMessage):
            names += [call["name"] for call in message.tool_calls]
        elif isinstance(message, ToolMessage) and message.name:
            names.append(message.name)
    return list(dict.fromkeys(names))  # requested order, without duplicates


def _result(
    graph: CompiledStateGraph,
    config: dict[str, Any],
    thread_id: str,
    run_id: str,
    failure: Status | None,
    code: str = "",
) -> dict[str, Any]:
    snapshot = graph.get_state(config)  # type: ignore[arg-type]
    values: dict[str, Any] = dict(snapshot.values or {})
    language = values.get("language", "en")
    verdict = values.get("budget_verdict")
    if verdict:
        verdict = {**verdict, "message": budget_sentence(verdict, language)}
    interrupts = list(getattr(snapshot, "interrupts", ()) or ())

    status: Status
    answer = values.get("final_answer") or ""
    if failure == "limit" or (failure is None and values.get("limit_reached")):
        status, answer = "limit", answer or LIMIT_TEXT[language]
    elif failure == "error":
        status, answer = "error", f"{ERROR_TEXT[language]} ({code})"
    elif interrupts:
        status = "needs_approval"
    elif values.get("intent") == "plan" and values.get("missing_fields"):
        status = "needs_input"
    elif values.get("intent") == "update_day" and values.get("update_question"):
        status = "needs_input"  # a clarifying question about the day change
    else:
        status = VERDICT_STATUS.get((verdict or {}).get("status", ""), "done")

    return {
        "status": status,
        "intent": values.get("intent"),
        "budget_verdict": verdict,
        "service_notes": values.get("service_notes") or [],
        "day_change_error": values.get("day_change_error"),
        "result_kind": result_kind(values, status),
        "changed_day": values.get("update_day_number"),
        "answer": answer,
        "language": language,
        "thread_id": thread_id,
        "run_id": run_id,
        "pending_approval": interrupts[0].value if interrupts else None,
        "data": describe_state(values) if values else {},  # type: ignore[arg-type]
    }
