"""distance: road distance between two places from OSRM, with a labelled haversine fallback.

Within one agent run every pair is measured once, and after OSRM failed for good (all retries) the
rest of the run uses the fallback without calling it again. Otherwise each leg of a plan would wait
for all retries, in every budget-fix round.
"""

import math
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Literal

from langchain_core.tools import tool
from pydantic import BaseModel, Field

from travel_planner.config import load_settings
from travel_planner.db.repositories import PlaceRepository
from travel_planner.domain import ErrorCode, GeoPoint
from travel_planner.observability.logger import log_event
from travel_planner.tools._base import ToolCallError, current_run_id, open_db, run_tool
from travel_planner.tools._http import HttpError, get_json

EARTH_RADIUS_KM = 6371.0088
FALLBACK_SPEED_KMH = 30.0
"""Assumed average city driving speed, used only to estimate duration when OSRM is unavailable."""


MAX_CACHED_RUNS = 20


@dataclass
class _RunRoutes:
    """What one agent run already knows. The lock makes parallel tool calls share one failure."""

    results: dict[tuple[int, int], "DistanceResult"] = field(default_factory=dict)
    osrm_down: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock)


_runs: OrderedDict[str, _RunRoutes] = OrderedDict()
_runs_lock = threading.Lock()


def _routes_of_this_run() -> _RunRoutes:
    run_id = current_run_id.get()
    if run_id == "no-run":  # called outside the agent (MCP server, scripts): nothing to share
        return _RunRoutes()
    with _runs_lock:
        routes = _runs.setdefault(run_id, _RunRoutes())
        _runs.move_to_end(run_id)
        while len(_runs) > MAX_CACHED_RUNS:
            _runs.popitem(last=False)
        return routes


DETOUR_FACTOR = 1.3
"""Roads are longer than the straight line; used only for the fallback, which stays approximate."""


class DistanceInput(BaseModel):
    from_place_id: int = Field(
        ge=1, description="place_id of the start place (from search_places)."
    )
    to_place_id: int = Field(ge=1, description="place_id of the destination place.")


class DistanceResult(BaseModel):
    from_place_id: int
    to_place_id: int
    distance_km: float
    duration_min: float
    method: Literal["osrm", "haversine"]
    approximate: bool
    source: str


def haversine_km(a: GeoPoint, b: GeoPoint) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a.lat, a.lon, b.lat, b.lon))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(h))


def measure_distance(args: DistanceInput) -> DistanceResult:
    routes = _routes_of_this_run()
    pair = (args.from_place_id, args.to_place_id)
    with routes.lock:
        if pair not in routes.results:
            routes.results[pair] = _measure(args, routes)
        return routes.results[pair]


def _measure(args: DistanceInput, routes: _RunRoutes) -> DistanceResult:
    with open_db() as conn:
        places = PlaceRepository(conn).get_many([args.from_place_id, args.to_place_id])
    missing = [pid for pid in (args.from_place_id, args.to_place_id) if pid not in places]
    if missing:
        raise ToolCallError(
            ErrorCode.NOT_FOUND,
            f"Unknown place_id {missing}. Use place_ids returned by search_places.",
        )
    start = places[args.from_place_id].location
    end = places[args.to_place_id].location
    base = {"from_place_id": args.from_place_id, "to_place_id": args.to_place_id}
    if args.from_place_id == args.to_place_id:
        return DistanceResult(
            **base,
            distance_km=0.0,
            duration_min=0.0,
            method="haversine",
            approximate=False,
            source="same place",
        )
    try:
        if routes.osrm_down:
            raise HttpError(
                ErrorCode.PROVIDER_UNAVAILABLE, "OSRM failed earlier in this run.", True
            )
        payload = get_json(
            f"{load_settings().osrm_base_url}/route/v1/driving/"
            f"{start.lon},{start.lat};{end.lon},{end.lat}",
            {"overview": "false"},
        )
        route = payload["routes"][0] if payload.get("code") == "Ok" else None
        if route is not None:
            return DistanceResult(
                **base,
                distance_km=round(route["distance"] / 1000, 2),
                duration_min=round(route["duration"] / 60, 1),
                method="osrm",
                approximate=False,
                source="OSRM",
            )
    except HttpError as exc:
        # Retryable = the server did not answer. A rejected request concerns only this leg.
        if not routes.osrm_down:  # one line for the failed call, not for the skipped ones
            log_event(
                current_run_id.get(),
                "osrm",
                args.model_dump(),
                0,
                "error",
                exc.message,
                fallback_used=True,
            )
        routes.osrm_down = routes.osrm_down or exc.retryable
    except (KeyError, IndexError, TypeError):
        pass  # unexpected payload for this leg
    # Fallback: the result is labelled approximate.
    km = haversine_km(start, end) * DETOUR_FACTOR
    return DistanceResult(
        **base,
        distance_km=round(km, 2),
        duration_min=round(km / FALLBACK_SPEED_KMH * 60, 1),
        method="haversine",
        approximate=True,
        source=f"straight line × {DETOUR_FACTOR} estimate (OSRM unavailable)",
    )


@tool("distance", args_schema=DistanceInput)
def distance(from_place_id: int, to_place_id: int) -> dict[str, Any]:
    """Get the road distance (km) and driving time (min) between two places by place_id.

    Use this whenever a distance or travel time is needed; never estimate it yourself. If the
    routing service is down, the result is a straight-line estimate with approximate=true; say so.
    """
    args = DistanceInput(from_place_id=from_place_id, to_place_id=to_place_id)
    return run_tool("distance", args, lambda: measure_distance(args))
