# 0006 — SQLite schema conventions

- **Status:** Accepted (2026-11-30)
- **Applies to:** `src/travel_planner/db/migrations/*.sql`

## Context
SQLite is the MVP database. The schema must reject bad data at the database level, keep money exact,
and be easy to move to PostgreSQL later (NFR-19).

## Decision
- **STRICT tables.** SQLite enforces declared column types. A lossless conversion is still accepted,
  e.g. integer `5` into a `TEXT` column becomes `'5'`.
- **Money and exchange rates are `TEXT` decimal strings** (`'12.50'`), checked with `GLOB` patterns (digits and at most
  one dot, no sign) and parsed to `Decimal` in repositories. `REAL` would be binary floating point.
  Range checks (`min <= max`) use `CAST(... AS REAL)`, which is precise enough for comparisons.
  → PostgreSQL: `NUMERIC`.
- **Dates** are `TEXT 'YYYY-MM-DD'`, checked with `date(x) IS x` (this also rejects impossible dates such as `2026-02-30`).
  **Times** are `'HH:MM:SS'` (`time(x) IS x`). **Timestamps** are ISO 8601 UTC text. → PostgreSQL: `DATE`, `TIME`, `TIMESTAMPTZ`.
- **Booleans** are `INTEGER` 0/1. **Codes** follow ISO 3166-1 alpha-2, ISO 4217 and IANA. Code format is checked in SQL,
  and IANA timezone names are checked in Python.
- **Reference data rows carry `source` and `last_updated`.**
- **`city_aliases`** (not in the original plan) maps normalised alternative spellings (`bakı`, `baki`) to cities, so
  Azerbaijani and English input resolve to the same city.
- **Cities have a bounding box.** The centre must be inside it. Seed checks (T2.4) verify that places are inside it too.
- **`price_estimates.unit`** ties each price to a unit (`per_night`, `per_meal`, `per_ride`, `per_km`). Intercity transport
  is `per_km` and is multiplied by the routing provider's road distance.
- **Caches:** `routes_cache` keys on profile + coordinates rounded to 5 decimals (in Python). `weather_snapshots` keeps
  history so changed forecasts can be detected. `fx_rates` stores `rate_timestamp` and `fetched_at` separately.
- Foreign keys are enforced by `PRAGMA foreign_keys = ON` on every connection (T2.2).

## Consequences
- Repositories must convert between `Decimal` and `TEXT`, and between `date`/`time` and `TEXT`.
- Places referenced by an itinerary cannot be deleted (no cascade). Trips cascade to their days and items.
