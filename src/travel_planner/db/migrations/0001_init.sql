-- 0001_init.sql — initial schema for the AI Travel Planner.
--
-- Conventions (ADR-0006):
--   * STRICT tables: SQLite enforces column types.
--   * Money and exchange rates are TEXT decimal strings (e.g. '12.50'), parsed to Decimal in Python.
--     Format check: digits with at most one dot, no sign. PostgreSQL target type: NUMERIC.
--   * Dates are TEXT 'YYYY-MM-DD' (checked with date(x) IS x), times 'HH:MM:SS',
--     timestamps ISO 8601 UTC 'YYYY-MM-DDTHH:MM:SSZ'.
--   * Booleans are INTEGER 0/1.
--   * Codes: ISO 3166-1 alpha-2 (country), ISO 4217 (currency), IANA timezone names.
--   * Every row of reference data carries `source` and `last_updated`.
--   * Foreign keys require `PRAGMA foreign_keys = ON` per connection (done in db/connection.py).

-- ---------------------------------------------------------------------------------------------
-- Migration bookkeeping
-- ---------------------------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS schema_migrations (
    version     INTEGER PRIMARY KEY CHECK (version >= 1),
    name        TEXT    NOT NULL,
    applied_at  TEXT    NOT NULL
) STRICT;

-- ---------------------------------------------------------------------------------------------
-- Reference data: currencies, countries, cities, categories
-- ---------------------------------------------------------------------------------------------

CREATE TABLE currencies (
    code        TEXT    PRIMARY KEY CHECK (length(code) = 3 AND code GLOB '[A-Z][A-Z][A-Z]'),
    name        TEXT    NOT NULL CHECK (length(trim(name)) > 0),
    minor_unit  INTEGER NOT NULL CHECK (minor_unit BETWEEN 0 AND 4)   -- decimal places, e.g. AZN = 2
) STRICT;

CREATE TABLE countries (
    code              TEXT PRIMARY KEY CHECK (length(code) = 2 AND code GLOB '[A-Z][A-Z]'),
    name              TEXT NOT NULL CHECK (length(trim(name)) > 0),
    default_currency  TEXT NOT NULL REFERENCES currencies (code)
) STRICT;

CREATE TABLE cities (
    city_id       INTEGER PRIMARY KEY,
    country_code  TEXT    NOT NULL REFERENCES countries (code),
    name          TEXT    NOT NULL CHECK (length(trim(name)) > 0),      -- canonical English name
    lat           REAL    NOT NULL CHECK (lat BETWEEN -90 AND 90),
    lon           REAL    NOT NULL CHECK (lon BETWEEN -180 AND 180),
    timezone      TEXT    NOT NULL CHECK (length(trim(timezone)) > 0),  -- IANA, validated in Python
    bbox_min_lat  REAL    NOT NULL CHECK (bbox_min_lat BETWEEN -90 AND 90),
    bbox_max_lat  REAL    NOT NULL CHECK (bbox_max_lat BETWEEN -90 AND 90),
    bbox_min_lon  REAL    NOT NULL CHECK (bbox_min_lon BETWEEN -180 AND 180),
    bbox_max_lon  REAL    NOT NULL CHECK (bbox_max_lon BETWEEN -180 AND 180),
    source        TEXT    NOT NULL CHECK (length(trim(source)) > 0),
    last_updated  TEXT    NOT NULL CHECK (date(last_updated) IS last_updated),
    UNIQUE (country_code, name),
    CHECK (bbox_min_lat < bbox_max_lat AND bbox_min_lon < bbox_max_lon),
    CHECK (lat BETWEEN bbox_min_lat AND bbox_max_lat AND lon BETWEEN bbox_min_lon AND bbox_max_lon)
) STRICT;

-- Alternative spellings users may type: 'Bakı', 'Baki', 'Баку'. Stored normalised (lowercase, trimmed).
CREATE TABLE city_aliases (
    alias     TEXT    NOT NULL CHECK (length(alias) > 0 AND alias = lower(trim(alias))),
    city_id   INTEGER NOT NULL REFERENCES cities (city_id) ON DELETE CASCADE,
    language  TEXT    CHECK (language IS NULL OR (length(language) = 2 AND language GLOB '[a-z][a-z]')),
    PRIMARY KEY (alias, city_id)
) STRICT;

