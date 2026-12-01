"""Offline tests for the OSM import helpers. HTTP is mocked with httpx.MockTransport."""

import json
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from travel_planner.db.osm_import import (
    CategoryRule,
    OverpassError,
    OverpassResult,
    build_city_rows,
    build_place_rows,
    city_slug,
    classify,
    load_category_rules,
    load_city_sources,
    merge_with_existing,
    read_cache,
    run_overpass,
    write_cache,
    write_csv,
)

FIXTURES = Path(__file__).parents[2] / "fixtures"
SEED = FIXTURES / "seed"
PRIMARY = "http://primary.test/api"
FALLBACK = "http://fallback.test/api"


def elements(name: str) -> list[dict]:
    return json.loads((FIXTURES / "overpass" / name).read_text(encoding="utf-8"))["elements"]


@pytest.fixture
def rules() -> list[CategoryRule]:
    return load_category_rules(SEED / "categories.csv")


# --- inputs and classification -------------------------------------------------------------------


def test_category_rules_are_parsed_in_file_order(rules: list[CategoryRule]) -> None:
    assert [r.category for r in rules] == ["museum", "place_of_worship", "viewpoint", "park"]
    assert rules[3].selectors == (("leisure", "park"), ("leisure", "garden"))


def test_first_matching_rule_wins(rules: list[CategoryRule]) -> None:
    tags = {"tourism": "viewpoint", "leisure": "park"}
    assert classify(tags, rules).category == "viewpoint"  # type: ignore[union-attr]
    assert classify({"amenity": "cafe"}, rules) is None


def test_city_sources_include_manual_aliases() -> None:
    sources = load_city_sources(SEED / "city_sources.csv")
    assert sources[0].extra_aliases == (("Alfaa", "az"),)
    assert sources[1].extra_aliases == ()


# --- cities --------------------------------------------------------------------------------------


def test_city_rows_use_english_name_node_centre_and_relation_bbox() -> None:
    sources = load_city_sources(SEED / "city_sources.csv")
    cities, aliases = build_city_rows(sources, elements("cities.json"), "2026-11-30")

    assert [c["name"] for c in cities] == ["Alpha", "Beta"]
    assert (cities[0]["lat"], cities[0]["bbox_max_lon"]) == (40.0, 49.1)
    alpha_aliases = [(a["alias"], a["language"]) for a in aliases if a["city_id"] == 1]
    assert alpha_aliases == [("Alfa", None), ("Alpha", "en"), ("Alfaa", "az")]  # "Alfa" once


def test_city_rows_fail_when_osm_data_is_missing() -> None:
    sources = load_city_sources(SEED / "city_sources.csv")
    with pytest.raises(OverpassError, match="city 2"):
        build_city_rows(sources, elements("cities.json")[:3], "2026-11-30")


# --- places --------------------------------------------------------------------------------------


def test_place_rows_are_selected_and_mapped(rules: list[CategoryRule]) -> None:
    rows = build_place_rows(1, "AZN", elements("places_201.json"), rules, "2026-11-30")
    by_osm_id = {r["osm_id"]: r for r in rows}

    # unnamed museum, cafe, duplicate and non-notable place of worship are not selected
    assert sorted(by_osm_id) == [1001, 1002, 1003, 1005]
    # round-robin over categories in rule order
    assert [r["category"] for r in rows] == ["museum", "place_of_worship", "viewpoint", "park"]

    museum = by_osm_id[1001]
    assert museum["name"] == "Alpha Museum" and museum["name_local"] == "Alfa Muzeyi"
    assert museum["estimated_price_min"] is None  # no fee tag: price stays empty
    assert museum["opening_hours"] == "Tu-Su 10:00-18:00"

    park = by_osm_id[1002]
    assert (park["lat"], park["lon"]) == (40.02, 49.02)  # way uses its centre
    assert (park["estimated_price_min"], park["estimated_price_max"]) == ("0", "0")
    assert park["price_source"] == "OpenStreetMap fee=no"


def test_place_rows_respect_the_limit(rules: list[CategoryRule]) -> None:
    rows = build_place_rows(1, "AZN", elements("places_201.json"), rules, "d", max_places=2)
    assert [r["category"] for r in rows] == ["museum", "place_of_worship"]


def test_charge_is_kept_for_reference_but_not_used_as_price(rules: list[CategoryRule]) -> None:
    (row,) = build_place_rows(2, "GEL", elements("places_202.json"), rules, "2026-11-30")
    assert row["osm_charge"] == "10 GEL"
    assert row["estimated_price_min"] is None


