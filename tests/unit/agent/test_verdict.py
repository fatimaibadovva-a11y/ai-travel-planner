"""The budget verdict comes from code: pure functions, the guard, and the graph paths."""

import sqlite3
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver

from tests.unit.agent.test_graph import (  # noqa: F401  (env = autouse fixture)
    NO_TRIP,
    TODAY,
    env,
    items,
    parsed,
    planning_llm,
    two_days,
)
from travel_planner import api
from travel_planner.agent.graph import build_graph, keep_cheaper_order
from travel_planner.agent.verdict import budget_message, budget_verdict, claims_within_budget

CHEAPEST = two_days(items((17, "morning"), (10, "evening")), items((18, "morning"), (9, "evening")))
CHEAPEST["hotel_place_id"] = 4  # the cheapest hotel, restaurants and free sights of Baku


def state(total: str = "500.00", budget: str = "500", within: bool = True, **more: Any) -> Any:
    return {
        "trip": {"budget": budget, "currency": "AZN", "travelers": 2},
        "cost": {"total": total, "currency": "AZN", "accommodation": "80.00", "days": []},
        "budget_check": {"within_budget": within},
        "intent": "plan",
        **more,
    }


def test_verdict_at_the_limit_is_within_and_one_cent_more_is_over() -> None:
    equal = budget_verdict(state("500.00"))
    assert (equal["status"], equal["remaining"]) == ("within", "0.00")

    over = budget_verdict(state("500.01", within=False))
    assert (over["status"], over["excess"]) == ("over", "0.01")


def test_verdict_rechecks_the_stored_budget_check() -> None:
    assert budget_verdict(state("600.00", within=True))["status"] == "over"
    lying = budget_verdict(state("400.00", within=False))
    assert (lying["status"], lying["reason"]) == ("unchecked", "inconsistent")


@pytest.mark.parametrize(
    ("change", "text"),
    [
        ({"cost": None, "budget_check": None}, "xərc hesablana bilmədi"),
        ({"trip": {"budget": "500", "currency": "USD"}, "budget_check": None}, "büdcə USD ilədir"),
    ],
)
def test_unchecked_budget_has_a_reason_and_no_within_claim(
    change: dict[str, Any], text: str
) -> None:
    current = state() | change
    verdict = budget_verdict(current)
    message = budget_message(current, verdict, "az", None)

    assert verdict["status"] == "unchecked"
    assert message.startswith("Büdcə yoxlanıla bilmədi: ") and text in message
    assert not claims_within_budget(message)


@pytest.mark.parametrize(
    "text",
    [
        "Bu plan büdcəyə uyğundur.",
        "Plan büdcənizə sığır!",
        "Büdcə aşılmayıb. Aşım: 0.00 AZN.",
        "Büdcə nəticəsi: 1000 AZN büdcə daxilindədir.",
        "The plan is **within your budget**.",
        "It fits your 800 AZN budget.",
        "The trip fits within the budget.",
    ],
)
def test_within_claims_are_found(text: str) -> None:
    assert claims_within_budget(f"Hello. {text} Bye.")


@pytest.mark.parametrize(
    "text",
    [
        "Plan büdcəyə uyğun deyil.",
        "Büdcəyə uyğun plan tapılmadı.",
        "No plan fits your budget.",
        "The plan is not within your budget.",
        "Büdcəni artırın.",
        "09:30 Qız Qalası ~30 AZN",
    ],
)
def test_honest_texts_are_not_claims(text: str) -> None:
    assert not claims_within_budget(text)


def ask(
    monkeypatch: pytest.MonkeyPatch, llm: Any, text: str = "2 günlük Bakı səfəri", graph: Any = None
) -> tuple[dict[str, Any], Any]:
    graph = graph or build_graph(llm, InMemorySaver(), today=lambda: TODAY)
    monkeypatch.setattr(api, "get_graph", lambda *args: graph)
    return api.final_result(api.plan_trip(text, "t1")), graph


def test_impossible_budget_is_over_budget_with_the_fixed_sentence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result, _ = ask(monkeypatch, planning_llm(budget=100))

    verdict, total = result["budget_verdict"], Decimal(result["data"]["cost"]["total"])
    assert result["status"] == "over_budget" and 1 <= verdict["rounds"] <= 3
    assert Decimal(verdict["excess"]) == total - 100
    assert result["answer"].startswith(
        f"Büdcəyə uyğun plan tapılmadı. Tapılan ən ucuz variant {total} AZN edir, "
        f"büdcəniz 100.00 AZN-dir: {total - 100} AZN artıq."
    )
    assert "Dəyişdirilənlər: " in result["answer"]
    assert result["answer"].count("\n- ") >= 2  # suggestions
    assert f"büdcəni {total} AZN" in result["answer"]


def test_exhausted_fixer_says_that_nothing_cheaper_was_found(
    monkeypatch: pytest.MonkeyPatch,
    env: Path,  # noqa: F811
) -> None:
    with sqlite3.connect(env) as conn:  # only the cheapest restaurant is left, so it may repeat
        conn.execute("DELETE FROM places WHERE place_id BETWEEN 5 AND 9")
    plan = two_days(
        items((17, "morning"), (10, "evening")), items((18, "morning"), (10, "evening"))
    )
    result, _ = ask(monkeypatch, planning_llm(budget=50, plans=[{**plan, "hotel_place_id": 4}]))

    assert result["status"] == "over_budget"
    assert result["budget_verdict"]["fix_exhausted"] is True
    assert "Daha ucuz alternativ tapılmadı." in result["answer"]


