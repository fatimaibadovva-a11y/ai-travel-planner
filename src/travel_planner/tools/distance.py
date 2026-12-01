"""distance: road distance between two places from OSRM, with a labelled haversine fallback."""

import math
from typing import Any, Literal

from langchain_core.tools import tool
from pydantic import BaseModel, Field

from travel_planner.config import load_settings
from travel_planner.db.repositories import PlaceRepository
from travel_planner.domain import ErrorCode, GeoPoint
from travel_planner.tools._base import ToolCallError, open_db, run_tool
from travel_planner.tools._http import HttpError, get_json

EARTH_RADIUS_KM = 6371.0088
FALLBACK_SPEED_KMH = 30.0
"""Assumed average city driving speed, used only to estimate duration when OSRM is unavailable."""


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
            method="osrm",
            approximate=False,
            source="same place",
        )
    try:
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
    except (HttpError, KeyError, IndexError, TypeError):
        pass  # fall back below; the result is labelled approximate
    km = haversine_km(start, end)
    return DistanceResult(
        **base,
        distance_km=round(km, 2),
        duration_min=round(km / FALLBACK_SPEED_KMH * 60, 1),
        method="haversine",
        approximate=True,
        source="straight-line estimate (OSRM unavailable)",
    )


@tool("distance", args_schema=DistanceInput)
def distance(from_place_id: int, to_place_id: int) -> dict[str, Any]:
    """Get the road distance (km) and driving time (min) between two places by place_id.

    Use this whenever a distance or travel time is needed; never estimate it yourself. If the
    routing service is down, the result is a straight-line estimate with approximate=true; say so.
    """
    args = DistanceInput(from_place_id=from_place_id, to_place_id=to_place_id)
    return run_tool("distance", args, lambda: measure_distance(args))
