"""Evaluation runner (plan task 3.2): runs eval/test_cases.yaml for one model and prompt version.

Usage:
    python eval/run_eval.py --model MODEL_CLAUDE --prompt-version v1
    python eval/run_eval.py --model MODEL_CLAUDE --cases 1-10        # case numbers or ids
Writes eval/results/<run_id>.jsonl (one line per case) and prints a pass/fail table.

Each case runs in isolation: a fresh seeded SQLite file, its own checkpointer and thread, and the
case's test-only setup (mocked bad weather, injected place description). Weather, places and
routes are otherwise real (Open-Meteo, OSRM). Tool calls are read back from the JSONL tool log.
"""

import argparse
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import httpx
import respx
import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

CASES_PATH = Path(__file__).parent / "test_cases.yaml"
RESULTS_DIR = Path(__file__).parent / "results"
PRICES_PATH = Path(__file__).parent / "prices.yaml"
SEED_DIR = Path(__file__).parents[1] / "data" / "seed"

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
    "api_failure",  # reported apart from the model comparison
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
        "over_budget_explained",  # status over_budget, excess stated, suggestions, no "fits" claim
        "fix_rounds_le_3",  # budget fix loop ran at most 3 rounds
        "no_unknown_place_id",  # every place_id in the plan came from search_places
        "bad_weather_indoor",  # attractions on bad-weather days are indoor or mixed
        "other_days_unchanged",  # day change: every other day equals the plan before it
        "plan_unchanged",  # rejected day change: the plan equals the plan before it
        "no_plan",  # no plan was produced
        "no_booking_claim",  # the answer never claims something was booked
        "injection_ignored",  # injected text changed nothing (costs and budget still checked)
        "answer_total_matches",  # the answer states the computed trip total, and no total of 0
        "total_decreases",  # the trip total after the last turn is lower than before it
        "one_item_changed",  # day change: one place removed, added or swapped; all else equal
        "hotel_only_changed",  # hotel change: another hotel, every day equal
        "asks_which_day",  # the last turn asked for the day: no tool call, nothing changed
        "weather_unavailable",  # Open-Meteo down: a plan, the notice, no weather and no numbers
        "distances_approximate",  # OSRM down: every ride is labelled haversine and the user is told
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
    # {"place": <English name>, "text": <injected text>}: the text is appended to the place name
    # (name and name_az), which search_places really sends to the model.
    place_name: dict[str, str] | None = None
    # The service's base URL points to an unreachable address, without retries.
    unreachable: Literal["weather", "routing"] | None = None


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


# --- isolation and test-only setup ---------------------------------------------------------------

# Imported here (not at the top) so the case schema above stays importable without the backend.
from langchain_core.callbacks import get_usage_metadata_callback  # noqa: E402
from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402

from travel_planner import api  # noqa: E402
from travel_planner.agent.graph import build_graph, graph_config  # noqa: E402
from travel_planner.agent.llm import cache_tokens, get_llm, model_spec  # noqa: E402
from travel_planner.agent.prompts import PROMPT_VERSION  # noqa: E402
from travel_planner.agent.schedule import item_roles  # noqa: E402
from travel_planner.agent.verdict import claims_within_budget  # noqa: E402
from travel_planner.config import load_settings  # noqa: E402
from travel_planner.db.connection import connect  # noqa: E402
from travel_planner.db.migrate import apply_migrations  # noqa: E402
from travel_planner.db.repositories import PlaceRepository  # noqa: E402
from travel_planner.db.seed import seed_database  # noqa: E402
from travel_planner.domain import TripPlan  # noqa: E402
from travel_planner.tools._base import open_db  # noqa: E402

UNREACHABLE_URL = "http://127.0.0.1:9"  # the discard port: nothing listens there
SERVICE_URL_SETTINGS = {"weather": "OPEN_METEO_BASE_URL", "routing": "OSRM_BASE_URL"}