def test_llm_text_that_contradicts_the_verdict_is_dropped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    llm = planning_llm(budget=100)
    llm.chat[-1] = AIMessage("Gözəl plan! Bu plan büdcəyə uyğundur. 09:30 Qız Qalası")

    result, _ = ask(monkeypatch, llm)

    assert "uyğundur" not in result["answer"] and "Gözəl plan" not in result["answer"]
    assert result["answer"].startswith("Büdcəyə uyğun plan tapılmadı.")
    assert "təxmin" in result["answer"]  # the code text still says prices are estimates
    prompt = str(llm.seen[-1][-1].content)
    assert "Do not repeat or contradict them" in prompt and '"budget_check"' not in prompt


def test_within_budget_is_done_without_over_budget_text(monkeypatch: pytest.MonkeyPatch) -> None:
    result, _ = ask(monkeypatch, planning_llm(budget=5000))

    assert result["status"] == "done" and result["answer"].endswith("FINAL ANSWER")
    assert "Büdcəyə uyğun plan tapılmadı" not in result["answer"]
    assert result["budget_verdict"]["status"] == "within"


def test_day_change_over_the_budget_is_over_budget_and_keeps_other_days(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    llm = planning_llm(budget=5000, plans=[CHEAPEST])
    first, graph = ask(monkeypatch, llm)
    tight = float(Decimal(first["data"]["cost"]["total"]) + 1)
    change = parsed(**NO_TRIP | {"budget": tight}, intent="update_day", update_day_number=2)
    llm.structured["ParsedRequest"] = [change]
    llm.structured["DayChoice"] = [{"items": items((12, "morning"), (7, "evening"))}]
    llm.chat.append(AIMessage("DONE"))
    ask(monkeypatch, llm, "ikinci günü dəyiş", graph)

    result = api.final_result(api.approve_update("t1", True))

    assert result["status"] == "over_budget" and result["budget_verdict"]["rounds"] == 0
    excess = result["budget_verdict"]["excess"]
    assert result["answer"].startswith("2-ci gün yeniləndi.")
    assert f"{excess} AZN artıq" in result["answer"]
    assert result["data"]["plan"]["days"][0] == first["data"]["plan"]["days"][0]


def test_cost_error_is_budget_unchecked(monkeypatch: pytest.MonkeyPatch, env: Path) -> None:  # noqa: F811
    from travel_planner.agent import graph as graph_module

    class FailingCost:
        def invoke(self, args: Any) -> dict[str, Any]:
            return {"code": "not_found", "message": "no prices", "retryable": False}

    monkeypatch.setattr(graph_module, "estimate_cost", FailingCost())
    llm = planning_llm()
    llm.chat[-1] = AIMessage("The plan is within your budget.")

    result, _ = ask(monkeypatch, llm)

    assert result["status"] == "budget_unchecked"
    assert result["answer"] == "Büdcə yoxlanıla bilmədi: xərc hesablana bilmədi."


def test_question_after_an_over_budget_plan_is_done(monkeypatch: pytest.MonkeyPatch) -> None:
    llm = planning_llm(budget=100)
    _, graph = ask(monkeypatch, llm)
    llm.structured["ParsedRequest"] = [parsed(**NO_TRIP, intent="question")]
    llm.chat.append(AIMessage("CAVAB"))

    result, _ = ask(monkeypatch, llm, "otel neçəyədir?", graph)

    assert (result["status"], result["answer"]) == ("done", "CAVAB")


def test_fixer_switches_to_public_transport_when_only_rides_can_get_cheaper(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    without, _ = ask(monkeypatch, planning_llm(budget=50, plans=[CHEAPEST]))
    assert without["budget_verdict"]["fix_exhausted"] is True  # no fare: never public
    assert "İctimai" not in str(without["data"]["plan"])

    monkeypatch.setenv("PUBLIC_TRANSPORT_FARE", "0.10")
    result, _ = ask(monkeypatch, planning_llm(budget=50, plans=[CHEAPEST]))

    cost = result["data"]["cost"]
    assert Decimal(cost["transport"]) < Decimal(without["data"]["cost"]["transport"])
    assert any("🚌 İctimai nəqliyyat" in line for line in result["data"]["fix_log"])
    assert 1 < result["budget_verdict"]["rounds"] <= 3  # round 1 changed something
    shown = [i for d in result["data"]["plan"]["days"] for i in d["items"]]
    assert any(i.get("mode") == "public" for i in shown)
    parts = ("accommodation", "meals", "activities", "transport")
    assert sum(Decimal(cost[part]) for part in parts) == Decimal(cost["total"])


def test_new_order_is_kept_only_if_the_rides_get_cheaper() -> None:
    plan: Any = object()
    other: Any = object()
    assert keep_cheaper_order(plan, other, lambda p: Decimal(9 if p is other else 10)) is other

    for new in (Decimal("10"), Decimal("11"), None):  # equal, dearer, unknown
        prices = {id(plan): Decimal("10"), id(other): new}
        assert keep_cheaper_order(plan, other, lambda p, t=prices: t[id(p)]) is plan
