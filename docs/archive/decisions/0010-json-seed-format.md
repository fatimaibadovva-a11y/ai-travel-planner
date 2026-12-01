# 0010 — Seed data format: JSON with Pydantic validation

- **Status:** Accepted (2026-11-30)
- **Decision ID:** D8
- **Decided by:** developer

## Context
The first seed implementation used CSV. CSV is flat: aliases need a separate file, multi-value fields need ad-hoc
syntax (`a=b|c=d`), and "no price yet" is hard to tell apart from `0`. Nothing checks types until load time.

## Decision
- **Raw provider responses** (Overpass) are stored in `data/raw/` (git-ignored, used as a cache).
- **Curated seed data** is stored in `data/seed/*.json`:
  `currencies`, `countries`, `categories`, `city_sources` (hand-edited inputs), and `cities` (with nested aliases),
  `places` and `price_estimates` (generated, then completed by the developer).
- Formatting: UTF-8, `ensure_ascii=False` (so `Şəki` stays readable), `indent=2`, a trailing newline.
  Each file is a JSON array in **stable id order**: cities by `city_id`, places by `place_id`, price estimates by
  `(city_id, kind, tier, unit)`. Categories keep file order, because that order is the classification priority.
- Money is a JSON **string** (`"12.50"`) so it parses to an exact `Decimal`. A missing value is `null`, never `0`.
- Every file is described by a Pydantic model in `travel_planner.db.seed_schema` (`extra="forbid"`).
  `scripts/seed_db.py` validates **all** files before writing anything. Errors name the file, the record index and the field,
  e.g. `places.json[12].location.lat: ...`. Records that are valid but have no price yet are skipped and reported.
- Files are written atomically (`<file>.tmp` + `os.replace`).

## Consequences
- Supersedes the CSV seed files from the first T2.3 draft (never committed).
- Stable ordering and indentation keep git diffs small and reviewable when prices are filled in.
