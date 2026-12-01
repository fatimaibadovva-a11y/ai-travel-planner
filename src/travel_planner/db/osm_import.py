"""Offline import of cities and places from OpenStreetMap (Overpass API) into seed records.

This is a developer tool run by ``scripts/fetch_osm.py``. It is not used at runtime by the agent.
Data © OpenStreetMap contributors, available under the ODbL; every record carries this source.

What comes from OSM: names, coordinates, boundary boxes, opening hours, descriptions and ``fee=no``
(free entry, stored as price 0). What does NOT come from OSM and is never invented here: prices
for places that are not tagged ``fee=no``. Those fields stay ``null`` for the developer to fill in.
"""

import json
import os
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import httpx

from travel_planner.db.seed_schema import (
    AliasInput,
    SeedAlias,
    SeedCategory,
    SeedCity,
    SeedCitySource,
    SeedPlace,
)
from travel_planner.domain import BoundingBox, GeoPoint

USER_AGENT = "travel-planner-seed/0.1 (offline seed import)"
OSM_SOURCE = "OpenStreetMap contributors (ODbL) via Overpass API"
FREE_ENTRY_SOURCE = "OpenStreetMap fee=no"
MAX_PLACES_PER_CITY = 25
QUERY_TIMEOUT_S = 60
"""Server-side limit sent as ``[timeout:...]``. The HTTP client waits a bit longer than this."""
HTTP_TIMEOUT_S = QUERY_TIMEOUT_S + 15
RETRY_STATUS = frozenset({429, 502, 503, 504})

# Tags whose values become city aliases, with the alias language (None = not language-specific).
ALIAS_TAGS: dict[str, str | None] = {
    "name": None,
    "name:en": "en",
    "name:az": "az",
    "name:ru": "ru",
    "name:ka": "ka",
    "name:tr": "tr",
    "int_name": None,
}

# Developer-owned place fields: kept from the existing places.json when re-fetching.
DEVELOPER_FIELDS = (
    "estimated_price_min",
    "estimated_price_max",
    "price_source",
    "price_last_updated",
    "indoor_outdoor",
    "estimated_visit_duration_min",
)


class OverpassError(RuntimeError):
    """Overpass did not return usable data after all retries."""


# --- Overpass ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class OverpassResult:
    elements: list[dict]
    endpoint: str
    attempts: int
    duration_s: float
    from_cache: bool = False


def run_overpass(
    query: str,
    client: httpx.Client,
    endpoints: Sequence[str],
    retries: int = 2,
    backoff_s: float = 5.0,
    sleep: Callable[[float], None] = time.sleep,
) -> OverpassResult:
    """POST a query to the first endpoint; after ``retries`` failures there, try the next one.

    Retried: timeouts, network errors, HTTP 429/5xx, and HTTP 200 responses that are not JSON or
    that carry a ``remark`` (Overpass reports runtime errors and overload this way, often with zero
    elements). Any other HTTP status means the query itself is wrong, so it is raised immediately.
    """
    if not endpoints:
        raise OverpassError("no Overpass endpoint configured (OVERPASS_URL_PRIMARY)")
    started = time.monotonic()
    attempts = 0
    problems: list[str] = []
    for endpoint in endpoints:
        last_problem = "no attempt made"
        for attempt in range(retries):
            attempts += 1
            try:
                response = client.post(endpoint, data={"data": query}, timeout=HTTP_TIMEOUT_S)
            except httpx.TimeoutException:
                last_problem = "timeout"
            except httpx.TransportError as exc:
                last_problem = f"network error: {exc.__class__.__name__}"
            else:
                if response.status_code == 200:
                    try:
                        payload = response.json()
                    except ValueError:
                        last_problem = "response was not JSON"
                    else:
                        if not payload.get("remark"):
                            return OverpassResult(
                                elements=payload["elements"],
                                endpoint=endpoint,
                                attempts=attempts,
                                duration_s=time.monotonic() - started,
                            )
                        last_problem = f"remark: {payload['remark'][:200]}"
                elif response.status_code not in RETRY_STATUS:
                    raise OverpassError(f"{endpoint} returned HTTP {response.status_code}")
                else:
                    last_problem = f"HTTP {response.status_code}"
            if attempt < retries - 1:
                sleep(backoff_s * 2**attempt)
        problems.append(f"{endpoint}: {last_problem}")
    raise OverpassError(f"all endpoints failed after {attempts} attempts ({'; '.join(problems)})")


