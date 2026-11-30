"""Fetch cities and places from OpenStreetMap into data/seed/*.csv.

Inputs (edited by hand): data/seed/city_sources.csv, data/seed/categories.csv, data/seed/countries.csv
Outputs: cities.csv, city_aliases.csv, places.csv (developer columns kept), price_estimates.csv (template)

Usage:
    python scripts/fetch_osm.py
    python scripts/fetch_osm.py --seed-dir data/seed --max-per-city 25
"""

import argparse
import sys
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import httpx

from travel_planner.db.osm_import import (
    ALIAS_COLUMNS,
    CITY_COLUMNS,
    MAX_PLACES_PER_CITY,
    PLACE_COLUMNS,
    USER_AGENT,
    OverpassError,
    build_city_rows,
    build_place_rows,
    city_query,
    load_category_rules,
    load_city_sources,
    merge_with_existing,
    places_query,
    read_csv,
    run_overpass,
    write_csv,
)
from travel_planner.db.seed import write_price_template

PAUSE_BETWEEN_QUERIES_S = 2.0  # be polite to the shared public Overpass server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fetch seed data from OpenStreetMap.")
    parser.add_argument("--seed-dir", type=Path, default=Path("data/seed"))
    parser.add_argument("--max-per-city", type=int, default=MAX_PLACES_PER_CITY)
    args = parser.parse_args(argv)
    seed_dir: Path = args.seed_dir

    fetched_on = datetime.now(UTC).date().isoformat()
    sources = load_city_sources(seed_dir / "city_sources.csv")
    rules = load_category_rules(seed_dir / "categories.csv")
    currency_by_country = {
        r["code"]: r["default_currency"] for r in read_csv(seed_dir / "countries.csv")
    }

    try:
        with httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=180) as client:
            city_rows, alias_rows = build_city_rows(
                sources, run_overpass(city_query(sources), client), fetched_on
            )
            new_places: list[dict[str, object]] = []
            for source in sources:
                time.sleep(PAUSE_BETWEEN_QUERIES_S)
                elements = run_overpass(places_query(source.osm_boundary_relation, rules), client)
                if not elements:
                    raise OverpassError(
                        f"city {source.city_id}: Overpass returned no places; nothing was written. "
                        "The public server may be overloaded; try again later."
                    )
                rows = build_place_rows(
                    source.city_id,
                    currency_by_country[source.country_code],
                    elements,
                    rules,
                    fetched_on,
                    args.max_per_city,
                )
                counts = Counter(str(r["category"]) for r in rows)
                name = next(c["name"] for c in city_rows if c["city_id"] == source.city_id)
                print(f"{name}: {len(rows)} places from {len(elements)} OSM elements {dict(counts)}")
                new_places.extend(rows)
    except (OverpassError, httpx.HTTPError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    places_path = seed_dir / "places.csv"
    existing = read_csv(places_path) if places_path.exists() else []
    merged, dropped = merge_with_existing(new_places, existing)

    write_csv(seed_dir / "cities.csv", CITY_COLUMNS, city_rows)
    write_csv(seed_dir / "city_aliases.csv", ALIAS_COLUMNS, alias_rows)
    write_csv(places_path, PLACE_COLUMNS, merged)
    added_price_rows = write_price_template(seed_dir)

    free = sum(1 for r in merged if r.get("estimated_price_min") not in (None, ""))
    print(f"\nwrote {len(city_rows)} cities, {len(alias_rows)} aliases, {len(merged)} places")
    print(f"places with a price: {free}; without a price: {len(merged) - free} (fill these in)")
    if dropped:
        print(f"{dropped} places from the previous places.csv are no longer returned by OSM")
    print(f"price_estimates.csv: {added_price_rows} new template rows to fill in")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
