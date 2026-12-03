"""Fetch raw OpenStreetMap data for the cities in data/seed/city_sources.csv.

For every city one Overpass query returns the town's place node (with its names) and the named
hotels, restaurants, cafes and sights within ``radius_km`` of it. The raw JSON is saved to
data/raw/overpass/cities/<slug>.json (git-ignored); scripts/build_city_places.py turns it into
seed data.

Run it on a machine with normal internet access:
    python scripts/fetch_city_osm.py            # fetch the missing cities
    python scripts/fetch_city_osm.py --force    # fetch all again
    python scripts/fetch_city_osm.py ganja guba # only these slugs
"""

import argparse
import csv
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "data" / "seed" / "city_sources.csv"
OUT_DIR = ROOT / "data" / "raw" / "overpass" / "cities"
ENDPOINTS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)
HEADERS = {"User-Agent": "osm-seed-script/1.0"}  # Overpass rejects the default httpx agent (406)
MAX_ATTEMPTS = 3
PAUSE_BETWEEN_CITIES_S = 5

QUERY = """[out:json][timeout:120];
area["ISO3166-1"="AZ"][admin_level=2]->.az;
(
  node(area.az)["place"~"^(city|town)$"]["name"="{name_az}"];
  node(area.az)["place"~"^(city|town)$"]["name:en"="{name_en}"];
)->.c;
.c out body;
(
  nwr(around.c:{radius_m})["tourism"~"^(hotel|guest_house|motel|hostel)$"]["name"];
  nwr(around.c:{radius_m})["amenity"~"^(restaurant|cafe)$"]["name"];
  nwr(around.c:{radius_m})["tourism"~"^(attraction|museum|gallery|viewpoint|theme_park)$"]["name"];
  nwr(around.c:{radius_m})["historic"~"^(castle|fort|palace|ruins|monument|memorial|archaeological_site|mosque|church|tomb|mausoleum)$"]["name"];
  nwr(around.c:{radius_m})["amenity"="place_of_worship"]["name"];
  nwr(around.c:{radius_m})["leisure"~"^(park|garden)$"]["name"];
  nwr(around.c:{radius_m})["natural"~"^(waterfall|beach|peak)$"]["name"];
);
out center tags;
"""


def read_sources() -> list[dict[str, str]]:
    with SOURCES.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def fetch(query: str) -> tuple[dict, str]:
    last_error = ""
    for endpoint in ENDPOINTS:
        for attempt in range(MAX_ATTEMPTS):
            try:
                response = httpx.post(endpoint, data={"data": query}, headers=HEADERS, timeout=180)
                if response.status_code == 200:
                    return response.json(), endpoint
                last_error = f"{endpoint}: HTTP {response.status_code}"
            except (httpx.HTTPError, ValueError) as exc:  # ValueError: 200 with a non-JSON body
                last_error = f"{endpoint}: {type(exc).__name__}"
            time.sleep(2 * 2**attempt)
    raise RuntimeError(last_error)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("slugs", nargs="*", help="only these city slugs")
    parser.add_argument("--force", action="store_true", help="fetch again even if the file exists")
    args = parser.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    failed = []
    for row in read_sources():
        slug = row["slug"]
        if args.slugs and slug not in args.slugs:
            continue
        out = OUT_DIR / f"{slug}.json"
        if out.exists() and not args.force:
            print(f"{slug}: already fetched, skipped")
            continue
        query = QUERY.format(
            name_az=row["name_az"],
            name_en=row["name_en"],
            radius_m=int(float(row["radius_km"]) * 1000),
        )
        print(f"{slug}: fetching ...", flush=True)
        try:
            data, endpoint = fetch(query)
        except RuntimeError as exc:
            print(f"{slug}: FAILED ({exc})")
            failed.append(slug)
            continue
        elements = data.get("elements", [])
        towns = [e for e in elements if e.get("tags", {}).get("place") in ("city", "town")]
        payload = {
            "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "endpoint": endpoint,
            "query": query,
            "elements": elements,
        }
        tmp = out.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(out)
        print(f"{slug}: {len(elements)} elements, {len(towns)} town node(s)")
        if not towns:
            print(f"{slug}: WARNING no town node found, check name_az/name_en")
        time.sleep(PAUSE_BETWEEN_CITIES_S)

    if failed:
        print("Failed: " + " ".join(failed) + " (run again later with these slugs)")
        return 1
    print("Done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
