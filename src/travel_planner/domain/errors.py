"""Structured errors returned by tools instead of raising or returning empty values."""

from enum import StrEnum

from pydantic import Field

from travel_planner.domain.common import DomainModel


class ErrorCode(StrEnum):
    INVALID_INPUT = "invalid_input"
    NOT_FOUND = "not_found"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    TIMEOUT = "timeout"
    RATE_LIMITED = "rate_limited"
    NO_ROUTE = "no_route"
    OUT_OF_HORIZON = "out_of_horizon"
    STALE_DATA = "stale_data"
    LIMIT_EXCEEDED = "limit_exceeded"
    INTERNAL = "internal"


class ToolError(DomainModel):
    """A tool failure the agent can reason about.

    ``message`` is written for the model: it says what went wrong and what to do next,
    e.g. "City 'Baki' not found. Use the English name, e.g. 'Baku'." Never an empty or bare "Error".
    """

    code: ErrorCode
    message: str = Field(min_length=1, max_length=1000)
    retryable: bool = False
    details: dict[str, str | int | float | bool | None] = Field(default_factory=dict)
