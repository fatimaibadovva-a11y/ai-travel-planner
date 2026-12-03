"""JSONL event log for tool calls: one JSON object per line in ``<LOG_DIR>/agent.jsonl``.

Secrets are never logged: argument keys that look like credentials are masked.
"""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from travel_planner.config import load_settings

LOG_FILE_NAME = "agent.jsonl"
_SECRET_KEY_PARTS = ("key", "token", "secret", "password", "authorization")


def log_event(
    run_id: str,
    tool: str,
    args: dict[str, Any],
    duration_ms: float,
    status: str,
    error: str | None = None,
    log_dir: Path | None = None,
    fallback_used: bool | None = None,
) -> None:
    """Append one line: ``ts, run_id, tool, args, duration_ms, status, error``."""
    directory = log_dir or load_settings().log_dir
    directory.mkdir(parents=True, exist_ok=True)
    event = {
        "ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
        "run_id": run_id,
        "tool": tool,
        "args": _mask_secrets(args),
        "duration_ms": round(duration_ms, 1),
        "status": status,
        "error": error,
    }
    if fallback_used is not None:  # routing only: a straight-line estimate replaced OSRM
        event["fallback_used"] = fallback_used
    line = json.dumps(event, ensure_ascii=False, default=str)
    with (directory / LOG_FILE_NAME).open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def _mask_secrets(args: dict[str, Any]) -> dict[str, Any]:
    return {
        key: "***" if any(part in key.lower() for part in _SECRET_KEY_PARTS) else value
        for key, value in args.items()
    }
