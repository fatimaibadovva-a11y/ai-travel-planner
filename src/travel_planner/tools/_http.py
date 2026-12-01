"""JSON-over-HTTP helper for tools: timeout, retries with exponential backoff, typed errors."""

import time
from collections.abc import Callable
from typing import Any

import httpx

from travel_planner.config import load_settings
from travel_planner.domain import ErrorCode, ToolError

USER_AGENT = "travel-planner/0.1 (course project)"
BACKOFF_BASE_S = 0.5
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})


class HttpError(Exception):
    """An external call failed. ``to_tool_error()`` turns it into the agent-facing ``ToolError``."""

    def __init__(self, code: ErrorCode, message: str, retryable: bool) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable

    def to_tool_error(self) -> ToolError:
        return ToolError(code=self.code, message=self.message, retryable=self.retryable)


def get_json(
    url: str,
    params: dict[str, Any] | None = None,
    *,
    timeout_s: float | None = None,
    max_retries: int | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> Any:
    """GET ``url`` and return the parsed JSON body.

    Timeout and retry count come from ``.env`` (``HTTP_TIMEOUT_SECONDS``, ``HTTP_MAX_RETRIES``).
    Timeouts, network errors, HTTP 429 and 5xx are retried up to ``max_retries`` times with
    exponential backoff (0.5 s, 1 s, 2 s, ...). Other HTTP errors are not retried.
    Raises ``HttpError`` when the call finally fails; never returns an empty value for a failure.
    """
    settings = load_settings()
    timeout = settings.http_timeout_seconds if timeout_s is None else timeout_s
    retries = settings.http_max_retries if max_retries is None else max_retries
    host = httpx.URL(url).host

    last_error: HttpError | None = None
    for attempt in range(retries + 1):
        try:
            response = httpx.get(
                url, params=params, timeout=timeout, headers={"User-Agent": USER_AGENT}
            )
        except httpx.TimeoutException:
            last_error = HttpError(
                ErrorCode.TIMEOUT, f"{host} did not answer within {timeout:g} s.", retryable=True
            )
        except httpx.TransportError as exc:
            last_error = HttpError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                f"Could not reach {host} ({exc.__class__.__name__}).",
                retryable=True,
            )
        else:
            if response.status_code == 200:
                try:
                    return response.json()
                except ValueError:
                    last_error = HttpError(
                        ErrorCode.PROVIDER_UNAVAILABLE,
                        f"{host} returned a response that is not JSON.",
                        retryable=True,
                    )
            elif response.status_code in RETRYABLE_STATUS:
                code = (
                    ErrorCode.RATE_LIMITED
                    if response.status_code == 429
                    else ErrorCode.PROVIDER_UNAVAILABLE
                )
                last_error = HttpError(
                    code, f"{host} returned HTTP {response.status_code}.", retryable=True
                )
            else:
                raise HttpError(
                    ErrorCode.INVALID_INPUT,
                    f"{host} rejected the request with HTTP {response.status_code}; "
                    "check the request parameters.",
                    retryable=False,
                )
        if attempt < retries:
            sleep(BACKOFF_BASE_S * 2**attempt)

    assert last_error is not None
    last_error.message = f"{last_error.message} Gave up after {retries + 1} attempts."
    raise last_error
