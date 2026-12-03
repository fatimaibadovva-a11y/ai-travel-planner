"""Repositories for place categories and places."""

import sqlite3
from collections.abc import Collection, Iterable
from decimal import Decimal

from travel_planner.db.repositories._convert import (
    date_to_text,
    decimal_to_text,
    text_to_date,
    text_to_decimal,
)
from travel_planner.domain import GeoPoint, IndoorOutdoor, Place

MAX_SEARCH_LIMIT = 100

_PLACE_COLUMNS = """
    place_id, city_id, name, name_az, category, lat, lon, indoor_outdoor,
    estimated_price_min, estimated_price_max, currency, estimated_visit_duration_min,
    opening_hours, description, osm_type, osm_id, source, last_updated
"""


class PlaceCategoryRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def add(self, category: str, description: str) -> None:
        self._conn.execute(
            "INSERT INTO place_categories (category, description) VALUES (?, ?)",
            (category, description),
        )

    def list_all(self) -> list[str]:
        rows = self._conn.execute("SELECT category FROM place_categories ORDER BY category")
        return [row[0] for row in rows]


class PlaceRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def add(self, place: Place) -> None:
        self._conn.execute(
            f"INSERT INTO places ({_PLACE_COLUMNS}) VALUES ({', '.join('?' * 18)})",  # noqa: S608
            (
                place.place_id,
                place.city_id,
                place.name,
                place.name_az,
                place.category,
                place.location.lat,
                place.location.lon,
                place.indoor_outdoor.value,
                decimal_to_text(place.estimated_price_min),
                decimal_to_text(place.estimated_price_max),
                place.currency,
                place.estimated_visit_duration_min,
                place.opening_hours,
                place.description,
                place.osm_type,
                place.osm_id,
                place.source,
                date_to_text(place.last_updated),
            ),
        )

    def get(self, place_id: int) -> Place | None:
        row = self._conn.execute(
            f"SELECT {_PLACE_COLUMNS} FROM places WHERE place_id = ?",  # noqa: S608
            (place_id,),
        ).fetchone()
        return None if row is None else _row_to_place(row)

    def get_many(self, place_ids: Iterable[int]) -> dict[int, Place]:
        """Return the places that exist, keyed by id. Missing ids are simply absent."""
        ids = sorted(set(place_ids))
        if not ids:
            return {}
        placeholders = ", ".join("?" for _ in ids)
        rows = self._conn.execute(
            f"SELECT {_PLACE_COLUMNS} FROM places WHERE place_id IN ({placeholders})",  # noqa: S608
            ids,
        ).fetchall()
        return {row["place_id"]: _row_to_place(row) for row in rows}

    def count_by_city(self) -> dict[int, dict[str, int]]:
        """``{city_id: {category: number of places}}`` for every city that has places."""
        rows = self._conn.execute(
            "SELECT city_id, category, count(*) AS n FROM places "
            "GROUP BY city_id, category ORDER BY city_id, category"
        )
        counts: dict[int, dict[str, int]] = {}
        for row in rows:
            counts.setdefault(row["city_id"], {})[row["category"]] = row["n"]
        return counts

    def search(
        self,
        city_id: int,
        *,
        limit: int,
        categories: Collection[str] = (),
        max_price: Decimal | None = None,
        currency: str | None = None,
        indoor_outdoor: Collection[IndoorOutdoor] = (),
        max_duration_min: int | None = None,
    ) -> list[Place]:
        """Places in a city matching all given filters, cheapest first (ties by place_id).

        ``max_price`` compares against ``estimated_price_max`` (the conservative end of the range)
        and requires ``currency``: only places priced in that currency are compared.
        Converting currencies is the job of the service layer, not the repository.
        """
        if not 1 <= limit <= MAX_SEARCH_LIMIT:
            raise ValueError(f"limit must be between 1 and {MAX_SEARCH_LIMIT}, got {limit}")
        if max_price is not None and currency is None:
            raise ValueError("max_price needs a currency")

        clauses = ["city_id = ?"]
        params: list[object] = [city_id]
        if categories:
            clauses.append(f"category IN ({', '.join('?' for _ in categories)})")
            params.extend(categories)
        if max_price is not None:
            clauses.append("currency = ? AND CAST(estimated_price_max AS REAL) <= CAST(? AS REAL)")
            params.extend([currency, decimal_to_text(max_price)])
        if indoor_outdoor:
            clauses.append(f"indoor_outdoor IN ({', '.join('?' for _ in indoor_outdoor)})")
            params.extend(value.value for value in indoor_outdoor)
        if max_duration_min is not None:
            clauses.append("estimated_visit_duration_min <= ?")
            params.append(max_duration_min)
        params.append(limit)

        # Only fixed clause text and "?" placeholders are joined; every value is a parameter.
        query = (
            f"SELECT {_PLACE_COLUMNS} FROM places WHERE {' AND '.join(clauses)} "  # noqa: S608
            "ORDER BY CAST(estimated_price_max AS REAL), place_id LIMIT ?"
        )
        return [_row_to_place(row) for row in self._conn.execute(query, params)]


def _row_to_place(row: sqlite3.Row) -> Place:
    return Place(
        place_id=row["place_id"],
        city_id=row["city_id"],
        name=row["name"],
        name_az=row["name_az"],
        category=row["category"],
        location=GeoPoint(lat=row["lat"], lon=row["lon"]),
        indoor_outdoor=row["indoor_outdoor"],
        estimated_price_min=text_to_decimal(row["estimated_price_min"]),
        estimated_price_max=text_to_decimal(row["estimated_price_max"]),
        currency=row["currency"],
        estimated_visit_duration_min=row["estimated_visit_duration_min"],
        opening_hours=row["opening_hours"],
        description=row["description"],
        osm_type=row["osm_type"],
        osm_id=row["osm_id"],
        source=row["source"],
        last_updated=text_to_date(row["last_updated"]),
    )
