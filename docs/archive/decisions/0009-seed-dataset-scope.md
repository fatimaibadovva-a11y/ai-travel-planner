# 0009 — Seed dataset scope

- **Status:** Accepted (2026-11-30)
- **Decision ID:** D5

## Decision
- 2 countries: Azerbaijan (AZ, AZN) and Georgia (GE, GEL).
- 4 cities: Baku, Sheki, Gabala (AZ) and Tbilisi (GE). Tbilisi adds a second currency, so currency conversion
  and multi-country trips are exercised with real data.
- Up to 25 places per city (`MAX_PLACES_PER_CITY`), selected round-robin across categories so that each city
  gets a balanced mix.
- 10 place categories (`data/seed/categories.json`). Each category has an `indoor_outdoor` value and a default visit
  duration. These two values are **project assumptions**, not data. They are listed in the seed file so the developer can
  review and override them per place.
- No Wikidata filter on the dataset as a whole, because it would skew small cities like Sheki and Gabala.
  Places with a Wikidata/Wikipedia link are only **ordered first**.
  Exception: places of worship are kept only when they have such a link, because otherwise every neighbourhood
  mosque or church would be listed.

## Gabala boundary
OSM has no separate boundary for the town of Gabala. The Qabala District boundary (relation 3764572) is used.
This also matches tourism: the main sights (waterfalls, mountain resort) are outside the town.

## Consequences
- The MVP only plans trips to these four cities. Other cities return an actionable "not found".
- Adding a city means adding one entry to `city_sources.json` and re-running the import. No code change is needed.
