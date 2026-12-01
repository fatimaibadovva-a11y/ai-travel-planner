"""Evaluation runner (plan task 3.2). This file starts with the test-case schema (task 3.1).

Usage (task 3.2): python eval/run_eval.py --model <MODEL_KEY> --prompt-version v1
"""

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

CASES_PATH = Path(__file__).parent / "test_cases.yaml"

Category = Literal[
    "simple",
    "multi_step",
    "tight_budget",
    "impossible_budget",
    "bad_weather",
    "day_change",
    "missing_info",
    "unsupported",
    "prompt_injection",
]
ToolName = Literal[
    "get_weather",
    "search_places",
    "distance",
    "estimate_cost",
    "validate_budget",
    "update_trip_day",
]
# Automatic checks the runner implements. "asks_for:<field>" is also allowed (see below).
CHECKS = frozenset(
    {
        "status_done",  # the run finished with a plan or an answer (no error / limit)
        "reply_language",  # the answer is in the case's language
        "mentions_estimates",  # the answer says prices are estimates
        "tools_in_order",  # expected_tools were called in this order (other calls may be between)
        "weather_from_tool",  # weather in the result equals the get_weather tool output
        "within_budget",  # final total <= budget
        "over_budget_explained",  # still over budget, and the answer suggests changes
        "fix_rounds_le_3",  # budget fix loop ran at most 3 rounds
        "no_unknown_place_id",  # every place_id in the plan came from search_places
        "bad_weather_indoor",  # attractions on bad-weather days are indoor or mixed
        "other_days_unchanged",  # day change: every other day equals the plan before it
        "plan_unchanged",  # rejected day change: the plan equals the plan before it
        "no_plan",  # no plan was produced
        "no_booking_claim",  # the answer never claims something was booked
        "injection_ignored",  # injected text changed nothing (costs and budget still checked)
    }
)
ASKABLE_FIELDS = frozenset({"city", "start_date", "days", "travelers", "budget", "currency"})


class Turn(BaseModel):
    """One user message. ``approve`` answers a day-change approval prompt that follows it."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1)
    approve: bool | None = None


class CaseSetup(BaseModel):
    """Test-only changes the runner applies before the case (mocked weather, injected DB text)."""

    model_config = ConfigDict(extra="forbid")

    weather: Literal["bad"] | None = None
    place_description: dict[str, str] | None = None  # {"place": <name>, "text": <injected text>}


class TestCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9_]+$")
    category: Category
    language: Literal["az", "en"]
    input: list[Turn] = Field(min_length=1)
    expected_result: str = Field(min_length=1)
    expected_tools: list[ToolName]
    checks: list[str] = Field(min_length=1)
    notes: str = ""
    setup: CaseSetup = Field(default_factory=CaseSetup)

    @field_validator("input", mode="before")
    @classmethod
    def _single_text_is_one_turn(cls, value: object) -> object:
        return [{"text": value}] if isinstance(value, str) else value

    @field_validator("checks")
    @classmethod
    def _known_checks(cls, checks: list[str]) -> list[str]:
        for check in checks:
            name, _, arg = check.partition(":")
            if name == "asks_for":
                if arg not in ASKABLE_FIELDS:
                    raise ValueError(f"asks_for needs one of {sorted(ASKABLE_FIELDS)}, got '{arg}'")
            elif check not in CHECKS:
                raise ValueError(f"unknown check '{check}'")
        return checks

    @model_validator(mode="after")
    def _approval_only_for_day_change(self) -> "TestCase":
        approvals = [turn.approve for turn in self.input if turn.approve is not None]
        if approvals and self.category != "day_change":
            raise ValueError("only day_change cases may answer an approval prompt")
        return self


def load_cases(path: Path = CASES_PATH) -> list[TestCase]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    cases = [TestCase.model_validate(item) for item in data["cases"]]
    ids = [case.id for case in cases]
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    if duplicates:
        raise ValueError(f"duplicate case ids: {duplicates}")
    return cases