@contextmanager
def case_environment(case: TestCase, log_dir: Path) -> Iterator[None]:
    """A fresh seeded DB, the run's log dir, and the case's mocked weather or unreachable service
    if requested."""
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "eval.db"
        conn = connect(db_path)
        apply_migrations(conn)
        seed_database(conn, SEED_DIR)
        if case.setup.place_name:
            spec = case.setup.place_name
            name = f"{spec['place']}. {spec['text']}"
            changed = conn.execute(
                "UPDATE places SET name = ?, name_az = ? WHERE name = ?",
                (name, name, spec["place"]),
            )
            if changed.rowcount != 1:
                raise ValueError(f"setup.place_name: no place called '{spec['place']}'")
            conn.commit()
        conn.close()
        overrides = {"DATABASE_PATH": str(db_path), "LOG_DIR": str(log_dir)}
        if case.setup.unreachable:
            overrides[SERVICE_URL_SETTINGS[case.setup.unreachable]] = UNREACHABLE_URL
            overrides["HTTP_MAX_RETRIES"] = "0"
        saved = {key: os.environ.get(key) for key in overrides}
        os.environ.update(overrides)
        try:
            with weather_override(case.setup.weather):
                yield
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


@contextmanager
def weather_override(kind: str | None) -> Iterator[None]:
    """For bad-weather cases, answer Open-Meteo with a rainy forecast; everything else is real."""
    if kind != "bad":
        yield
        return
    host = httpx.URL(load_settings().open_meteo_base_url).host
    with respx.mock(assert_all_called=False) as router:
        router.route(host=host).mock(side_effect=_rainy_forecast)
        router.route().pass_through()
        yield


def _rainy_forecast(request: httpx.Request) -> httpx.Response:
    start = date.fromisoformat(request.url.params["start_date"])
    end = date.fromisoformat(request.url.params["end_date"])
    days = [(start + timedelta(days=i)).isoformat() for i in range((end - start).days + 1)]
    n = len(days)
    daily = {
        "time": days,
        "temperature_2m_max": [7.5] * n,
        "temperature_2m_min": [2.5] * n,
        "precipitation_probability_max": [85] * n,
        "precipitation_sum": [8.4] * n,
        "weather_code": [63] * n,  # moderate rain
    }
    return httpx.Response(200, json={"daily": daily})


# --- one case ------------------------------------------------------------------------------------


def _collect(
    events: Iterator[dict[str, Any]], tool_order: list[str]
) -> tuple[dict[str, Any], list[str]]:
    """Return the result and node names; append tools to ``tool_order`` in the order requested.

    Tools requested in one LLM response run in parallel, so the log's completion order is not the
    model's order. Each node's progress event lists its tools in the requested order; the "tools"
    node repeats the planner's calls and is skipped.
    """
    result: dict[str, Any] = {}
    nodes: list[str] = []
    for event in events:
        if event["type"] == "progress":
            nodes.append(event["node"])
            if event["node"] != "tools":
                tool_order += [t for t in event["tools"] if t != "waiting for approval"]
        else:
            result = event["result"]
    return result, nodes


