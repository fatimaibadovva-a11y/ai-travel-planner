"""Graph state. Values are plain JSON-ready data (dicts, lists, str) so the checkpointer can
store them; nodes convert them to Pydantic models when they need validation.
"""

from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages
from pydantic import BaseModel, Field

ESSENTIAL_FIELDS = ("city", "start_date", "days", "travelers", "budget", "currency")


class TripInfo(BaseModel):
    """What we know about the trip so far. Missing essentials make the agent ask the user."""

    city: str | None = None
    start_date: date | None = None
    days: int | None = Field(default=None, ge=1, le=14)
    travelers: int | None = Field(default=None, ge=1, le=20)
    budget: Decimal | None = Field(default=None, gt=0)
    currency: str | None = None
    interests: list[str] = Field(default_factory=list)

    def merged_with(self, newer: "TripInfo") -> "TripInfo":
        """Fields given in ``newer`` win; everything else is kept (multi-turn answers)."""
        updates = newer.model_dump(exclude_none=True, exclude_defaults=True)
        return self.model_copy(update=updates)

    def missing_fields(self) -> list[str]:
        return [name for name in ESSENTIAL_FIELDS if getattr(self, name) is None]


class AgentState(TypedDict, total=False):
    request_text: str
    language: Literal["az", "en"]
    intent: Literal["plan", "update_day", "question", "other"]
    trip: dict[str, Any]  # TripInfo (JSON mode)
    missing_fields: list[str]
    input_problem: str | None  # why given values cannot be used (past date, other currency)
    problem_fields: list[str]  # missing fields that input_problem already asks for
    unavailable_city_answer: str | None  # unknown city or no places: ready answer, no planning
    weather: dict[str, Any] | None  # last get_weather result
    weather_status: dict[str, Any] | None  # ok | partial (missing_dates) | unavailable (reason)
    routing_status: dict[str, Any] | None  # ok | fallback (approximate_legs)
    service_notes: list[dict[str, Any]]  # notes about failed services in this answer
    plan: dict[str, Any] | None  # TripPlan (JSON mode)
    allowed_place_ids: list[int]  # every place_id returned by search_places in this run
    plan_attempts: int
    cost: dict[str, Any] | None  # CostEstimate
    budget_check: dict[str, Any] | None  # BudgetCheck
    budget_verdict: dict[str, Any] | None  # agent/verdict.py; None unless a plan is answered
    use_public_transport: bool  # switched on by the fixer when a fare is set
    fix_round: int
    fix_exhausted: bool
    fix_log: list[str]
    weather_log: list[str]  # outdoor → indoor swaps on bad-weather days
    update_day_number: int | None
    update_instructions: str | None
    update_action: Literal["replace", "remove", "add", "change_hotel"] | None  # None: not said
    target_slot: str | None  # breakfast | morning | lunch | afternoon | dinner | evening
    target_category: Literal["restaurant", "attraction"] | None
    target_kind: str | None  # add: the kind of place in the user's words ("muzey")
    update_question: str | bool  # the question asked about the day change ("" / False: none)
    update_confirmed: bool  # the user said yes to "add another one?"
    rejected_place_ids: list[int]  # removed or replaced by the user: never offered again
    day_change_error: dict[str, str] | None  # why a day change failed, {"az": ..., "en": ...}
    pending_day: dict[str, Any] | None  # DayPlan waiting for approval
    update_approved: bool | None
    tool_calls: int
    tokens_used: int
    limit_reached: bool
    messages: Annotated[list[AnyMessage], add_messages]
    errors: list[str]
    final_answer: str | None