def test_merge_keeps_ids_and_developer_columns() -> None:
    previous = [
        {"place_id": "7", "osm_type": "node", "osm_id": "1001", "estimated_price_min": "4",
         "estimated_price_max": "8", "price_source": "museum website", "indoor_outdoor": "mixed"},
        {"place_id": "9", "osm_type": "node", "osm_id": "9999", "estimated_price_min": ""},
    ]  # fmt: skip
    new = [
        {
            "osm_type": "node",
            "osm_id": 1001,
            "estimated_price_min": None,
            "indoor_outdoor": "indoor",
        },
        {"osm_type": "way", "osm_id": 1002, "estimated_price_min": "0"},
    ]
    merged, dropped = merge_with_existing(new, previous)

    assert [r["place_id"] for r in merged] == [7, 10]
    assert merged[0]["estimated_price_min"] == "4"
    assert merged[0]["price_source"] == "museum website"
    assert merged[0]["indoor_outdoor"] == "mixed"
    assert merged[1]["estimated_price_min"] == "0"
    assert dropped == 1


# --- Overpass client -----------------------------------------------------------------------------


def client_for(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def ok(payload: dict) -> httpx.Response:
    return httpx.Response(200, json=payload)


def scripted(*responses: httpx.Response | Exception) -> Callable[[httpx.Request], httpx.Response]:
    queue = list(responses)
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    handler.calls = calls  # type: ignore[attr-defined]
    return handler


def overpass(handler: Callable[[httpx.Request], httpx.Response]) -> OverpassResult:
    with client_for(handler) as client:
        return run_overpass("q", client, [PRIMARY, FALLBACK], retries=2, backoff_s=0)


def test_success_on_first_attempt() -> None:
    result = overpass(scripted(ok({"elements": [{"id": 1}]})))
    assert (result.elements, result.endpoint, result.attempts) == ([{"id": 1}], PRIMARY, 1)


def test_remark_is_treated_as_failure_and_retried() -> None:
    handler = scripted(
        ok({"elements": [], "remark": "runtime error: Query timed out"}),
        ok({"elements": [{"id": 1}]}),
    )
    result = overpass(handler)
    assert (result.attempts, result.endpoint) == (2, PRIMARY)


def test_non_json_and_timeout_are_retried() -> None:
    handler = scripted(
        httpx.Response(200, text="<html>overloaded</html>"),
        httpx.ReadTimeout("slow"),
        ok({"elements": []}),
    )
    result = overpass(handler)
    assert (result.attempts, result.endpoint) == (3, FALLBACK)


def test_fallback_is_used_after_primary_retries_fail() -> None:
    handler = scripted(httpx.Response(502), httpx.Response(504), ok({"elements": [{"id": 2}]}))
    result = overpass(handler)
    assert result.endpoint == FALLBACK
    assert result.attempts == 3
    assert handler.calls == [PRIMARY, PRIMARY, FALLBACK]  # type: ignore[attr-defined]


def test_all_endpoints_failing_raises_with_details() -> None:
    handler = scripted(*[httpx.Response(429)] * 4)
    with pytest.raises(OverpassError, match="all endpoints failed after 4 attempts.*HTTP 429"):
        overpass(handler)


def test_bad_request_is_not_retried() -> None:
    handler = scripted(httpx.Response(400))
    with pytest.raises(OverpassError, match="HTTP 400"):
        overpass(handler)
    assert len(handler.calls) == 1  # type: ignore[attr-defined]


def test_backoff_doubles_between_attempts() -> None:
    waits: list[float] = []
    handler = scripted(httpx.Response(503), httpx.Response(503), ok({"elements": []}))
    with client_for(handler) as client:
        run_overpass("q", client, [PRIMARY], retries=3, backoff_s=1.5, sleep=waits.append)
    assert waits == [1.5, 3.0]


# --- cache and files -----------------------------------------------------------------------------


def test_cache_round_trip_and_query_mismatch(tmp_path: Path) -> None:
    path = tmp_path / "raw" / "alpha.json"
    result = OverpassResult(elements=[{"id": 1}], endpoint=PRIMARY, attempts=2, duration_s=3.0)
    write_cache(path, "query A", result, "2026-11-30T10:00:00+00:00")

    cached = read_cache(path, "query A")
    assert cached is not None and cached.from_cache
    assert (cached.elements, cached.endpoint) == ([{"id": 1}], PRIMARY)
    assert read_cache(path, "query B") is None
    assert read_cache(tmp_path / "missing.json", "query A") is None
    assert not list(path.parent.glob("*.tmp"))


def test_write_csv_leaves_no_temporary_file(tmp_path: Path) -> None:
    path = tmp_path / "out.csv"
    write_csv(path, ["a", "b"], [{"a": 1, "b": None}])
    assert path.read_text(encoding="utf-8").splitlines() == ["a,b", "1,"]
    assert not (tmp_path / "out.csv.tmp").exists()


@pytest.mark.parametrize(
    ("name", "slug"), [("Baku", "baku"), ("New York", "new_york"), ("Şəki", "şəki")]
)
def test_city_slug(name: str, slug: str) -> None:
    assert city_slug(name) == slug