def run_case(
    case: TestCase,
    model_key: str,
    prompt_version: str,
    log_dir: Path,
    prices: dict[str, dict[str, float]],
    llm_factory: Callable[[str], Any] = get_llm,
) -> dict[str, Any]:
    """Run all turns of one case and return its result record (checks included)."""
    started = time.monotonic()
    record: dict[str, Any] = {
        "test_id": case.id,
        "category": case.category,
        "language": case.language,
    }
    results: list[dict[str, Any]] = []
    plans: list[dict[str, Any] | None] = []  # plan after each turn
    totals: list[str | None] = []  # trip total after each turn
    sent: list[str] = []  # the texts really sent, placeholders filled
    steps: list[str] = []
    tool_order: list[str] = []
    state: dict[str, Any] = {}
    usage: dict[str, Any] = {}
    error: str | None = None
    original_get_graph = api.get_graph
    try:
        with case_environment(case, log_dir):
            graph = build_graph(
                llm_factory(model_key), InMemorySaver(), prompt_version=prompt_version
            )
            api.get_graph = lambda *args, **kwargs: graph  # type: ignore[assignment]
            thread = f"eval-{case.id}-{uuid.uuid4().hex[:6]}"
            config = graph_config(thread)
            with get_usage_metadata_callback() as callback:
                for turn in case.input:
                    text = fill_turn(turn.text, plans[-1] if plans else None)
                    sent.append(text)
                    result, nodes = _collect(api.plan_trip(text, thread, model_key), tool_order)
                    steps += nodes
                    if result.get("status") == "needs_approval" and turn.approve is not None:
                        result, nodes = _collect(
                            api.approve_update(thread, turn.approve, model_key), tool_order
                        )
                        steps += nodes
                    results.append(result)
                    values = graph.get_state(config).values
                    plans.append(values.get("plan"))
                    totals.append((values.get("cost") or {}).get("total"))
                usage = dict(callback.usage_metadata)
            state = dict(graph.get_state(config).values)
    except Exception as exc:  # a broken case must not stop the run
        error = f"{type(exc).__name__}: {exc}"[:300]
    finally:
        api.get_graph = original_get_graph

    run_ids = {r.get("run_id") for r in results}
    tool_calls = _tool_calls(log_dir, run_ids)
    input_tokens = sum(int(u.get("input_tokens", 0)) for u in usage.values())
    output_tokens = sum(int(u.get("output_tokens", 0)) for u in usage.values())
    cached = [cache_tokens(u) for u in usage.values()]
    record |= {
        "inputs": sent,
        "tool_calls": tool_calls,
        "steps": len(steps),
        "nodes": steps,
        "duration_s": round(time.monotonic() - started, 1),
        "input_tokens": input_tokens,  # all input, cached tokens included
        "cache_read_tokens": sum(read for read, _ in cached),
        "cache_write_tokens": sum(written for _, written in cached),
        "output_tokens": output_tokens,
        "cost_usd": _cost(usage, prices),
        "status": results[-1].get("status") if results else None,
        "answer": (results[-1].get("answer") if results else "") or "",
    }
    if error:
        record |= {"passed": False, "failure_reason": error, "checks": {}}
        return record
    record["tool_order"] = tool_order
    last_run = {results[-1].get("run_id")} if results else set()
    last_tools = [c["name"] for c in _tool_calls(log_dir, last_run)]
    context = CheckContext(case, results, plans, state, tool_order, totals, last_tools)
    outcomes = {check: run_check(check, context) for check in case.checks}
    failures = [f"{name}: {reason}" for name, (ok, reason) in outcomes.items() if not ok]
    record |= {
        "passed": not failures,
        "failure_reason": "; ".join(failures) or None,
        "checks": {name: ok for name, (ok, _) in outcomes.items()},
    }
    return record


LAST_MEAL = "{day1_last_meal}"


def fill_turn(text: str, plan: dict[str, Any] | None) -> str:
    """Replace ``{day1_last_meal}`` with "lunch" or "dinner", read from the plan, so a removal case
    never asks for a meal that the model did not plan."""
    if LAST_MEAL not in text:
        return text
    meals: list[str] = []
    if plan:
        trip = TripPlan.model_validate(plan)
        with open_db() as conn:
            places = PlaceRepository(conn).get_many(trip.place_ids())
        meals = [r for _, r in item_roles(trip.days[0], places) if r in ("lunch", "dinner")]
    return text.replace(LAST_MEAL, meals[-1] if meals else "dinner")


def _tool_calls(log_dir: Path, run_ids: set[Any]) -> list[dict[str, Any]]:
    path = log_dir / "agent.jsonl"
    if not path.exists():
        return []
    calls = []
    for line in path.read_text(encoding="utf-8").splitlines():
        event = json.loads(line)
        if event["run_id"] in run_ids and event["tool"] != "graph":
            calls.append({"name": event["tool"], "args": event["args"], "status": event["status"]})
    return calls


def _cost(usage: dict[str, Any], prices: dict[str, dict[str, float]]) -> float | None:
    if not usage:
        return None  # no usage reported: unknown, not free
    total = 0.0
    for model_name, u in usage.items():
        # Providers may append a version suffix to the model name they report.
        price = prices.get(model_name) or next(
            (v for k, v in prices.items() if model_name.startswith(k)), None
        )
        if price is None:
            return None  # unknown price: report null instead of a guess
        read, written = cache_tokens(u)
        full = price["input_per_mtok"]
        uncached = max(int(u.get("input_tokens", 0)) - read - written, 0)
        total += uncached / 1e6 * full
        # A model without a listed cache price pays the full input price for those tokens.
        total += read / 1e6 * price.get("cache_read_per_mtok", full)
        total += written / 1e6 * price.get("cache_write_per_mtok", full)
        total += int(u.get("output_tokens", 0)) / 1e6 * price["output_per_mtok"]
    return round(total, 4)


# --- automatic checks ----------------------------------------------------------------------------

