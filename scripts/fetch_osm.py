"""Fetch cities and places from OpenStreetMap into data/seed/*.csv.

Inputs (edited by hand): data/seed/city_sources.csv, categories.csv, countries.csv
Outputs: cities.csv, city_aliases.csv, places.csv (developer columns kept),
         price_estimates.csv (template)
Raw Overpass responses are cached in data/raw/overpass/<city>.json (git-ignored).

Safety: the CSV files are replaced only when every city was fetched successfully. If any city
fails, the existing CSVs are left untouched and the script exits with code 1. Successful cities
stay cached, so the next run only fetches the ones that failed.

Usage:
    python scripts/fetch_osm.py            # use cached responses where available
    python scripts/fetch_osm.py --force    # ignore the cache and fetch everything again
"""

import argparse
import sys
import time
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import httpx

from travel_planner.config import load_settings
from travel_planner.db.osm_import import (
    ALIAS_COLUMNS,
    CITY_COLUMNS,
    HTTP_TIMEOUT_S,
    MAX_PLACES_PER_CITY,
    PLACE_COLUMNS,
    USER_AGENT,
    OverpassError,
    OverpassResult,
    build_city_rows,
    build_place_rows,
    city_query,
    city_slug,
    load_category_rules,
    load_city_sources,
    merge_with_existing,
    places_query,
    read_cache,
    read_csv,
    run_overpass,
    write_cache,
    write_csv,
)
from travel_planner.db.seed import write_price_template

PAUSE_BETWEEN_QUERIES_S = 2.0  # be polite to the shared public Overpass servers


def fetch(
    label: str,
    query: str,
    cache_path: Path,
    client: httpx.Client,
    endpoints: Sequence[str],
    force: bool,
    backoff_s: float,
    pause_s: float,
) -> OverpassResult:
    """Return the cached response, or fetch it and cache it straight away."""
    cached = None if force else read_cache(cache_path, query)
    if cached is not None:
        log(label, cached, cache="hit")
        return cached
    stale = cache_path.exists() and not force
    result = run_overpass(query, client, endpoints, backoff_s=backoff_s)
    write_cache(cache_path, query, result, datetime.now(UTC).isoformat(timespec="seconds"))
    log(label, result, cache="stale (query changed)" if stale else "miss")
    time.sleep(pause_s)
    return result


def log(label: str, result: OverpassResult, cache: str) -> None:
    print(
        f"[fetch] {label:<10} elements={len(result.elements):<5} attempts={result.attempts} "
        f"duration={result.duration_s:.1f}s cache={cache} endpoint={result.endpoint}",
        flush=True,
    )


def main(
    argv: list[str] | None = None,
    transport: httpx.BaseTransport | None = None,
    backoff_s: float = 5.0,
    pause_s: float = PAUSE_BETWEEN_QUERIES_S,
) -> int:
    parser = argparse.ArgumentParser(description="Fetch seed data from OpenStreetMap.")
    parser.add_argument("--seed-dir", type=Path, default=Path("data/seed"))
    parser.add_argument("--cache-dir", type=Path, default=Path("data/raw/overpass"))
    parser.add_argument("--max-per-city", type=int, default=MAX_PLACES_PER_CITY)
    parser.add_argument("--force", action="store_true", help="ignore cached responses")
    args = parser.parse_args(argv)
    seed_dir: Path = args.seed_dir
    cache_dir: Path = args.cache_dir

    endpoints = load_settings().overpass_endpoints
    fetched_on = datetime.now(UTC).date().isoformat()
    sources = load_city_sources(seed_dir / "city_sources.csv")
    rules = load_category_rules(seed_dir / "categories.csv")
    currency_by_country = {
        r["code"]: r["default_currency"] for r in read_csv(seed_dir / "countries.csv")
    }
    print(f"[fetch] endpoints: {', '.join(endpoints)}", flush=True)

    failures: list[str] = []
    city_rows: list[dict[str, object]] = []
    alias_rows: list[dict[str, object]] = []
    new_places: list[dict[str, object]] = []
    summary: list[str] = []

    with httpx.Client(
        headers={"User-Agent": USER_AGENT}, timeout=HTTP_TIMEOUT_S, transport=transport
    ) as client:
        try:
            cities_result = fetch(
                "cities", city_query(sources), cache_dir / "_cities.json",
                client, endpoints, args.force, backoff_s, pause_s,
            )  # fmt: skip
            city_rows, alias_rows = build_city_rows(sources, cities_result.elements, fetched_on)
        except OverpassError as exc:
            print(f"error: cities: {exc}", file=sys.stderr)
            print("No CSV file was changed.", file=sys.stderr)
            return 1

        names = {int(c["city_id"]): str(c["name"]) for c in city_rows}  # type: ignore[call-overload]
        for source in sources:
            name = names[source.city_id]
            query = places_query(source.osm_boundary_relation, rules)
            try:
                result = fetch(
                    name, query, cache_dir / f"{city_slug(name)}.json",
                    client, endpoints, args.force, backoff_s, pause_s,
                )  # fmt: skip
                if not result.elements:
                    raise OverpassError("Overpass returned no places for this area")
            except OverpassError as exc:
                failures.append(f"{name}: {exc}")
                continue
            rows = build_place_rows(
                source.city_id,
                currency_by_country[source.country_code],
                result.elements,
                rules,
                fetched_on,
                args.max_per_city,
            )
            new_places.extend(rows)
            counts = dict(Counter(str(r["category"]) for r in rows))
            source_label = "cache" if result.from_cache else result.endpoint
            summary.append(
                f"  {name:<10} elements={len(result.elements):<5} places={len(rows):<3} "
                f"duration={result.duration_s:.1f}s source={source_label} {counts}"
            )

    if failures:
        print("\nerror: some cities could not be fetched:", file=sys.stderr)
        for failure in failures:
            print(f"  {failure}", file=sys.stderr)
        print(
            "No CSV file was changed. Successful cities are cached; run again to retry the rest.",
            file=sys.stderr,
        )
        return 1

    places_path = seed_dir / "places.csv"
    existing = read_csv(places_path) if places_path.exists() else []
    merged, dropped = merge_with_existing(new_places, existing)

    # Every city succeeded: replace the CSVs (each write goes through <file>.tmp + os.replace).
    write_csv(seed_dir / "cities.csv", CITY_COLUMNS, city_rows)
    write_csv(seed_dir / "city_aliases.csv", ALIAS_COLUMNS, alias_rows)
    write_csv(places_path, PLACE_COLUMNS, merged)
    added_price_rows = write_price_template(seed_dir)

    priced = sum(1 for r in merged if r.get("estimated_price_min") not in (None, ""))
    print("\n[fetch] per city:")
    print("\n".join(summary))
    print(f"\nwrote {len(city_rows)} cities, {len(alias_rows)} aliases, {len(merged)} places")
    print(f"places with a price: {priced}; without a price: {len(merged) - priced} (fill these in)")
    if dropped:
        print(f"{dropped} places from the previous places.csv are no longer returned by OSM")
    print(f"price_estimates.csv: {added_price_rows} new template rows to fill in")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
