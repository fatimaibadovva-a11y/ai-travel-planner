"""Repository for typical price estimates per city."""

import sqlite3

from travel_planner.db.repositories._convert import (
    date_to_text,
    decimal_to_text,
    text_to_date,
    text_to_decimal,
)
from travel_planner.domain import PriceEstimate, PriceKind, PriceTier, PriceUnit

_COLUMNS = """
    city_id, kind, tier, unit, amount_min, amount_expected, amount_max,
    currency, source, last_updated
"""


class PriceEstimateRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def add(self, estimate: PriceEstimate) -> None:
        self._conn.execute(
            f"INSERT INTO price_estimates ({_COLUMNS}) VALUES ({', '.join('?' * 10)})",  # noqa: S608
            (
                estimate.city_id,
                estimate.kind.value,
                estimate.tier.value,
                estimate.unit.value,
                decimal_to_text(estimate.amount_min),
                decimal_to_text(estimate.amount_expected),
                decimal_to_text(estimate.amount_max),
                estimate.currency,
                estimate.source,
                date_to_text(estimate.last_updated),
            ),
        )

    def get(
        self, city_id: int, kind: PriceKind, tier: PriceTier, unit: PriceUnit
    ) -> PriceEstimate | None:
        row = self._conn.execute(
            f"""
            SELECT {_COLUMNS} FROM price_estimates
            WHERE city_id = ? AND kind = ? AND tier = ? AND unit = ?
            """,  # noqa: S608
            (city_id, kind.value, tier.value, unit.value),
        ).fetchone()
        return None if row is None else _row_to_estimate(row)

    def list_for_city(self, city_id: int) -> list[PriceEstimate]:
        rows = self._conn.execute(
            f"SELECT {_COLUMNS} FROM price_estimates WHERE city_id = ? "  # noqa: S608
            "ORDER BY kind, tier, unit",
            (city_id,),
        )
        return [_row_to_estimate(row) for row in rows]


def _row_to_estimate(row: sqlite3.Row) -> PriceEstimate:
    return PriceEstimate(
        city_id=row["city_id"],
        kind=row["kind"],
        tier=row["tier"],
        unit=row["unit"],
        amount_min=text_to_decimal(row["amount_min"]),
        amount_expected=text_to_decimal(row["amount_expected"]),
        amount_max=text_to_decimal(row["amount_max"]),
        currency=row["currency"],
        source=row["source"],
        last_updated=text_to_date(row["last_updated"]),
    )