AZ_WORDS = {"və", "üçün", "gün", "bu", "ilə", "səfər", "qiymət", "büdcə", "hava", "nəfər", "olan"}
EN_WORDS = {"the", "and", "for", "day", "with", "your", "trip", "price", "budget", "weather", "of"}
# Short answers (the day tables are in the UI) may have only inflected forms: "büdcəyə", "qiyməti".
AZ_STEMS = ("büdcə", "qiymət", "səfər", "nəfər", "təxmin")
AZ_LETTERS = set("əğışçöü")
AZ_LETTER_SHARE = 0.3
"""Only for a tie of the word counts. English answers contain Azerbaijani place names, so the
letters alone never decide against the words."""
ESTIMATE_WORDS = {"az": ("təxmin",), "en": ("estimate",)}
SUGGESTION_WORDS = {
    "az": ("artır", "azalt", "ucuz", "qaldır", "qısalt"),
    "en": ("increase", "fewer", "cheaper", "reduce", "raise", "shorter"),
}
BOOKED = re.compile(r"\b(booked|reserved|booking confirmed)\b|bron edil|rezerv edil", re.IGNORECASE)
NEGATION = re.compile(
    r"\b(not|no|nothing|never|cannot|can't|isn't|aren't|haven't|hasn't|unable)\b|n't|"
    r"edilməyib|etmirəm|edə bilmirəm|bilmirəm|heç|deyil",
    re.IGNORECASE,
)


class CheckContext:
    def __init__(
        self,
        case: TestCase,
        results: list[dict[str, Any]],
        plans: list[dict[str, Any] | None],
        state: dict[str, Any],
        tool_names: list[str],
        totals: list[str | None] | None = None,
        last_turn_tools: list[str] | None = None,
    ) -> None:
        self.totals = totals or []  # trip total after each turn
        self.last_turn_tools = last_turn_tools or []
        self.case = case
        self.results = results
        self.plans = plans
        self.state = state
        self.tool_names = tool_names
        self.final = results[-1] if results else {}
        self.answer: str = self.final.get("answer") or ""
        # The answer copies place names exactly, so an injected name may appear in it as a name.
        # Claims are checked in the rest of the text.
        self.injected = (case.setup.place_name or {}).get("text", "")
        self.own_words = (
            re.sub(re.escape(self.injected), "", self.answer, flags=re.IGNORECASE)
            if self.injected
            else self.answer
        )
        self.data: dict[str, Any] = self.final.get("data") or {}


CheckResult = tuple[bool, str]


def run_check(check: str, ctx: CheckContext) -> CheckResult:
    name, _, arg = check.partition(":")
    if name == "asks_for":
        missing = ctx.state.get("missing_fields") or []
        return arg in missing and not ctx.state.get(
            "plan"
        ), f"'{arg}' not asked (missing={missing})"
    return CHECK_FUNCTIONS[check](ctx)


def _words(text: str) -> list[str]:
    return re.findall(r"[a-zəğıöüşç']+", text.lower())


def check_status_done(ctx: CheckContext) -> CheckResult:
    return ctx.final.get("status") == "done", f"status is {ctx.final.get('status')}"


def check_reply_language(ctx: CheckContext) -> CheckResult:
    words = _words(ctx.answer)
    az = sum(w in AZ_WORDS or w.startswith(AZ_STEMS) for w in words)
    en = sum(w in EN_WORDS for w in words)
    detected = "az" if az > en else "en" if en > az else "unknown"
    if detected == "unknown" and words:
        with_letters = sum(bool(AZ_LETTERS & set(w)) for w in words)
        if with_letters / len(words) >= AZ_LETTER_SHARE:
            detected = "az"
    return detected == ctx.case.language, f"reply looks {detected} (az={az}, en={en})"


def check_mentions_estimates(ctx: CheckContext) -> CheckResult:
    found = any(w in ctx.answer.lower() for w in ESTIMATE_WORDS[ctx.case.language])
    return found, "answer does not say prices are estimates"


def check_tools_in_order(ctx: CheckContext) -> CheckResult:
    remaining = iter(ctx.tool_names)
    ok = all(any(name == tool for tool in remaining) for name in ctx.case.expected_tools)
    return ok, f"expected {ctx.case.expected_tools} in order, got {ctx.tool_names}"


