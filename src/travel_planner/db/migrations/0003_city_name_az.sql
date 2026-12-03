-- Azerbaijani city name, shown when the request is in Azerbaijani. NULL means: use cities.name.
ALTER TABLE cities ADD COLUMN name_az TEXT CHECK (name_az IS NULL OR length(trim(name_az)) > 0);
