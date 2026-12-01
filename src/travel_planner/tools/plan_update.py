"""update_trip_day: replace one day of a plan; every other day is copied unchanged."""

from typing import Any

from langchain_core.tools import tool
from pydantic import BaseModel, Field

from travel_planner.domain import DayPlan, ErrorCode, TripPlan
from travel_planner.tools._base import ToolCallError, run_tool


class UpdateTripDayInput(BaseModel):
    plan: TripPlan
    day_number: int = Field(ge=1)
    new_day: DayPlan


def replace_day(args: UpdateTripDayInput) -> TripPlan:
    if args.day_number > len(args.plan.days):
        raise ToolCallError(
            ErrorCode.NOT_FOUND,
            f"Day {args.day_number} does not exist; the plan has days 1 to {len(args.plan.days)}.",
        )
    if args.new_day.day_number != args.day_number:
        raise ToolCallError(
            ErrorCode.INVALID_INPUT,
            f"new_day.day_number is {args.new_day.day_number}, expected {args.day_number}.",
        )
    days = tuple(
        args.new_day if day.day_number == args.day_number else day for day in args.plan.days
    )
    return args.plan.model_copy(update={"days": days})


@tool("update_trip_day", args_schema=UpdateTripDayInput)
def update_trip_day(plan: TripPlan, day_number: int, new_day: DayPlan) -> dict[str, Any]:
    """Return a new plan where only day `day_number` is replaced by `new_day`.

    Use this when the user asks to change a single day. All other days stay exactly the same;
    recalculate the full cost with estimate_cost afterwards.
    """
    args = UpdateTripDayInput(plan=plan, day_number=day_number, new_day=new_day)
    return run_tool("update_trip_day", args, lambda: replace_day(args))