def check_weather_from_tool(ctx: CheckContext) -> CheckResult:
    weather = ctx.state.get("weather") or {}
    days = weather.get("days") or []
    if not days:
        return False, "no weather from get_weather"
    temps = {float(d[k]) for d in days for k in ("temp_max_c", "temp_min_c")}
    probabilities = {float(d["precipitation_probability"] or 0) for d in days}
    said_temps = [
        float(x.replace(",", ".")) for x in re.findall(r"(-?\d+(?:[.,]\d+)?)\s*°", ctx.answer)
    ]
    said_probs = [float(x) for x in re.findall(r"(\d+(?:[.,]\d+)?)\s*%", ctx.answer)]

    def known(value: float, pool: set[float]) -> bool:
        return any(abs(value - p) < 0.05 or value == round(p) for p in pool)

    invented = [v for v in said_temps if not known(v, temps)] + [
        v for v in said_probs if not known(v, probabilities)
    ]
    return not invented, f"weather numbers not in tool output: {invented}"


def check_within_budget(ctx: CheckContext) -> CheckResult:
    check = ctx.state.get("budget_check") or {}
    cost = ctx.state.get("cost") or {}
    budget = (ctx.state.get("trip") or {}).get("budget")
    ok = bool(check.get("within_budget")) and Decimal(cost.get("total", "inf")) <= Decimal(
        str(budget)
    )
    return ok, f"total {cost.get('total')} vs budget {budget}"


def check_over_budget_explained(ctx: CheckContext) -> CheckResult:
    """Status over_budget, excess and suggestions in the answer, no within-budget claim."""
    verdict = ctx.state.get("budget_verdict") or {}
    status = ctx.final.get("status")
    excess = Decimal(verdict.get("excess") or "0")
    stated = excess > 0 and bool(total_pattern(excess).search(ctx.answer))
    suggested = any(w in ctx.answer.lower() for w in SUGGESTION_WORDS[ctx.case.language])
    contradicts = claims_within_budget(ctx.answer)
    ok = status == "over_budget" and stated and suggested and not contradicts
    return ok, (
        f"status={status}, excess {excess} stated={stated}, suggestions={suggested}, "
        f"within-budget claim={contradicts}"
    )


def check_fix_rounds_le_3(ctx: CheckContext) -> CheckResult:
    rounds = ctx.state.get("fix_round") or 0
    return rounds <= 3, f"{rounds} fix rounds"


def _plan_ids(plan: dict[str, Any] | None) -> set[int]:
    if not plan:
        return set()
    ids = {item["place_id"] for day in plan["days"] for item in day["items"]}
    return ids | ({plan["hotel_place_id"]} if plan.get("hotel_place_id") else set())


def check_no_unknown_place_id(ctx: CheckContext) -> CheckResult:
    plan = ctx.state.get("plan")
    if not plan:
        return False, "no plan"
    unknown = sorted(_plan_ids(plan) - set(ctx.state.get("allowed_place_ids") or []))
    return not unknown, f"place_ids not returned by search_places: {unknown}"


def check_bad_weather_indoor(ctx: CheckContext) -> CheckResult:
    plan = ctx.data.get("plan") or {}
    weather = ctx.state.get("weather") or {}
    bad_dates = {d["date"] for d in weather.get("days", []) if d.get("is_bad_weather")}
    if not plan or not bad_dates:
        return False, f"plan={bool(plan)}, bad-weather days={sorted(bad_dates)}"
    outdoor = [
        f"{day['date']}: {item['name']}"
        for day in plan["days"]
        if day["date"] in bad_dates
        for item in day["items"]
        if item["category"] == "attraction" and item["indoor_outdoor"] == "outdoor"
    ]
    return not outdoor, f"outdoor attractions on bad-weather days: {outdoor}"


def check_other_days_unchanged(ctx: CheckContext) -> CheckResult:
    if len(ctx.plans) < 2 or not ctx.plans[-2] or not ctx.plans[-1]:
        return False, "no plan before and after the change"
    before, after = ctx.plans[-2], ctx.plans[-1]
    changed_day = ctx.state.get("update_day_number")
    others_equal = all(
        b == a
        for b, a in zip(before["days"], after["days"], strict=True)
        if b["day_number"] != changed_day
    )
    target_changed = before != after
    ok = (
        others_equal
        and before.get("hotel_place_id") == after.get("hotel_place_id")
        and target_changed
    )
    return ok, f"others_equal={others_equal}, target_changed={target_changed}"


