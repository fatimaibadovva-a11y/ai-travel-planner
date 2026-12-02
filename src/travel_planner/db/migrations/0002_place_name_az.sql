-- 0002_place_name_az.sql — Azerbaijani display name for places.
-- `name` stays the English name; `name_az` is shown for Azerbaijani requests (taken from OSM name:az,
-- else the local OSM name). NULL means "use name".
ALTER TABLE places ADD COLUMN name_az TEXT CHECK (name_az IS NULL OR length(trim(name_az)) > 0);
