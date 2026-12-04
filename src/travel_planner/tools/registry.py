"""All agent tools in one list, plus their schemas in an MCP-compatible shape."""

from typing import Any

from langchain_core.tools import BaseTool

from travel_planner.tools.cities import list_cities
from travel_planner.tools.cost import estimate_cost, validate_budget
from travel_planner.tools.distance import distance
from travel_planner.tools.places import search_places
from travel_planner.tools.plan_update import update_trip_day
from travel_planner.tools.weather import get_weather

ALL_TOOLS: list[BaseTool] = [
    get_weather,
    search_places,
    distance,
    estimate_cost,
    validate_budget,
    update_trip_day,
    list_cities,
]

LLM_TOOLS: list[BaseTool] = [get_weather, search_places]
"""Tools the planner LLM may call; the others are called by graph code. Distances are measured
by code (estimate_cost, build_schedule): with `distance` the planner made many extra calls and ran
out of tokens. `distance` stays in ALL_TOOLS, export_schemas() and the MCP server."""

QUESTION_TOOLS: list[BaseTool] = [list_cities, search_places, get_weather]
"""Read-only tools for answering questions (no plan, no cost, no changes)."""


def export_schemas() -> list[dict[str, Any]]:
    """``[{name, description, inputSchema}]`` for every tool (MCP tool-list shape)."""
    return [
        {
            "name": t.name,
            "description": t.description,
            "inputSchema": t.args_schema.model_json_schema(),  # type: ignore[union-attr]
        }
        for t in ALL_TOOLS
    ]
