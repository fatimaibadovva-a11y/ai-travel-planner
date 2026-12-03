"""Turn raw OpenStreetMap data (scripts/fetch_city_osm.py) into seed rows for the added cities.

Writes cities.csv, city_aliases.csv and places.json in data/seed/. Only the rows of the cities in
city_sources.csv are replaced; Baku, Sheki, Gabala and Tbilisi are never touched. Names and
coordinates come only from OSM. The same raw data always gives the same output.

    python scripts/build_city_places.py              # every city that has raw data
    python scripts/build_city_places.py ganja guba   # only these slugs

A city needs at least 2 hotels, 3 restaurants and 4 attractions (target 4 / 6 / 8). Below
that no places are added; the city row and its names are kept, so the agent knows the city and can
say that it has no places yet.

Sample prices (price_source "sample_data"; no real prices exist in OSM)
- Tier "resort": Shusha, Naftalan, Guba. Tier "town": all others. Both are below Baku.
- Hotels and restaurants get the price ladder of their tier, spread from the most expensive to the
  cheapest step. Order: OSM `stars`, then name keywords (hotels: "grand", "palace", "spa" ... up,
  "motel", "hostel", "villa" ... down; restaurants: cafe, tea house and fast food down), then the
  OSM kind (hotel, guest house, motel, hostel; restaurant, cafe), then the OSM id.
- Attractions: parks, places of worship, memorials, viewpoints, squares, bridges, springs and nature
  are free. Other sights alternate between two ticket prices; theme parks cost more.

indoor_outdoor: museum, gallery, theatre, mall, hotel, restaurant, cafe → indoor; park, garden,
viewpoint, nature → outdoor; everything else → mixed. Castles, fortresses, city walls, mausoleums
and ruins are mixed by name even if OSM tags them as a museum (unless the name says "museum").
"""

import argparse
import csv
import io
import json
import math
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any

from travel_planner.domain import normalize_name

ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "data" / "seed"
RAW = ROOT / "data" / "raw" / "overpass" / "cities"
OSM_SOURCE = "OpenStreetMap contributors (ODbL) via Overpass API"
KM_PER_DEGREE = 111.32

TARGET = {"hotel": 4, "restaurant": 6, "attraction": 8}
MINIMUM = {"hotel": 2, "restaurant": 3, "attraction": 4}

RESORTS = {"shusha", "naftalan", "guba"}
HOTEL_PRICES = {
    "resort": [(180, 260), (120, 170), (80, 110), (45, 65)],
    "town": [(90, 130), (65, 90), (45, 60), (25, 40)],
}
RESTAURANT_PRICES = {
    "resort": [(30, 50), (22, 35), (18, 28), (14, 22), (10, 16), (7, 12)],
    "town": [(22, 35), (16, 26), (13, 20), (10, 16), (8, 12), (5, 9)],
}
TICKET_PRICES = {"resort": [(5, 10), (3, 5)], "town": [(4, 8), (2, 4)]}
THEME_PARK_PRICE = {"resort": (10, 20), "town": (8, 15)}

HOTEL_KINDS = ("hotel", "guest_house", "motel", "hostel")
INDOOR_KINDS = {"museum", "gallery", "theatre", "mall", *HOTEL_KINDS, "restaurant", "cafe"}
NATURE_KINDS = {"waterfall", "beach", "peak"}
OUTDOOR_KINDS = {"park", "garden", "viewpoint", *NATURE_KINDS}
FREE_KINDS = OUTDOOR_KINDS | {"place_of_worship", "mosque", "church", "memorial", "monument"}
DURATION_MIN = {
    "cafe": 45,
    "restaurant": 75,
    "museum": 60,
    "theme_park": 120,
    "place_of_worship": 30,
    "memorial": 30,
    "monument": 30,
    **dict.fromkeys(NATURE_KINDS, 90),
    **dict.fromkeys(HOTEL_KINDS, 60),
}
DEFAULT_DURATION_MIN = 45
KIND_WEIGHT = {"museum": 5, "park": 3, "garden": 3, "place_of_worship": 3, "memorial": 1}
KIND_WEIGHT |= {"monument": 1, **dict.fromkeys(NATURE_KINDS, 3)}
DEFAULT_WEIGHT = 4
MAX_PER_GROUP = 3  # at most 3 parks, 3 places of worship, 3 memorials, unless the city has no more
GROUPS = {"park": "park", "garden": "park", "memorial": "memorial", "monument": "memorial"}
GROUPS |= {"place_of_worship": "worship", "mosque": "worship", "church": "worship"}