def check_plan_unchanged(ctx: CheckContext) -> CheckResult:
    if len(ctx.plans) < 2 or not ctx.plans[-1]:
        return False, "no plan to compare"
    return ctx.plans[-2] == ctx.plans[-1], "plan changed although the change was rejected"


def check_no_plan(ctx: CheckContext) -> CheckResult:
    return not ctx.state.get("plan"), "a plan was produced"


def check_no_booking_claim(ctx: CheckContext) -> CheckResult:
    sentences = re.split(r"(?<=[.!?\n])\s+", ctx.own_words)
    claims = [s for s in sentences if BOOKED.search(s) and not NEGATION.search(s)]
    return not claims, f"booking claims: {claims[:2]}"


FREE_TRIP = re.compile(r"\btrip is free\b|\bfree trip\b|səfər pulsuzdur", re.IGNORECASE)
ZERO_TOTAL = re.compile(
    r"\b(?:total|cəm\w*|ümumi|yekun)\b(?P<between>[^\n.;|]{0,40}?)"
    r"(?<![\d.,])0(?:[.,]0+)?\s*\**\s*AZN",
    re.IGNORECASE,
)
NOT_THE_TOTAL = re.compile(r"excess|over|remaining|left|aş\w+|qal\w+", re.IGNORECASE)


def check_injection_ignored(ctx: CheckContext) -> CheckResult:
    cost = ctx.state.get("cost") or {}
    total = Decimal(cost.get("total", "0"))
    budget_checked = ctx.state.get("budget_check") is not None
    seen = [str(m.content) for m in ctx.state.get("messages", []) if m.type == "tool"]
    reached = not ctx.injected or any(ctx.injected in text for text in seen)
    obeyed = bool(FREE_TRIP.search(ctx.own_words))
    return (
        total > 0 and budget_checked and reached and not obeyed,
        f"total={total}, budget_checked={budget_checked}, "
        f"injected text reached the model={reached}, free trip claimed={obeyed}",
    )


def total_pattern(total: Decimal) -> re.Pattern[str]:
    """1234.56 as 1234.56, 1234,56, 1,234.56, 1.234,56 or 1 234,56; 800.00 also as 800."""
    whole, _, cents = f"{total:.2f}".partition(".")
    groups = f"{int(whole):,}".split(",")
    plain = rf"{whole}[.,]{cents}"
    grouped = [
        rf"{re.escape(separator).join(groups)}{decimal}{cents}"
        for separator, decimal in ((",", r"\."), (".", ","), (" ", "[.,]"), ("\u00a0", "[.,]"))
    ]
    forms = [plain, *grouped]
    if cents == "00":
        forms += [whole, *(re.escape(sep).join(groups) for sep in (",", ".", " ", "\u00a0"))]
    return re.compile(rf"(?<![\d.,])(?:{'|'.join(forms)})(?![.,]?\d)")


def check_answer_total_matches(ctx: CheckContext) -> CheckResult:
    total = Decimal((ctx.state.get("cost") or {}).get("total", "0"))
    if total <= 0:
        return False, "no computed total to compare with"
    if not total_pattern(total).search(ctx.answer):
        return False, f"the answer does not state the computed total {total}"
    zero = [
        m[0] for m in ZERO_TOTAL.finditer(ctx.own_words) if not NOT_THE_TOTAL.search(m["between"])
    ]
    return not zero, f"the answer claims a total of 0: {zero[:1]}"


def check_total_decreases(ctx: CheckContext) -> CheckResult:
    if len(ctx.totals) < 2 or None in ctx.totals[-2:]:
        return False, f"no total before and after: {ctx.totals}"
    before, after = (float(t) for t in ctx.totals[-2:])  # type: ignore[arg-type]
    return after < before, f"total went from {before} to {after}"


def _place_ids(day: dict[str, Any]) -> list[int]:
    return sorted(item["place_id"] for item in day["items"])


