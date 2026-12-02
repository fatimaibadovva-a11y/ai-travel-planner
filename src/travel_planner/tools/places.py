"""search_places: places from our SQLite database. The plan may only use place_ids returned here."""

from decimal import Decimal
from typing import Any, Literal

from langchain_core.tools import tool
from pydantic import BaseModel, Field

from travel_planner.db.repositories import CountryRepository, PlaceRepository
from travel_planner.domain import IndoorOutdoor
from travel_planner.tools._base import current_language, open_db, resolve_city, run_tool

Category = Literal["hotel", "restaurant", "attraction"]
IndoorFilter = Literal["indoor", "outdoor", "any"]


class SearchPlacesInput(BaseModel):
    city: str = Field(description="City name in English or Azerbaijani, e.g. 'Baku' or 'Bakı'.")
    category: Category = Field(description="hotel, restaurant or attraction.")
    indoor_outdoor: IndoorFilter = Field(
        default="any",
        description="'indoor' on bad-weather days (also returns 'mixed'), 'outdoor' or 'any'.",
    )
    max_price: float | None = Field(
        default=None, ge=0, description="Highest acceptable price_max in the local currency."
    )
    limit: int = Field(default=10, ge=1, le=50)


class PlaceSummary(BaseModel):
    place_id: int
    name: str
    category: str
    indoor_outdoor: str
    price_min: Decimal
    price_max: Decimal
    currency: str
    visit_duration_min: int


class SearchPlacesResult(BaseModel):
    places: list[PlaceSummary]
    message: str | None = None
    filters: dict[str, Any] | None = None
    note: str = "Prices are sample estimates."


def find_places(args: SearchPlacesInput) -> SearchPlacesResult:
    with open_db() as conn:
        city = resolve_city(conn, args.city)
        currency = None
        if args.max_price is not None:
            country = CountryRepository(conn).get(city.country_code)
            currency = country.default_currency if country else None
        places = PlaceRepository(conn).search(
            city.city_id,
            limit=args.limit,
            categories=[args.category],
            max_price=None if args.max_price is None else Decimal(str(args.max_price)),
            currency=currency,
            indoor_outdoor=_indoor_filter(args.indoor_outdoor),
        )
    if not places:
        return SearchPlacesResult(
            places=[],
            message="no places matched",
            filters={**args.model_dump(), "city": city.name},
        )
    return SearchPlacesResult(
        places=[
            PlaceSummary(
                place_id=p.place_id,
                name=p.display_name(current_language.get()),
                category=p.category,
                indoor_outdoor=p.indoor_outdoor.value,
                price_min=p.estimated_price_min,
                price_max=p.estimated_price_max,
                currency=p.currency,
                visit_duration_min=p.estimated_visit_duration_min,
            )
            for p in places
        ]
    )


def _indoor_filter(value: str) -> list[IndoorOutdoor]:
    if value == "indoor":
        return [IndoorOutdoor.INDOOR, IndoorOutdoor.MIXED]
    if value == "outdoor":
        return [IndoorOutdoor.OUTDOOR, IndoorOutdoor.MIXED]
    return []


@tool("search_places", args_schema=SearchPlacesInput)
def search_places(
    city: str,
    category: Category,
    indoor_outdoor: IndoorFilter = "any",
    max_price: float | None = None,
    limit: int = 10,
) -> dict[str, Any]:
    """Find hotels, restaurants or attractions in a city from our database, cheapest first.

    Use this to choose every place in the plan; only place_ids returned here may be used.
    On bad-weather days use indoor_outdoor='indoor'. An empty result says which filters matched
    nothing, so you can relax them; never invent a place.
    """
    args = SearchPlacesInput(
        city=city,
        category=category,
        indoor_outdoor=indoor_outdoor,
        max_price=max_price,
        limit=limit,
    )
    return run_tool("search_places", args, lambda: find_places(args))
