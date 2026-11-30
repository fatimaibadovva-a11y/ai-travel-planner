"""A road route between two points, as calculated by a routing provider."""

from pydantic import Field

from travel_planner.domain.common import DomainModel, GeoPoint, NonEmptyStr, RouteProfile


class RouteLeg(DomainModel):
    """Road distance and travel time from a routing provider. Never a straight-line estimate."""

    origin: GeoPoint
    destination: GeoPoint
    distance_m: float = Field(ge=0)
    duration_s: float = Field(ge=0)
    profile: RouteProfile
    source: NonEmptyStr
