"""Repository for cities and their alternative spellings (aliases)."""

import sqlite3
from collections.abc import Iterable

from travel_planner.db.repositories._convert import date_to_text, text_to_date
from travel_planner.domain import BoundingBox, City, GeoPoint, normalize_name

_CITY_COLUMNS = """
    c.city_id, c.country_code, c.name, c.name_az, c.lat, c.lon, c.timezone,
    c.bbox_min_lat, c.bbox_max_lat, c.bbox_min_lon, c.bbox_max_lon,
    c.source, c.last_updated
"""


class CityRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def add(self, city: City, aliases: Iterable[tuple[str, str | None]] = ()) -> None:
        """Insert a city and its aliases ``(spelling, language)``.

        The canonical name is always stored as an alias too, so every lookup goes through one table.
        """
        self._conn.execute(
            """
            INSERT INTO cities (city_id, country_code, name, name_az, lat, lon, timezone,
                                bbox_min_lat, bbox_max_lat, bbox_min_lon, bbox_max_lon,
                                source, last_updated)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                city.city_id,
                city.country_code,
                city.name,
                city.name_az,
                city.location.lat,
                city.location.lon,
                city.timezone,
                city.bbox.min_lat,
                city.bbox.max_lat,
                city.bbox.min_lon,
                city.bbox.max_lon,
                city.source,
                date_to_text(city.last_updated),
            ),
        )
        unique_aliases = {normalize_name(city.name): None}
        for spelling, language in aliases:
            unique_aliases.setdefault(normalize_name(spelling), language)
        self._conn.executemany(
            "INSERT INTO city_aliases (alias, city_id, language) VALUES (?, ?, ?)",
            [(alias, city.city_id, language) for alias, language in unique_aliases.items()],
        )

    def get(self, city_id: int) -> City | None:
        row = self._conn.execute(
            f"SELECT {_CITY_COLUMNS} FROM cities c WHERE c.city_id = ?",  # noqa: S608 constant columns
            (city_id,),
        ).fetchone()
        return None if row is None else _row_to_city(row)

    def find_by_name(self, name: str, country_code: str | None = None) -> list[City]:
        """Find cities by any known spelling, e.g. ``"Bakı"``, ``"baki"`` or ``"Baku"``.

        Returns every match (the same name can exist in several countries), ordered by city_id.
        An empty list means "not found"; the caller turns it into an actionable message.
        """
        rows = self._conn.execute(
            f"""
            SELECT DISTINCT {_CITY_COLUMNS}
            FROM cities c
            JOIN city_aliases a ON a.city_id = c.city_id
            WHERE a.alias = ? AND (? IS NULL OR c.country_code = ?)
            ORDER BY c.city_id
            """,  # noqa: S608 constant columns
            (normalize_name(name), country_code, country_code),
        ).fetchall()
        return [_row_to_city(row) for row in rows]

    def list_all(self) -> list[City]:
        rows = self._conn.execute(
            f"SELECT {_CITY_COLUMNS} FROM cities c ORDER BY c.country_code, c.name"  # noqa: S608
        ).fetchall()
        return [_row_to_city(row) for row in rows]

    def list_with_places(self) -> list[City]:
        """Cities that have at least one place, so a trip can be planned there."""
        rows = self._conn.execute(
            f"""
            SELECT {_CITY_COLUMNS} FROM cities c
            WHERE EXISTS (SELECT 1 FROM places p WHERE p.city_id = c.city_id)
            ORDER BY c.name
            """  # noqa: S608 constant columns
        ).fetchall()
        return [_row_to_city(row) for row in rows]


def _row_to_city(row: sqlite3.Row) -> City:
    return City(
        city_id=row["city_id"],
        country_code=row["country_code"],
        name=row["name"],
        name_az=row["name_az"],
        location=GeoPoint(lat=row["lat"], lon=row["lon"]),
        timezone=row["timezone"],
        bbox=BoundingBox(
            min_lat=row["bbox_min_lat"],
            max_lat=row["bbox_max_lat"],
            min_lon=row["bbox_min_lon"],
            max_lon=row["bbox_max_lon"],
        ),
        source=row["source"],
        last_updated=text_to_date(row["last_updated"]),
    )