CREATE TABLE place_categories (
    category     TEXT PRIMARY KEY CHECK (length(category) > 0 AND category NOT GLOB '*[^a-z_]*'),
    description  TEXT NOT NULL CHECK (length(trim(description)) > 0)
) STRICT;

-- ---------------------------------------------------------------------------------------------
-- Places and price estimates
-- ---------------------------------------------------------------------------------------------

CREATE TABLE places (
    place_id                      INTEGER PRIMARY KEY,
    city_id                       INTEGER NOT NULL REFERENCES cities (city_id),
    name                          TEXT    NOT NULL CHECK (length(trim(name)) > 0),
    category                      TEXT    NOT NULL REFERENCES place_categories (category),
    lat                           REAL    NOT NULL CHECK (lat BETWEEN -90 AND 90),
    lon                           REAL    NOT NULL CHECK (lon BETWEEN -180 AND 180),
    indoor_outdoor                TEXT    NOT NULL CHECK (indoor_outdoor IN ('indoor', 'outdoor', 'mixed')),
    estimated_price_min           TEXT    NOT NULL CHECK (
        estimated_price_min GLOB '[0-9]*' AND estimated_price_min NOT GLOB '*[^0-9.]*'
        AND estimated_price_min NOT GLOB '*.*.*' AND estimated_price_min NOT GLOB '*.'),
    estimated_price_max           TEXT    NOT NULL CHECK (
        estimated_price_max GLOB '[0-9]*' AND estimated_price_max NOT GLOB '*[^0-9.]*'
        AND estimated_price_max NOT GLOB '*.*.*' AND estimated_price_max NOT GLOB '*.'),
    currency                      TEXT    NOT NULL REFERENCES currencies (code),
    estimated_visit_duration_min  INTEGER NOT NULL CHECK (estimated_visit_duration_min BETWEEN 1 AND 1440),
    opening_hours                 TEXT    CHECK (opening_hours IS NULL OR length(opening_hours) <= 500),
    description                   TEXT    CHECK (description IS NULL OR length(description) <= 2000),
    osm_type                      TEXT    CHECK (osm_type IS NULL OR osm_type IN ('node', 'way', 'relation')),
    osm_id                        INTEGER CHECK (osm_id IS NULL OR osm_id > 0),
    source                        TEXT    NOT NULL CHECK (length(trim(source)) > 0),
    last_updated                  TEXT    NOT NULL CHECK (date(last_updated) IS last_updated),
    UNIQUE (osm_type, osm_id),
    CHECK ((osm_type IS NULL) = (osm_id IS NULL)),
    CHECK (CAST(estimated_price_min AS REAL) <= CAST(estimated_price_max AS REAL))
) STRICT;

CREATE INDEX idx_places_city_category ON places (city_id, category);

