"""Conversions between Python values and the TEXT storage formats of ADR-0006."""

from datetime import date
from decimal import Decimal


def decimal_to_text(value: Decimal) -> str:
    """``Decimal('12.50')`` → ``'12.50'``. Fixed-point, never exponent form like ``1E+1``."""
    return format(value, "f")


def text_to_decimal(value: str) -> Decimal:
    return Decimal(value)


def date_to_text(value: date) -> str:
    return value.isoformat()


def text_to_date(value: str) -> date:
    return date.fromisoformat(value)
