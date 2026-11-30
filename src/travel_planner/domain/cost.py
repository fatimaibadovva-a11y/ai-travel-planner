"""Cost line items and the cost breakdown of an itinerary.

Totals are computed here with ``Decimal`` arithmetic. The LLM never adds up money.
"""

from decimal import Decimal

from pydantic import Field, model_validator

from travel_planner.domain.common import (
    CostCategory,
    CurrencyCode,
    DomainModel,
    NonEmptyStr,
    PriceStatus,
)


class CostLineItem(DomainModel):
    """One expected expense, as a min / expected / max range in a single currency."""

    category: CostCategory
    description: NonEmptyStr
    amount_min: Decimal = Field(ge=0)
    amount_expected: Decimal = Field(ge=0)
    amount_max: Decimal = Field(ge=0)
    currency: CurrencyCode
    price_status: PriceStatus = PriceStatus.ESTIMATED
    source: NonEmptyStr
    day_number: int | None = Field(default=None, ge=1)
    """Day the cost belongs to, or ``None`` for trip-wide costs."""

    place_id: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _check_range(self) -> "CostLineItem":
        if not self.amount_min <= self.amount_expected <= self.amount_max:
            raise ValueError(
                "amounts must satisfy amount_min <= amount_expected <= amount_max, got "
                f"{self.amount_min} / {self.amount_expected} / {self.amount_max}"
            )
        return self


class CostBreakdown(DomainModel):
    """All cost line items of a plan, already converted to one currency (the budget currency)."""

    currency: CurrencyCode
    items: tuple[CostLineItem, ...] = ()

    @model_validator(mode="after")
    def _check_single_currency(self) -> "CostBreakdown":
        mismatched = sorted(
            {item.currency for item in self.items if item.currency != self.currency}
        )
        if mismatched:
            raise ValueError(
                f"all items must be in {self.currency}; convert these currencies first: "
                f"{', '.join(mismatched)}"
            )
        return self

    @property
    def total_min(self) -> Decimal:
        return sum((item.amount_min for item in self.items), Decimal(0))

    @property
    def total_expected(self) -> Decimal:
        return sum((item.amount_expected for item in self.items), Decimal(0))

    @property
    def total_max(self) -> Decimal:
        return sum((item.amount_max for item in self.items), Decimal(0))