-- Typical prices per city and tier. Intercity transport is priced per km and multiplied by the
-- road distance from the routing provider (deterministic).
CREATE TABLE price_estimates (
    price_id         INTEGER PRIMARY KEY,
    city_id          INTEGER NOT NULL REFERENCES cities (city_id),
    kind             TEXT    NOT NULL CHECK (kind IN ('accommodation', 'meal', 'local_transport', 'intercity_transport')),
    tier             TEXT    NOT NULL CHECK (tier IN ('budget', 'mid_range', 'upscale')),
    unit             TEXT    NOT NULL CHECK (unit IN ('per_night', 'per_meal', 'per_ride', 'per_km')),
    amount_min       TEXT    NOT NULL CHECK (
        amount_min GLOB '[0-9]*' AND amount_min NOT GLOB '*[^0-9.]*'
        AND amount_min NOT GLOB '*.*.*' AND amount_min NOT GLOB '*.'),
    amount_expected  TEXT    NOT NULL CHECK (
        amount_expected GLOB '[0-9]*' AND amount_expected NOT GLOB '*[^0-9.]*'
        AND amount_expected NOT GLOB '*.*.*' AND amount_expected NOT GLOB '*.'),
    amount_max       TEXT    NOT NULL CHECK (
        amount_max GLOB '[0-9]*' AND amount_max NOT GLOB '*[^0-9.]*'
        AND amount_max NOT GLOB '*.*.*' AND amount_max NOT GLOB '*.'),
    currency         TEXT    NOT NULL REFERENCES currencies (code),
    source           TEXT    NOT NULL CHECK (length(trim(source)) > 0),
    last_updated     TEXT    NOT NULL CHECK (date(last_updated) IS last_updated),
    UNIQUE (city_id, kind, tier, unit),
    CHECK (CAST(amount_min AS REAL) <= CAST(amount_expected AS REAL)
           AND CAST(amount_expected AS REAL) <= CAST(amount_max AS REAL)),
    CHECK ((kind = 'accommodation' AND unit = 'per_night')
        OR (kind = 'meal' AND unit = 'per_meal')
        OR (kind = 'local_transport' AND unit IN ('per_ride', 'per_km'))
        OR (kind = 'intercity_transport' AND unit = 'per_km'))
) STRICT;

-- ---------------------------------------------------------------------------------------------
-- Trips and itineraries
-- ---------------------------------------------------------------------------------------------

CREATE TABLE trips (
    trip_id          TEXT PRIMARY KEY CHECK (length(trip_id) > 0),
    thread_id        TEXT NOT NULL UNIQUE CHECK (length(thread_id) > 0),
    request_json     TEXT NOT NULL CHECK (json_valid(request_json)),   -- serialised TripRequest
    language         TEXT NOT NULL CHECK (length(language) = 2 AND language GLOB '[a-z][a-z]'),
    budget_amount    TEXT NOT NULL CHECK (
        budget_amount GLOB '[0-9]*' AND budget_amount NOT GLOB '*[^0-9.]*'
        AND budget_amount NOT GLOB '*.*.*' AND budget_amount NOT GLOB '*.'
        AND CAST(budget_amount AS REAL) > 0),
    budget_currency  TEXT NOT NULL REFERENCES currencies (code),
    status           TEXT NOT NULL CHECK (status IN ('draft', 'planned', 'infeasible')),
    cost_json        TEXT CHECK (cost_json IS NULL OR json_valid(cost_json)),        -- CostBreakdown
    validation_json  TEXT CHECK (validation_json IS NULL OR json_valid(validation_json)),
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    CHECK (updated_at >= created_at)
) STRICT;

CREATE TABLE itinerary_days (
    trip_id     TEXT    NOT NULL REFERENCES trips (trip_id) ON DELETE CASCADE,
    day_number  INTEGER NOT NULL CHECK (day_number >= 1),
    date        TEXT    NOT NULL CHECK (date(date) IS date),
    city_id     INTEGER NOT NULL REFERENCES cities (city_id),
    PRIMARY KEY (trip_id, day_number),
    UNIQUE (trip_id, date)
) STRICT;

CREATE TABLE itinerary_items (
    item_id            INTEGER PRIMARY KEY,
    trip_id            TEXT    NOT NULL,
    day_number         INTEGER NOT NULL,
    position           INTEGER NOT NULL CHECK (position >= 0),
    kind               TEXT    NOT NULL CHECK (kind IN ('activity', 'meal', 'transit', 'free_time')),
    title              TEXT    NOT NULL CHECK (length(trim(title)) > 0),
    place_id           INTEGER REFERENCES places (place_id),
    start_time         TEXT    NOT NULL CHECK (time(start_time) IS start_time),
    end_time           TEXT    NOT NULL CHECK (time(end_time) IS end_time),
    notes              TEXT    CHECK (notes IS NULL OR length(notes) <= 1000),
    -- Route leg from the previous item (all NULL when there is none).
    route_distance_m   REAL    CHECK (route_distance_m IS NULL OR route_distance_m >= 0),
    route_duration_s   REAL    CHECK (route_duration_s IS NULL OR route_duration_s >= 0),
    route_profile      TEXT    CHECK (route_profile IS NULL OR route_profile IN ('driving', 'walking', 'cycling')),
    route_source       TEXT,
    FOREIGN KEY (trip_id, day_number) REFERENCES itinerary_days (trip_id, day_number) ON DELETE CASCADE,
    UNIQUE (trip_id, day_number, position),
    CHECK (end_time > start_time),
    CHECK (kind <> 'activity' OR place_id IS NOT NULL),
    CHECK ((route_distance_m IS NULL) = (route_duration_s IS NULL)
       AND (route_distance_m IS NULL) = (route_profile IS NULL)
       AND (route_distance_m IS NULL) = (route_source IS NULL))
) STRICT;