def read_cache(path: Path, query: str) -> OverpassResult | None:
    """Return a cached raw response, or ``None`` if missing or made by a different query."""
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("query") != query:
        return None
    return OverpassResult(
        elements=data["elements"],
        endpoint=data["endpoint"],
        attempts=0,
        duration_s=0.0,
        from_cache=True,
    )


def write_cache(path: Path, query: str, result: OverpassResult, fetched_at: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "fetched_at": fetched_at,
        "endpoint": result.endpoint,
        "query": query,
        "elements": result.elements,
    }
    tmp_path = path.with_name(path.name + ".tmp")
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp_path, path)


def city_query(sources: Sequence[SeedCitySource]) -> str:
    nodes = "".join(f"node({s.osm_place_node});" for s in sources)
    relations = "".join(f"rel({s.osm_boundary_relation});" for s in sources)
    return f"[out:json][timeout:{QUERY_TIMEOUT_S}];({nodes});out body;({relations});out tags bb;"


def places_query(relation_id: int, categories: Sequence[SeedCategory]) -> str:
    area_id = 3_600_000_000 + relation_id  # Overpass area id of an OSM relation
    pairs = sorted(
        {tuple(sel.partition("=")[::2]) for cat in categories for sel in cat.osm_selectors}
    )
    parts = "".join(f'nwr["{key}"="{value}"]["name"](area.a);' for key, value in pairs)
    return f"[out:json][timeout:{QUERY_TIMEOUT_S}];area({area_id})->.a;({parts});out center tags;"


def city_slug(name: str) -> str:
    """File-name-safe city name: ``"Baku"`` → ``"baku"``."""
    return "".join(ch if ch.isalnum() else "_" for ch in name.casefold()).strip("_") or "city"


# --- cities --------------------------------------------------------------------------------------


def build_cities(
    sources: Sequence[SeedCitySource], elements: Sequence[dict], fetched_on: str
) -> list[SeedCity]:
    """City records from OSM place nodes (centre, names) and boundary relations (bbox)."""
    nodes = {e["id"]: e for e in elements if e["type"] == "node"}
    relations = {e["id"]: e for e in elements if e["type"] == "relation"}
    cities: list[SeedCity] = []
    for source in sources:
        node = nodes.get(source.osm_place_node)
        relation = relations.get(source.osm_boundary_relation)
        if node is None or relation is None or "bounds" not in relation:
            raise OverpassError(f"city {source.city_id}: OSM node or boundary missing in response")
        tags = node.get("tags", {})
        bounds = relation["bounds"]
        cities.append(
            SeedCity(
                city_id=source.city_id,
                country_code=source.country_code,
                name=tags.get("name:en") or tags.get("int_name") or tags["name"],
                location=GeoPoint(lat=node["lat"], lon=node["lon"]),
                timezone=source.timezone,
                bbox=BoundingBox(
                    min_lat=bounds["minlat"],
                    max_lat=bounds["maxlat"],
                    min_lon=bounds["minlon"],
                    max_lon=bounds["maxlon"],
                ),
                aliases=_aliases(tags, source.extra_aliases),
                osm_place_node=source.osm_place_node,
                osm_boundary_relation=source.osm_boundary_relation,
                source=OSM_SOURCE,
                last_updated=fetched_on,  # type: ignore[arg-type]
            )
        )
    return sorted(cities, key=lambda city: city.city_id)


def _aliases(tags: dict[str, str], extra: Sequence[AliasInput]) -> tuple[SeedAlias, ...]:
    candidates = [
        (tags[tag], language, OSM_SOURCE) for tag, language in ALIAS_TAGS.items() if tag in tags
    ] + [(item.alias, item.language, "manual spelling") for item in extra]
    seen: set[str] = set()
    aliases: list[SeedAlias] = []
    for spelling, language, source in candidates:
        if spelling not in seen:
            seen.add(spelling)
            aliases.append(SeedAlias(alias=spelling, language=language, source=source))
    return tuple(aliases)


# --- places --------------------------------------------------------------------------------------


def classify(tags: dict[str, str], categories: Sequence[SeedCategory]) -> SeedCategory | None:
    """The first matching category wins, so the order in categories.json is the priority."""
    return next((category for category in categories if category.matches(tags)), None)


