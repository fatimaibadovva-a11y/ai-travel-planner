"""Per-task agent limits from `.env`. When a limit is hit, the agent stops safely."""

from dataclasses import dataclass

from travel_planner.config import Settings, load_settings


@dataclass(frozen=True)
class Limits:
    recursion_limit: int
    max_tool_calls: int
    max_tokens_per_task: int
    max_optimization_rounds: int


def load_limits(settings: Settings | None = None) -> Limits:
    s = settings or load_settings()
    return Limits(
        recursion_limit=s.agent_recursion_limit,
        max_tool_calls=s.max_tool_calls,
        max_tokens_per_task=s.max_tokens_per_task,
        max_optimization_rounds=s.max_optimization_rounds,
    )
