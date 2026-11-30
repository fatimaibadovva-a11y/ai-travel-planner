"""Offline import of cities and places from OpenStreetMap (Overpass API) into seed CSV rows.

This is a developer tool run by ``scripts/fetch_osm.py``. It is not used at runtime by the agent.
Data © OpenStreetMap contributors, available under the ODbL; every row records this source.

What comes from OSM: names, coordinates, boundary boxes, opening hours, descriptions and ``fee=no``
(free entry, stored as price 0). What does NOT come from OSM and is never invented here: prices for places
that are not tagged ``fee=no``. Those columns stay empty for the developer to fill in.
"""

import csv
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

import httpx

OVERPASS_URL = "https://overpass-api.de/api/interpreter"
USER_AGENT = "travel-planner-seed/0.1 (offline seed import)"
OSM_SOURCE = "OpenStreetMap contributors (ODbL) via Overpass API"
MAX_PLACES_PER_CITY = 25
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

# Developer-owned place columns: kept from an existing places.csv when re-fetching.
DEVELOPER_COLUMNS = (
    "estimated_price_min",
    "estimated_price_max",
    "price_source",
    "price_last_updated",
    "indoor_outdoor",
    "estimated_visit_duration_min",
)

CITY_COLUMNS = [
    "city_id", "country_code", "name", "lat", "lon", "timezone",
    "bbox_min_lat", "bbox_max_lat", "bbox_min_lon", "bbox_max_lon",
    "osm_place_node", "osm_boundary_relation", "source", "last_updated",
]  # fmt: skip
ALIAS_COLUMNS = ["city_id", "alias", "language", "source"]
PLACE_COLUMNS = [
    "place_id", "city_id", "osm_type", "osm_id", "name", "name_local", "category",
    "lat", "lon", "indoor_outdoor", "estimated_visit_duration_min", "opening_hours", "description",
    "osm_fee", "osm_charge", "wikidata",
    "estimated_price_min", "estimated_price_max", "currency", "price_source", "price_last_updated",
    "source", "last_updated",
]  # fmt: skip


class OverpassError(RuntimeError):
    """Overpass did not return usable data after all retries."""


# --- inputs --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class CategoryRule:
    category: str
    selectors: tuple[tuple[str, str], ...]
    indoor_outdoor: str
    default_visit_duration_min: int

    def matches(self, tags: dict[str, str]) -> bool:
        return any(tags.get(key) == value for key, value in self.selectors)