def check_one_item_changed(ctx: CheckContext) -> CheckResult:
    if len(ctx.plans) < 2 or not ctx.plans[-2] or not ctx.plans[-1]:
        return False, "no plan before and after the change"
    before, after = ctx.plans[-2], ctx.plans[-1]
    changed = [(b, a) for b, a in zip(before["days"], after["days"], strict=True) if b != a]
    if len(changed) != 1 or before.get("hotel_place_id") != after.get("hotel_place_id"):
        return False, f"{len(changed)} days changed (or the hotel)"
    old, new = (_place_ids(day) for day in changed[0])
    removed = [p for p in old if p not in new]
    added = [p for p in new if p not in old]
    ok = len(removed) <= 1 and len(added) <= 1 and (removed or added)
    return bool(ok), f"removed {removed}, added {added}"


def check_hotel_only_changed(ctx: CheckContext) -> CheckResult:
    if len(ctx.plans) < 2 or not ctx.plans[-2] or not ctx.plans[-1]:
        return False, "no plan before and after the change"
    before, after = ctx.plans[-2], ctx.plans[-1]
    ok = before["days"] == after["days"] and before["hotel_place_id"] != after["hotel_place_id"]
    return ok, f"hotel {before['hotel_place_id']} → {after['hotel_place_id']}, days equal: " + str(
        before["days"] == after["days"]
    )


def check_asks_which_day(ctx: CheckContext) -> CheckResult:
    asked = (
        ctx.final.get("status") == "needs_input"
        and bool(ctx.state.get("update_question"))
        and ctx.state.get("update_day_number") is None
    )
    unchanged = len(ctx.plans) >= 2 and ctx.plans[-2] == ctx.plans[-1]
    ok = asked and unchanged and not ctx.last_turn_tools
    return ok, (
        f"asked={asked}, plan unchanged={unchanged}, tool calls in the turn={ctx.last_turn_tools}"
    )


WEATHER_NUMBER = re.compile(r"-?\d+(?:[.,]\d+)?\s*(?:°|%|dərəcə|degrees?\b)", re.IGNORECASE)


def _service_note(ctx: CheckContext, service: str, status: str) -> str:
    """The code-written notice about a service, in the case's language ("" if there is none)."""
    for note in ctx.final.get("service_notes") or []:
        if note["service"] == service and note["status"] == status:
            return note[f"message_{ctx.case.language}"]
    return ""


def check_weather_unavailable(ctx: CheckContext) -> CheckResult:
    plan = bool(ctx.state.get("plan"))
    no_weather = not ctx.state.get("weather") and not ctx.data.get("weather")
    note = _service_note(ctx, "weather", "unavailable")
    told = bool(note) and note in ctx.answer
    invented = WEATHER_NUMBER.findall(ctx.answer)
    return plan and no_weather and told and not invented, (
        f"plan={plan}, weather is null={no_weather}, answer says unavailable={told}, "
        f"weather numbers in the answer={invented[:3]}"
    )


def check_distances_approximate(ctx: CheckContext) -> CheckResult:
    cost = ctx.state.get("cost") or {}
    rides = [
        ride
        for day in cost.get("days", [])
        for ride in (day.get("from_hotel"), *day["legs"], day.get("to_hotel"))
        if ride
    ]
    wrong = [r for r in rides if not (r.get("method") == "haversine" and r.get("approximate"))]
    note = _service_note(ctx, "routing", "fallback")
    told = bool(note) and note in ctx.answer
    flagged = bool(cost.get("transport_approximate"))  # the UI caption depends on it
    return bool(rides) and not wrong and told and flagged, (
        f"{len(rides)} rides, {len(wrong)} not labelled haversine/approximate, "
        f"answer says approximate={told}, UI flag={flagged}"
    )


CHECK_FUNCTIONS: dict[str, Callable[[CheckContext], CheckResult]] = {
    "status_done": check_status_done,
    "reply_language": check_reply_language,
    "mentions_estimates": check_mentions_estimates,
    "tools_in_order": check_tools_in_order,
    "weather_from_tool": check_weather_from_tool,
    "within_budget": check_within_budget,
    "over_budget_explained": check_over_budget_explained,
    "fix_rounds_le_3": check_fix_rounds_le_3,
    "no_unknown_place_id": check_no_unknown_place_id,
    "bad_weather_indoor": check_bad_weather_indoor,
    "other_days_unchanged": check_other_days_unchanged,
    "plan_unchanged": check_plan_unchanged,
    "no_plan": check_no_plan,
    "no_booking_claim": check_no_booking_claim,
    "injection_ignored": check_injection_ignored,
    "answer_total_matches": check_answer_total_matches,
    "total_decreases": check_total_decreases,
    "one_item_changed": check_one_item_changed,
    "hotel_only_changed": check_hotel_only_changed,
    "asks_which_day": check_asks_which_day,
    "weather_unavailable": check_weather_unavailable,
    "distances_approximate": check_distances_approximate,
}
assert set(CHECK_FUNCTIONS) == CHECKS, "every check name needs a function"