# Names that say nothing about the place; banquet halls (weddings) and workers' dormitories.
GENERIC = re.compile(
    r"(kafe|cafe|restoran|restaurant|motel|hotel|otel|hostel|park|abidə|heykəl|muzey|"
    r"məscid|məçid|bayraq|dövlət bayrağı|qonaq evi|mehmanxana|çayxana|çay evi|qullə|[\d\W]+)",
    re.IGNORECASE,
)
NOT_FOR_TRAVELERS = re.compile(r"şadl[ıi]q|toy evi|banquet|wedding|yataqxana", re.IGNORECASE)
HIGH_END_HOTEL = re.compile(
    r"\b(grand|qrand|palace|spa|resort|sheraton|şeraton|hilton|marriott|hyatt)\b|5\*", re.IGNORECASE
)
LOW_END_HOTEL = re.compile(
    r"\b(hostel|motel|guest ?house|qonaq evi|villa|avtovağzal)\b", re.IGNORECASE
)
LOW_END_RESTAURANT = re.compile(
    r"\b(kafe\w*|cafe|çayxana|çay evi|teahouse|fast ?food|dönər|şaurma)\b", re.IGNORECASE
)
FREE_NAME = re.compile(r"meydan|körpü|bulağ|bulaq|seyrangah|bridge", re.IGNORECASE)
PARTLY_OUTDOOR = re.compile(
    r"\bqala(sı)?\b|castle|fortress|\bfort\b|city wall|məqbərə|məğbərə|türbə|mausoleum|"
    r"xarabalıq|ruins",
    re.IGNORECASE,
)
MUSEUM_NAME = re.compile(r"muzey|museum", re.IGNORECASE)
MAUSOLEUM = re.compile(r"məqbərə|məğbərə|türbə|mausoleum|tomb", re.IGNORECASE)
NOT_LATIN = re.compile(r"[Ѐ-ӿႠ-ჿ؀-ۿ]")

# Extra spellings people type. The OSM names and simple Latin spellings are added automatically.
MANUAL_ALIASES = {
    "ganja": ["Gandja"],
    "sumgait": ["Sumgayit"],
    "mingachevir": ["Mingechevir"],
    "lankaran": ["Lenkoran"],
    "shamakhi": ["Shemakha", "Shamakha"],
    "ismayilli": ["Ismailli"],
    "guba": ["Guba", "Kuba"],
    "gusar": ["Gusar", "Kusar"],
    "zagatala": ["Zagatala", "Zakatala"],
    "nakhchivan": ["Nakhichevan", "Nakhchevan"],
}
# Reviewed by hand: OSM names that are not a place to visit, eat or sleep.
SKIP_NAMES = {
    "Yeni Tikili Şamaxı": "new housing",
    "Rabitə Qulləsi": "communication tower",
    "Meysəri Dairəsi": "roundabout",
    "Dəyirman dairəsi": "roundabout",
    "Qırmızı Qəsəbə Dairəsi": "roundabout",
    "Kəpənək dairəsi": "roundabout",
    "Quba Giriş": "town entrance sign",
    "Qala Türməsi": "prison building",
    "Ləzzət Restoran Car": "restaurant tagged as lodging",
    "Rabitə qulləsi": "communication tower",
    "Damba": "dam",
    "Naftalan şəhəri Lövhə": "town sign",
    "Relaks Astara": "same venue as the restaurant 'Relaks' (50 m apart)",
    "Amin Çay Evi": "tea house tagged as lodging",
    "Hərbi təyyarə SU-15": "parked military plane",
    "Ağ Saray": "wedding hall (name:en is 'Wedding Place')",
    "Rövşən Lənkəranski": "private grave",
}
# OSM name:en values with text that is not part of the name.
NAME_EN_FIXES = {
    "Capital bank": "Mingəçevir şəhərinin tarixi muzeyi",  # a museum; name:en is a former tenant
    "Old doomed Turkish bathroom - Hundur Gumbazli High Domed Hamam": "High Domed Hamam",
}
MAPPER_NOTE = re.compile(r"\W*\(?real location.*", re.IGNORECASE)


