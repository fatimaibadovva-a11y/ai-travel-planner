"""Domain models: validated, immutable data shared by every layer."""

from travel_planner.domain.common import (
    AccommodationTier,
    CostCategory,
    CountryCode,
    CurrencyCode,
    DomainModel,
    GeoPoint,
    IndoorOutdoor,
    ItemKind,
    LanguageCode,
    Mobility,
    Money,
    Pace,
    PriceStatus,
    RouteProfile,
    Severity,
    Timezone,
)
from travel_planner.domain.cost import CostBreakdown, CostLineItem
from travel_planner.domain.errors import ErrorCode, ToolError
from travel_planner.domain.itinerary import Itinerary, ItineraryDay, ItineraryItem
from travel_planner.domain.place import Place
from travel_planner.domain.plan import DayPlan, PlanItem, TimeSlot, TripPlan
from travel_planner.domain.pricing import PriceEstimate, PriceKind, PriceTier, PriceUnit
from travel_planner.domain.reference import BoundingBox, City, Country, Currency
from travel_planner.domain.route import RouteLeg
from travel_planner.domain.text import normalize_name
from travel_planner.domain.trip import DestinationRequest, TripRequest
from travel_planner.domain.validation import ValidationIssue, ValidationResult
from travel_planner.domain.weather import WeatherDay

__all__ = [
    "AccommodationTier",
    "BoundingBox",
    "City",
    "CostBreakdown",
    "CostCategory",
    "CostLineItem",
    "Country",
    "CountryCode",
    "Currency",
    "CurrencyCode",
    "DayPlan",
    "DestinationRequest",
    "DomainModel",
    "ErrorCode",
    "GeoPoint",
    "IndoorOutdoor",
    "ItemKind",
    "Itinerary",
    "ItineraryDay",
    "ItineraryItem",
    "LanguageCode",
    "Mobility",
    "Money",
    "Pace",
    "Place",
    "PlanItem",
    "PriceEstimate",
    "PriceKind",
    "PriceStatus",
    "PriceTier",
    "PriceUnit",
    "RouteLeg",
    "RouteProfile",
    "Severity",
    "TimeSlot",
    "Timezone",
    "ToolError",
    "TripPlan",
    "TripRequest",
    "ValidationIssue",
    "ValidationResult",
    "WeatherDay",
    "normalize_name",
]
