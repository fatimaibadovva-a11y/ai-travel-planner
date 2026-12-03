"""list_cities: the cities a trip can be planned for, with the number of places per category."""

from typing import Any

from langchain_core.tools import tool
from pydantic import BaseModel

from travel_planner.db.repositories import CityRepository, PlaceRepository
from travel_planner.tools._base import open_db, run_tool


class ListCitiesInput(BaseModel):
    """No arguments."""


class CitySummary(BaseModel):
    name_az: str
    name_en: str
    places: dict[str, int]
    """Number of places per category, e.g. {"attraction": 8, "hotel": 4, "restaurant": 6}."""


class ListCitiesResult(BaseModel):
    cities: list[CitySummary]


def find_cities() -> ListCitiesResult:
    with open_db() as conn:
        counts = PlaceRepository(conn).count_by_city()
        return ListCitiesResult(
            cities=[
                CitySummary(
                    name_az=city.display_name("az"),
                    name_en=city.name,
                    places=counts[city.city_id],
                )
                for city in CityRepository(conn).list_with_places()
            ]
        )


@tool("list_cities", args_schema=ListCitiesInput)
def list_cities() -> dict[str, Any]:
    """List every city we have places for (Azerbaijani and English names, places per category).

    Use this when the user asks which cities are available or compares cities. A city that is not
    in the result cannot be planned; never add cities from memory.
    """
    return run_tool("list_cities", ListCitiesInput(), find_cities)