def clean_name(value: str) -> str:
    """Cleanup as for the first three cities (Cyrillic schwa → ə, no " \\ ..." suffix), and no
    mapper notes such as "(Real Location, as of 2019)"."""
    value = unicodedata.normalize("NFC", value).replace("ә", "ə").replace("Ә", "Ə")
    value = MAPPER_NOTE.sub("", value.split(" \\ ")[0].split(";")[0])
    return " ".join(value.replace('"', "").split())


def simple_latin(value: str) -> str:
    """'Şamaxı' → 'Samaxi', for people who type without Azerbaijani letters."""
    return value.translate(str.maketrans("əƏşŞçÇğĞıİöÖüÜ", "eEsScCgGiIoOuU"))


def kind_of(tags: dict[str, str]) -> tuple[str, str] | None:
    """(our category, OSM kind), or None for objects we do not use."""
    if tags.get("tourism") in HOTEL_KINDS:
        return "hotel", tags["tourism"]
    if tags.get("amenity") in ("restaurant", "cafe"):
        return "restaurant", tags["amenity"]
    if tags.get("tourism") == "attraction" and "religion" in tags:
        return "attraction", "place_of_worship"
    for key in ("tourism", "historic", "leisure", "natural"):
        value = tags.get(key)
        if value in ("memorial", "monument") and MAUSOLEUM.search(tags.get("name", "")):
            value = "mausoleum"
        if value and not (key == "tourism" and value == "attraction" and "historic" in tags):
            return "attraction", value
    return ("attraction", "place_of_worship") if "amenity" in tags else None


def city_bbox(lat: float, lon: float, radius_km: float) -> dict[str, float]:
    dlat = radius_km / KM_PER_DEGREE
    dlon = dlat / math.cos(math.radians(lat))
    box = {"min_lat": lat - dlat, "max_lat": lat + dlat, "min_lon": lon - dlon}
    return {k: round(v, 7) for k, v in {**box, "max_lon": lon + dlon}.items()}


def stars(tags: dict[str, str]) -> int:
    """OSM ``stars`` ("4", "4S", "5 stars") as a number; 0 when missing or unreadable."""
    match = re.match(r"\s*([1-5])", tags.get("stars", ""))
    return int(match[1]) if match else 0


def quality_order(place: dict[str, Any]) -> tuple[int, int, int, int]:
    """Sort key: the best place first (it gets the most expensive step of the ladder)."""
    names = f"{place['name']} | {place['name_az']} | {place['local']}"
    if place["category"] == "hotel":
        level = bool(HIGH_END_HOTEL.search(names)) - bool(LOW_END_HOTEL.search(names))
        kind = HOTEL_KINDS.index(place["kind"])
    else:
        level = -bool(LOW_END_RESTAURANT.search(names))
        kind = int(place["kind"] == "cafe")
    return -place["stars"], -level, kind, place["osm_id"]


def candidates(elements: list[dict[str, Any]], bbox: dict[str, float]) -> list[dict[str, Any]]:
    """Usable named places, best documented first, without repeated names."""
    found = []
    for element in elements:
        tags = element.get("tags", {})
        kind = kind_of(tags)
        if kind is None or "name" not in tags or "place" in tags or tags["name"] in SKIP_NAMES:
            continue
        point = element.get("center", element)
        lat, lon = point.get("lat"), point.get("lon")
        inside = (
            lat is not None
            and bbox["min_lat"] <= lat <= bbox["max_lat"]
            and bbox["min_lon"] <= lon <= bbox["max_lon"]
        )
        local = clean_name(tags["name"])
        name_az = clean_name(tags.get("name:az") or local)
        english = tags.get("name:en") or local
        name = clean_name(NAME_EN_FIXES.get(english, english))
        bad = any(
            GENERIC.fullmatch(n) or NOT_LATIN.search(n) or NOT_FOR_TRAVELERS.search(n)
            for n in (local, name, name_az)
        )
        if not inside or bad:
            continue
        documented = 2 * ("wikidata" in tags or "wikipedia" in tags)
        documented += sum(k in tags for k in ("name:en", "name:az", "website", "cuisine", "stars"))
        weight = KIND_WEIGHT.get(kind[1], DEFAULT_WEIGHT) if kind[0] == "attraction" else 0
        found.append(
            {
                "category": kind[0],
                "kind": kind[1],
                "score": documented + weight,
                "name": name,
                "name_az": name_az,
                "local": local,
                "stars": stars(tags),
                "lat": round(lat, 6),
                "lon": round(lon, 6),
                "osm_type": element["type"],
                "osm_id": element["id"],
            }
        )
    found.sort(key=lambda p: (-p["score"], p["osm_type"], p["osm_id"]))
    seen: set[str] = set()
    unique = []
    for place in found:
        names = {normalize_name(place["name"]), normalize_name(place["name_az"])}
        if not names & seen:
            seen |= names
            unique.append(place)
    return unique