@dataclass(frozen=True)
class CitySource:
    city_id: int
    country_code: str
    osm_place_node: int
    osm_boundary_relation: int
    timezone: str
    extra_aliases: tuple[tuple[str, str | None], ...]


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def write_csv(path: Path, columns: Sequence[str], rows: Iterable[dict[str, object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(columns), extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: "" if row.get(k) is None else row[k] for k in columns})


def load_category_rules(path: Path) -> list[CategoryRule]:
    rules = []
    for row in read_csv(path):
        selectors = tuple(
            tuple(part.split("=", 1)) for part in row["osm_selectors"].split("|") if part
        )
        rules.append(
            CategoryRule(
                category=row["category"],
                selectors=selectors,  # type: ignore[arg-type]
                indoor_outdoor=row["indoor_outdoor"],
                default_visit_duration_min=int(row["default_visit_duration_min"]),
            )
        )
    return rules


def load_city_sources(path: Path) -> list[CitySource]:
    sources = []
    for row in read_csv(path):
        aliases: list[tuple[str, str | None]] = []
        for item in filter(None, row.get("extra_aliases", "").split("|")):
            spelling, _, language = item.partition(":")
            aliases.append((spelling, language or None))
        sources.append(
            CitySource(
                city_id=int(row["city_id"]),
                country_code=row["country_code"],
                osm_place_node=int(row["osm_place_node"]),
                osm_boundary_relation=int(row["osm_boundary_relation"]),
                timezone=row["timezone"],
                extra_aliases=tuple(aliases),
            )
        )
    return sources


# --- Overpass ------------------------------------------------------------------------------------


def run_overpass(
    query: str, client: httpx.Client, retries: int = 4, backoff_s: float = 5.0
) -> list[dict]:
    """POST a query and return its elements, retrying with exponential backoff.

    Retried: timeouts, HTTP 429/5xx, and HTTP 200 responses that are not JSON or that carry a
    ``remark`` (Overpass reports runtime errors and overload this way, often with zero elements).
    """
    last_problem = "no attempt made"
    for attempt in range(retries):
        try:
            response = client.post(OVERPASS_URL, data={"data": query})
        except httpx.TimeoutException:
            last_problem = "timeout"
        else:
            if response.status_code == 200:
                try:
                    payload = response.json()
                except ValueError:
                    last_problem = "response was not JSON"
                else:
                    if not payload.get("remark"):
                        return payload["elements"]
                    last_problem = f"remark: {payload['remark'][:200]}"
            elif response.status_code not in RETRY_STATUS:
                raise OverpassError(f"Overpass returned HTTP {response.status_code}")
            else:
                last_problem = f"HTTP {response.status_code}"
        if attempt < retries - 1:
            time.sleep(backoff_s * 2**attempt)
    raise OverpassError(f"Overpass failed after {retries} attempts ({last_problem})")


def city_query(sources: Sequence[CitySource]) -> str:
    nodes = "".join(f"node({s.osm_place_node});" for s in sources)
    relations = "".join(f"rel({s.osm_boundary_relation});" for s in sources)
    return f"[out:json][timeout:60];({nodes});out body;({relations});out tags bb;"


def places_query(relation_id: int, rules: Sequence[CategoryRule]) -> str:
    area_id = 3_600_000_000 + relation_id  # Overpass area id of an OSM relation
    selectors = sorted({sel for rule in rules for sel in rule.selectors})
    parts = "".join(f'nwr["{key}"="{value}"]["name"](area.a);' for key, value in selectors)
    return f"[out:json][timeout:120];area({area_id})->.a;({parts});out center tags;"


# --- cities --------------------------------------------------------------------------------------


def build_city_rows(
    sources: Sequence[CitySource], elements: Sequence[dict], fetched_on: str
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    nodes = {e["id"]: e for e in elements if e["type"] == "node"}
    relations = {e["id"]: e for e in elements if e["type"] == "relation"}
    cities: list[dict[str, object]] = []
    aliases: list[dict[str, object]] = []
    for source in sources:
        node = nodes.get(source.osm_place_node)
        relation = relations.get(source.osm_boundary_relation)
        if node is None or relation is None or "bounds" not in relation:
            raise OverpassError(f"city {source.city_id}: OSM node or boundary missing in response")
        tags = node.get("tags", {})
        bounds = relation["bounds"]
        cities.append(
            {
                "city_id": source.city_id,
                "country_code": source.country_code,
                "name": tags.get("name:en") or tags.get("int_name") or tags["name"],
                "lat": node["lat"],
                "lon": node["lon"],
                "timezone": source.timezone,
                "bbox_min_lat": bounds["minlat"],
                "bbox_max_lat": bounds["maxlat"],
                "bbox_min_lon": bounds["minlon"],
                "bbox_max_lon": bounds["maxlon"],
                "osm_place_node": source.osm_place_node,
                "osm_boundary_relation": source.osm_boundary_relation,
                "source": OSM_SOURCE,
                "last_updated": fetched_on,
            }
        )
        seen: set[str] = set()
        candidates = [
            (tags[tag], language, OSM_SOURCE) for tag, language in ALIAS_TAGS.items() if tag in tags
        ] + [(spelling, language, "manual spelling") for spelling, language in source.extra_aliases]
        for spelling, language, alias_source in candidates:
            if spelling not in seen:
                seen.add(spelling)
                aliases.append(
                    {
                        "city_id": source.city_id,
                        "alias": spelling,
                        "language": language,
                        "source": alias_source,
                    }
                )
    return cities, aliases


# --- places --------------------------------------------------------------------------------------


def classify(tags: dict[str, str], rules: Sequence[CategoryRule]) -> CategoryRule | None:
    """The first matching rule wins, so the order in categories.csv is the priority."""
    return next((rule for rule in rules if rule.matches(tags)), None)


def _is_notable(tags: dict[str, str]) -> bool:
    return "wikidata" in tags or "wikipedia" in tags


def build_place_rows(
    city_id: int,
    currency: str,
    elements: Sequence[dict],
    rules: Sequence[CategoryRule],
    fetched_on: str,
    max_places: int = MAX_PLACES_PER_CITY,
) -> list[dict[str, object]]:
    """Select up to ``max_places`` named places, balanced across categories.

    Notable places (with a Wikidata/Wikipedia link) come first. Places of worship are only kept
    when notable, otherwise every neighbourhood mosque or church would be included.
    Selection is deterministic: round-robin over categories in rule order, then by OSM id.
    """
    by_category: dict[str, list[tuple[dict, CategoryRule]]] = {r.category: [] for r in rules}
    seen: set[tuple[str, int]] = set()
    for element in elements:
        tags = element.get("tags", {})
        key = (element["type"], element["id"])
        if key in seen or "name" not in tags:
            continue
        rule = classify(tags, rules)
        if rule is None or (rule.category == "place_of_worship" and not _is_notable(tags)):
            continue
        seen.add(key)
        by_category[rule.category].append((element, rule))

    for items in by_category.values():
        items.sort(key=lambda item: (not _is_notable(item[0]["tags"]), item[0]["type"], item[0]["id"]))

    selected: list[tuple[dict, CategoryRule]] = []
    queues = [list(items) for items in by_category.values()]
    while len(selected) < max_places and any(queues):
        for queue in queues:
            if queue and len(selected) < max_places:
                selected.append(queue.pop(0))

    return [_place_row(city_id, currency, element, rule, fetched_on) for element, rule in selected]


def _place_row(
    city_id: int, currency: str, element: dict, rule: CategoryRule, fetched_on: str
) -> dict[str, object]:
    tags = element["tags"]
    point = element if element["type"] == "node" else element["center"]
    is_free = tags.get("fee") == "no"
    return {
        "place_id": None,
        "city_id": city_id,
        "osm_type": element["type"],
        "osm_id": element["id"],
        "name": tags.get("name:en") or tags["name"],
        "name_local": tags["name"],
        "category": rule.category,
        "lat": point["lat"],
        "lon": point["lon"],
        "indoor_outdoor": rule.indoor_outdoor,
        "estimated_visit_duration_min": rule.default_visit_duration_min,
        "opening_hours": (tags.get("opening_hours") or "")[:500] or None,
        "description": (tags.get("description") or "")[:2000] or None,
        "osm_fee": tags.get("fee"),
        "osm_charge": tags.get("charge"),
        "wikidata": tags.get("wikidata"),
        "estimated_price_min": "0" if is_free else None,
        "estimated_price_max": "0" if is_free else None,
        "currency": currency,
        "price_source": "OpenStreetMap fee=no" if is_free else None,
        "price_last_updated": fetched_on if is_free else None,
        "source": OSM_SOURCE,
        "last_updated": fetched_on,
    }


def merge_with_existing(
    new_rows: Sequence[dict[str, object]], existing_rows: Sequence[dict[str, str]]
) -> tuple[list[dict[str, object]], int]:
    """Keep place_ids and developer-filled columns from a previous places.csv.

    Returns the merged rows and the number of previous rows that are no longer in OSM.
    """
    previous = {(r["osm_type"], str(r["osm_id"])): r for r in existing_rows}
    next_id = max((int(r["place_id"]) for r in existing_rows if r.get("place_id")), default=0) + 1
    merged: list[dict[str, object]] = []
    matched: set[tuple[str, str]] = set()
    for row in new_rows:
        key = (str(row["osm_type"]), str(row["osm_id"]))
        old = previous.get(key)
        result = dict(row)
        if old is not None:
            matched.add(key)
            result["place_id"] = int(old["place_id"])
            for column in DEVELOPER_COLUMNS:
                if old.get(column):
                    result[column] = old[column]
        else:
            result["place_id"] = next_id
            next_id += 1
        merged.append(result)
    merged.sort(key=lambda r: int(r["place_id"]))  # type: ignore[arg-type]
    return merged, len(set(previous) - matched)