def _is_notable(tags: dict[str, str]) -> bool:
    return "wikidata" in tags or "wikipedia" in tags


def build_place_candidates(
    city_id: int,
    currency: str,
    elements: Sequence[dict],
    categories: Sequence[SeedCategory],
    fetched_on: str,
    max_places: int = MAX_PLACES_PER_CITY,
) -> list[dict[str, object]]:
    """Select up to ``max_places`` named places, balanced across categories (no ids yet).

    Notable places (with a Wikidata/Wikipedia link) come first. Places of worship are only kept
    when notable, otherwise every neighbourhood mosque or church would be included.
    Selection is deterministic: round-robin over categories in file order, then by OSM id.
    """
    by_category: dict[str, list[tuple[dict, SeedCategory]]] = {c.category: [] for c in categories}
    seen: set[tuple[str, int]] = set()
    for element in elements:
        tags = element.get("tags", {})
        key = (element["type"], element["id"])
        if key in seen or "name" not in tags:
            continue
        category = classify(tags, categories)
        if category is None or (category.category == "place_of_worship" and not _is_notable(tags)):
            continue
        seen.add(key)
        by_category[category.category].append((element, category))

    for items in by_category.values():
        items.sort(key=lambda it: (not _is_notable(it[0]["tags"]), it[0]["type"], it[0]["id"]))

    selected: list[tuple[dict, SeedCategory]] = []
    queues = [list(items) for items in by_category.values()]
    while len(selected) < max_places and any(queues):
        for queue in queues:
            if queue and len(selected) < max_places:
                selected.append(queue.pop(0))

    return [_candidate(city_id, currency, el, cat, fetched_on) for el, cat in selected]


def _candidate(
    city_id: int, currency: str, element: dict, category: SeedCategory, fetched_on: str
) -> dict[str, object]:
    tags = element["tags"]
    point = element if element["type"] == "node" else element["center"]
    is_free = tags.get("fee") == "no"
    return {
        "city_id": city_id,
        "osm_type": element["type"],
        "osm_id": element["id"],
        "name": tags.get("name:en") or tags["name"],
        "name_local": tags["name"],
        "category": category.category,
        "location": {"lat": point["lat"], "lon": point["lon"]},
        "indoor_outdoor": category.indoor_outdoor,
        "estimated_visit_duration_min": category.default_visit_duration_min,
        "opening_hours": (tags.get("opening_hours") or "")[:500] or None,
        "description": (tags.get("description") or "")[:2000] or None,
        "osm_fee": tags.get("fee"),
        "osm_charge": tags.get("charge"),
        "wikidata": tags.get("wikidata"),
        "estimated_price_min": "0" if is_free else None,
        "estimated_price_max": "0" if is_free else None,
        "currency": currency,
        "price_source": FREE_ENTRY_SOURCE if is_free else None,
        "price_last_updated": fetched_on if is_free else None,
        "source": OSM_SOURCE,
        "last_updated": fetched_on,
    }


def merge_with_existing(
    candidates: Sequence[dict[str, object]], existing: Sequence[SeedPlace]
) -> tuple[list[SeedPlace], int]:
    """Assign place_ids and keep developer-filled fields from the previous places.json.

    Known OSM objects keep their place_id; new ones get the next free id. Returns the places sorted
    by place_id and the number of previous places that OSM no longer returned.
    """
    previous = {(p.osm_type, p.osm_id): p for p in existing}
    next_id = max((p.place_id for p in existing), default=0) + 1
    merged: list[SeedPlace] = []
    matched: set[tuple[object, object]] = set()
    for candidate in candidates:
        key = (candidate["osm_type"], candidate["osm_id"])
        record = dict(candidate)
        old = previous.get(key)  # type: ignore[arg-type]
        if old is not None:
            matched.add(key)
            record["place_id"] = old.place_id
            if old.has_price or not candidate["estimated_price_min"]:
                record.update({f: getattr(old, f) for f in DEVELOPER_FIELDS[:4]})
            record.update({f: getattr(old, f) for f in DEVELOPER_FIELDS[4:]})
        else:
            record["place_id"] = next_id
            next_id += 1
        merged.append(SeedPlace.model_validate(record))
    merged.sort(key=lambda place: place.place_id)
    return merged, len(set(previous) - matched)