def choose(places: list[dict[str, Any]], category: str) -> list[dict[str, Any]]:
    pool = [p for p in places if p["category"] == category]
    target = TARGET[category]
    first: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    for place in pool:
        if category == "restaurant":  # leave room for both: 4 restaurants and 2 cafes
            group, limit = place["kind"], 4 if place["kind"] == "restaurant" else 2
        elif category == "hotel":  # 3 hotels and 1 guest house, motel or hostel
            group = "hotel" if place["kind"] == "hotel" else "other"
            limit = 3 if group == "hotel" else 1
        else:
            group = GROUPS.get(place["kind"], "")
            limit = MAX_PER_GROUP if group else target
        if counts.get(group, 0) < limit:
            counts[group] = counts.get(group, 0) + 1
            first.append(place)
    rest = [p for p in pool if p not in first]
    return (first + rest)[:target]


def spread(ladder: list[tuple[int, int]], count: int) -> list[tuple[int, int]]:
    """``count`` steps of the ladder, always with the most expensive and the cheapest one."""
    if count == 1:
        return [ladder[len(ladder) // 2]]
    return [ladder[round(i * (len(ladder) - 1) / (count - 1))] for i in range(count)]


def set_prices(chosen: dict[str, list[dict[str, Any]]], tier: str) -> None:
    hotels = sorted(chosen["hotel"], key=quality_order)
    restaurants = sorted(chosen["restaurant"], key=quality_order)
    for group, ladder in ((hotels, HOTEL_PRICES), (restaurants, RESTAURANT_PRICES)):
        for place, price in zip(group, spread(ladder[tier], len(group)), strict=True):
            place["price"] = price
    tickets = 0
    for place in sorted(chosen["attraction"], key=lambda p: p["osm_id"]):
        if place["kind"] in FREE_KINDS or FREE_NAME.search(place["local"]):
            place["price"] = (0, 0)
        elif place["kind"] == "theme_park":
            place["price"] = THEME_PARK_PRICE[tier]
        else:
            place["price"] = TICKET_PRICES[tier][tickets % 2]
            tickets += 1


def place_record(place: dict[str, Any], city_id: int, updated: str) -> dict[str, Any]:
    kind = place["kind"]
    setting = "indoor" if kind in INDOOR_KINDS else "outdoor" if kind in OUTDOOR_KINDS else "mixed"
    local = place["local"]
    names = f"{place['name']} | {place['name_az']} | {local}"
    if place["category"] == "attraction" and not MUSEUM_NAME.search(names):
        setting = "mixed" if PARTLY_OUTDOOR.search(names) else setting
    return {
        "city_id": city_id,
        "name": place["name"],
        "name_az": place["name_az"],
        "category": place["category"],
        "lat": place["lat"],
        "lon": place["lon"],
        "indoor_outdoor": setting,
        "estimated_price_min": str(place["price"][0]),
        "estimated_price_max": str(place["price"][1]),
        "currency": "AZN",
        "estimated_visit_duration_min": DURATION_MIN.get(kind, DEFAULT_DURATION_MIN),
        "description": f"Local name: {local}." if local != place["name"] else None,
        "osm_type": place["osm_type"],
        "osm_id": place["osm_id"],
        "source": "OpenStreetMap (ODbL)",
        "price_source": "sample_data",
        "last_updated": updated,
    }


def city_aliases(source: dict[str, str], tags: dict[str, str]) -> list[tuple[str, str, str]]:
    """(alias, language, source) without repeated spellings."""
    name_az = source["name_az"]
    rows = [(tags["name"], "", OSM_SOURCE)]
    rows += [
        (tags[f"name:{lang}"], lang, OSM_SOURCE)
        for lang in ("az", "en", "ru", "tr")
        if f"name:{lang}" in tags
    ]
    manual = [name_az, simple_latin(name_az), name_az.replace("ı", "i")]  # "NAXÇIVAN" folds to i
    rows += [(a, "az", "manual spelling") for a in manual]
    manual = [source["name_en"], *MANUAL_ALIASES.get(source["slug"], [])]
    rows += [(a, "en", "manual spelling") for a in manual]
    unique = {}
    for row in rows:
        unique.setdefault(normalize_name(row[0]), row)
    return list(unique.values())


def build_city(source: dict[str, str], raw: dict[str, Any]) -> dict[str, Any] | str:
    """The seed rows of one city, or the reason why it is skipped."""
    towns = [e for e in raw["elements"] if e.get("tags", {}).get("place") in ("city", "town")]
    if not towns:
        return "no town node in OSM"
    town = min(towns, key=lambda e: e["id"])
    city_id = int(source["city_id"])
    bbox = city_bbox(town["lat"], town["lon"], float(source["radius_km"]))
    places = candidates(raw["elements"], bbox)
    chosen = {category: choose(places, category) for category in TARGET}
    short = [
        f"{len(chosen[c])} {c} (min {MINIMUM[c]})" for c in TARGET if len(chosen[c]) < MINIMUM[c]
    ]
    if not short:
        set_prices(chosen, "resort" if source["slug"] in RESORTS else "town")
    updated = raw["fetched_at"][:10]
    city = {
        "city_id": city_id,
        "country_code": "AZ",
        "name": source["name_en"],
        "name_az": source["name_az"],
        "lat": town["lat"],
        "lon": town["lon"],
        "timezone": "Asia/Baku",
        **{f"bbox_{k}": v for k, v in bbox.items()},
        "osm_place_node": town["id"],
        "osm_boundary_relation": "",
        "source": OSM_SOURCE,
        "last_updated": updated,
    }
    return {
        "city": city,
        "aliases": [(city_id, *row) for row in city_aliases(source, town["tags"])],
        "short": "too few places: " + ", ".join(short) if short else "",
        "places": []
        if short
        else [place_record(p, city_id, updated) for c in TARGET for p in chosen[c]],
    }


def read_rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def write_rows(path: Path, rows: list[dict[str, Any]], columns: list[str]) -> None:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, columns)  # CRLF, like the existing files
    writer.writeheader()
    writer.writerows(sorted(rows, key=lambda r: int(r["city_id"])))
    path.write_bytes(buffer.getvalue().encode("utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("slugs", nargs="*", help="only these city slugs")
    args = parser.parse_args()

    sources = read_rows(SEED / "city_sources.csv")
    cities = read_rows(SEED / "cities.csv")
    aliases = read_rows(SEED / "city_aliases.csv")
    places = json.loads((SEED / "places.json").read_text(encoding="utf-8"))
    city_columns, alias_columns = list(cities[0]), list(aliases[0])
    skipped = []
    for source in sources:
        raw_path = RAW / f"{source['slug']}.json"
        if (args.slugs and source["slug"] not in args.slugs) or not raw_path.exists():
            continue
        built = build_city(source, json.loads(raw_path.read_text(encoding="utf-8")))
        city_id = source["city_id"]
        cities = [r for r in cities if str(r["city_id"]) != city_id]
        aliases = [r for r in aliases if str(r["city_id"]) != city_id]
        places = [p for p in places if str(p["city_id"]) != city_id]
        reason = built if isinstance(built, str) else built["short"]
        if reason:
            skipped.append(source["slug"])
            print(f"{source['slug']}: no places added, {reason}")
        if isinstance(built, str):
            continue
        used = {(p["osm_type"], p["osm_id"]) for p in places}
        repeated = [p["name"] for p in built["places"] if (p["osm_type"], p["osm_id"]) in used]
        if repeated:
            raise SystemExit(f"{source['slug']}: already used in another city: {repeated}")
        cities.append(built["city"])
        aliases += [dict(zip(alias_columns, row, strict=True)) for row in built["aliases"]]
        places += built["places"]
        if reason:
            continue
        counts = [sum(p["category"] == c for p in built["places"]) for c in TARGET]
        print(f"{source['slug']}: hotel/restaurant/attraction = {'/'.join(map(str, counts))}")

    write_rows(SEED / "cities.csv", cities, city_columns)
    write_rows(SEED / "city_aliases.csv", aliases, alias_columns)
    places.sort(key=lambda p: p["city_id"])  # stable: the order inside a city is kept
    text = json.dumps(places, ensure_ascii=False, indent=2) + "\n"
    (SEED / "places.json").write_text(text, encoding="utf-8")
    if skipped:
        print("Skipped: " + " ".join(skipped))
    return 0


if __name__ == "__main__":
    sys.exit(main())
