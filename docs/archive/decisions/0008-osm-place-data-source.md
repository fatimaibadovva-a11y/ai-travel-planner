# 0008 — Place data source: OpenStreetMap via Overpass, prices from the developer

- **Status:** Accepted (2026-11-30)
- **Decision ID:** D6

## Decision
- City centres (place nodes), boundary boxes (admin relations), alias spellings, place names, coordinates,
  opening hours and descriptions come from **OpenStreetMap** through the Overpass API
  (`scripts/fetch_osm.py`). Rows carry the source "OpenStreetMap contributors (ODbL)" and the fetch date.
- **Prices are never invented.** The only automatic price is `fee=no` → `0`, with source "OpenStreetMap fee=no".
  Every other place price, and all accommodation, meal and transport estimates (`price_estimates.json`), are filled
  in by the developer with a source and a date. `seed_db.py` skips and reports records without prices.
  OSM `charge` values are kept in a reference column but not parsed into prices.
- The import is **offline** (a developer tool). The agent never calls Overpass at runtime.

## Reliability of the import
- Endpoints come from `.env`: `OVERPASS_URL_PRIMARY`, then `OVERPASS_URL_FALLBACK` after retries fail.
- Retries with exponential backoff on timeouts, network errors, HTTP 429/5xx, non-JSON bodies, and HTTP 200 responses
  with a `remark` (Overpass reports overload and runtime errors this way, often with zero elements).
  A city with zero elements counts as a failure, never as "no places".
- Raw responses are cached per city in `data/raw/overpass/` (`data/raw/` is git-ignored), together with the query.
  A cached city is skipped unless `--force` is used or the query changed.
- Seed files are written to `<file>.tmp` and moved into place with `os.replace`, and only when **every** city
  succeeded. If any city fails, existing seed files are untouched and the script exits with code 1.
- Re-fetching keeps `place_id`s and developer-filled columns (prices, indoor/outdoor, duration).

## Consequences
- ODbL attribution must be shown in the UI (T7.1) and README (T7.2).
- The seed is reproducible from the cache. The JSON seed files in git are the reviewed, authoritative seed (ADR-0010).