-- ---------------------------------------------------------------------------------------------
-- Provider caches
-- ---------------------------------------------------------------------------------------------

-- Coordinates are rounded in Python (5 decimals, about 1 m) before lookup and insert.
CREATE TABLE routes_cache (
    profile     TEXT NOT NULL CHECK (profile IN ('driving', 'walking', 'cycling')),
    origin_lat  REAL NOT NULL CHECK (origin_lat BETWEEN -90 AND 90),
    origin_lon  REAL NOT NULL CHECK (origin_lon BETWEEN -180 AND 180),
    dest_lat    REAL NOT NULL CHECK (dest_lat BETWEEN -90 AND 90),
    dest_lon    REAL NOT NULL CHECK (dest_lon BETWEEN -180 AND 180),
    distance_m  REAL NOT NULL CHECK (distance_m >= 0),
    duration_s  REAL NOT NULL CHECK (duration_s >= 0),
    source      TEXT NOT NULL CHECK (length(trim(source)) > 0),
    fetched_at  TEXT NOT NULL,
    PRIMARY KEY (profile, origin_lat, origin_lon, dest_lat, dest_lon)
) STRICT;

-- History is kept on purpose: comparing snapshots detects changed forecasts (weather replan).
CREATE TABLE weather_snapshots (
    snapshot_id                    INTEGER PRIMARY KEY,
    city_id                        INTEGER NOT NULL REFERENCES cities (city_id),
    forecast_date                  TEXT    NOT NULL CHECK (date(forecast_date) IS forecast_date),
    temp_max_c                     REAL    NOT NULL,
    temp_min_c                     REAL    NOT NULL,
    precipitation_probability_pct  INTEGER CHECK (precipitation_probability_pct IS NULL
                                                  OR precipitation_probability_pct BETWEEN 0 AND 100),
    precipitation_sum_mm           REAL    NOT NULL CHECK (precipitation_sum_mm >= 0),
    weather_code                   INTEGER NOT NULL CHECK (weather_code BETWEEN 0 AND 99),
    source                         TEXT    NOT NULL CHECK (length(trim(source)) > 0),
    fetched_at                     TEXT    NOT NULL,
    UNIQUE (city_id, forecast_date, fetched_at),
    CHECK (temp_min_c <= temp_max_c)
) STRICT;

CREATE INDEX idx_weather_city_date ON weather_snapshots (city_id, forecast_date);

CREATE TABLE fx_rates (
    base_currency   TEXT NOT NULL REFERENCES currencies (code),
    quote_currency  TEXT NOT NULL REFERENCES currencies (code),
    rate            TEXT NOT NULL CHECK (
        rate GLOB '[0-9]*' AND rate NOT GLOB '*[^0-9.]*'
        AND rate NOT GLOB '*.*.*' AND rate NOT GLOB '*.'
        AND CAST(rate AS REAL) > 0),
    source          TEXT NOT NULL CHECK (length(trim(source)) > 0),
    rate_timestamp  TEXT NOT NULL,   -- when the provider says the rate is valid
    fetched_at      TEXT NOT NULL,   -- when we fetched it
    PRIMARY KEY (base_currency, quote_currency, source, rate_timestamp),
    CHECK (base_currency <> quote_currency)
) STRICT;