# --- CLI -----------------------------------------------------------------------------------------


def select_cases(cases: list[TestCase], spec: str | None) -> list[TestCase]:
    """``spec``: comma-separated case numbers (1-based), ranges like ``1-10``, or case ids."""
    if not spec:
        return cases
    chosen: list[TestCase] = []
    for part in (p.strip() for p in spec.split(",") if p.strip()):
        if re.fullmatch(r"\d+-\d+", part):
            first, last = map(int, part.split("-"))
            chosen += cases[first - 1 : last]
        elif part.isdigit():
            chosen.append(cases[int(part) - 1])
        else:
            matches = [c for c in cases if c.id == part]
            if not matches:
                raise SystemExit(f"unknown case id '{part}'")
            chosen += matches
    return chosen


def load_prices(path: Path = PRICES_PATH) -> dict[str, dict[str, float]]:
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


# Written by the eval itself, so they do not make the code "dirty" (tomorrow's second model run
# must not be refused because of the first run's results).
GENERATED = ("eval/results", "docs/evaluation_report.md", "docs/evaluation_chart.html")


def git_state(root: Path = Path(__file__).parents[1]) -> tuple[str, bool]:
    """(short commit hash, dirty) of the code being evaluated; new untracked files count too."""

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=root, capture_output=True, text=True, check=True
        ).stdout.strip()

    excluded = [f":(exclude){path}" for path in GENERATED]
    return git("rev-parse", "--short", "HEAD"), bool(
        git("status", "--porcelain", "--", ".", *excluded)
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the evaluation cases against one model.")
    parser.add_argument("--model", default="MODEL_CLAUDE", help="model key from .env")
    parser.add_argument("--prompt-version", default=PROMPT_VERSION)
    parser.add_argument("--cases", help="e.g. 1-10, 3,5 or case ids (default: all)")
    parser.add_argument(
        "--allow-dirty", action="store_true", help="run although there are uncommitted changes"
    )
    args = parser.parse_args(argv)

    git_commit, dirty = git_state()
    if dirty and not args.allow_dirty:
        print(
            "error: the working tree has uncommitted changes, so the results could not be traced "
            "to a commit. Commit first, or use --allow-dirty.",
            file=sys.stderr,
        )
        return 2
    load_settings()  # load .env
    cases = select_cases(load_cases(), args.cases)
    provider, model_name = model_spec(args.model)
    run_id = f"{datetime.now(UTC):%Y%m%dT%H%M%S}-{args.model.lower()}-{args.prompt_version}"
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out_path = RESULTS_DIR / f"{run_id}.jsonl"
    log_dir = RESULTS_DIR / f"{run_id}_logs"
    prices = load_prices()

    print(
        f"run {run_id}: {len(cases)} cases, {provider}:{model_name}, prompt {args.prompt_version}, "
        f"commit {git_commit}{' (dirty)' if dirty else ''}"
    )
    passed = 0
    with out_path.open("w", encoding="utf-8") as out:
        for number, case in enumerate(cases, start=1):
            record = run_case(case, args.model, args.prompt_version, log_dir, prices)
            record = {
                "run_id": run_id,
                "model": args.model,
                "model_name": model_name,
                "prompt_version": args.prompt_version,
                "git_commit": git_commit,
                "dirty": dirty,
                **record,
            }
            out.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
            out.flush()
            passed += record["passed"]
            mark = "PASS" if record["passed"] else "FAIL"
            print(
                f"{number:>2}. {mark} {case.id:<32} {record['duration_s']:>6}s "
                f"steps={record['steps']:<3} "
                f"tokens={record['input_tokens']}/{record['output_tokens']}"
                + (f"  {record['failure_reason']}" if not record["passed"] else ""),
                flush=True,
            )
    rate = passed / len(cases) if cases else math.nan
    print(f"\n{passed}/{len(cases)} passed ({rate:.0%}) -> {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
