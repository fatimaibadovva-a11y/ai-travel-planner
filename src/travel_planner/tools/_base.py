"""Shared tool plumbing: one JSONL log line per call, ToolError results, DB access, city lookup."""

import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from pydantic import BaseModel

from travel_planner.config import load_settings
from travel_planner.db.connection import connect
from travel_planner.db.repositories import CityRepository
from travel_planner.domain import City, ErrorCode, ToolError
from travel_planner.observability.logger import log_event
from travel_planner.tools._http import HttpError

current_run_id: ContextVar[str] = ContextVar("current_run_id", default="no-run")
"""Set by the agent for each task, so every log line can be traced to one run."""

current_language: ContextVar[str] = ContextVar("current_language", default="en")
"""Language of the user's request ("az" or "en"). Tools use it to pick place display names."""


class ToolCallError(Exception):
    """Raised inside a tool to return an actionable ToolError instead of a result."""

    def __init__(self, code: ErrorCode, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.error = ToolError(code=code, message=message, retryable=retryable)


def run_tool(name: str, args: BaseModel, body: Callable[[], BaseModel]) -> dict[str, Any]:
    """Run a tool body, log one JSONL line, and return a JSON-ready dict (result or ToolError)."""
    started = time.perf_counter()
    try:
        result: BaseModel = body()
    except ToolCallError as exc:
        result = exc.error
    except HttpError as exc:
        result = exc.to_tool_error()
    duration_ms = (time.perf_counter() - started) * 1000
    is_error = isinstance(result, ToolError)
    log_event(
        current_run_id.get(),
        name,
        args.model_dump(mode="json"),
        duration_ms,
        "error" if is_error else "ok",
        result.message if is_error else None,  # type: ignore[attr-defined]
        fallback_used=getattr(result, "approximate", None),  # only distance results have it
    )
    return result.model_dump(mode="json")


@contextmanager
def open_db() -> Iterator[sqlite3.Connection]:
    conn = connect(load_settings().database_path)
    try:
        yield conn
    finally:
        conn.close()


def known_cities(conn: sqlite3.Connection, language: str) -> str:
    """The cities we can plan a trip for, e.g. "Bakı, Gəncə, Şəki"."""
    names = [city.display_name(language) for city in CityRepository(conn).list_with_places()]
    return ", ".join(names) or "none"


def resolve_city(conn: sqlite3.Connection, name: str) -> City:
    """Find a city by any known spelling, or fail with a message listing the known cities."""
    matches = CityRepository(conn).find_by_name(name)
    if not matches:
        known = known_cities(conn, current_language.get())
        raise ToolCallError(ErrorCode.NOT_FOUND, f"City '{name}' not found. Known cities: {known}.")
    return matches[0]
