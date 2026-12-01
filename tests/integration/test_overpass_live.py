"""Live smoke test against the real Overpass API. Skipped by default; run with `pytest -m live`."""

import httpx
import pytest

from travel_planner.config import load_settings
from travel_planner.db.osm_import import USER_AGENT, run_overpass

BAKU_PLACE_NODE = 2117350415


@pytest.mark.live
def test_overpass_returns_a_known_city_node() -> None:
    endpoints = load_settings().overpass_endpoints
    with httpx.Client(headers={"User-Agent": USER_AGENT}) as client:
        result = run_overpass(
            f"[out:json][timeout:30];node({BAKU_PLACE_NODE});out;", client, endpoints
        )

    assert [e["id"] for e in result.elements] == [BAKU_PLACE_NODE]
    assert result.elements[0]["tags"].get("name:en") == "Baku"
