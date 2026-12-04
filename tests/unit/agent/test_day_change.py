"""Targeted day changes: remove or replace one item, clarifying questions, short answers.

The fake LLM only extracts the request (ParsedRequest) and, for a replacement, picks place_ids.
Every other step is code, so a missing scripted answer would fail the test (no hidden LLM call).
"""

from decimal import Decimal
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from tests.unit.agent.fake_llm import ScriptedLLM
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
from travel_planner.agent.graph import build_graph, graph_config
from travel_planner.domain import TripPlan

# Day 2: Carpet Museum, lunch at Nakhchivan (6), History Museum, dinner at Chio Chio San (8).
FULL_DAYS = two_days(
    items((11, "morning"), (5, "afternoon"), (12, "afternoon"), (7, "evening")),
    items((13, "morning"), (6, "afternoon"), (14, "afternoon"), (8, "evening")),
)


def plan_first() -> tuple[ScriptedLLM, Any, dict[str, Any]]:
    llm = planning_llm(plans=[FULL_DAYS])
    graph = build_graph(llm, InMemorySaver(), today=lambda: TODAY)
    before = graph.invoke({"request_text": "2 günlük Bakı səfəri"}, graph_config("t1"))
    return llm, graph, before


def say(llm: ScriptedLLM, graph: Any, text: str, **request: Any) -> dict[str, Any]:
    """One user turn whose parse result is ``request`` (an update_day unless it says otherwise)."""
    llm.structured["ParsedRequest"] = [parsed(**{"intent": "update_day", **NO_TRIP, **request})]
    return graph.invoke({"request_text": text}, graph_config("t1"))


def ids(state: dict[str, Any], day: int) -> list[int]:
    plan = TripPlan.model_validate(state["plan"])
    return [i.place_id for i in plan.days[day - 1].ordered_items]


def approve(graph: Any) -> dict[str, Any]:
    return graph.invoke(Command(resume=True), graph_config("t1"))


def test_removing_lunch_changes_only_that_item_and_lowers_the_total() -> None:
    llm, graph, before = plan_first()
    assert 6 in ids(before, 2)

    paused = say(
        llm, graph, "2ci gunde nahar yemeyini legv et",
        update_day_number=2, update_action="remove", target_slot="lunch",
    )  # fmt: skip

    card = paused["__interrupt__"][0].value
    assert card["action"] == "remove" and card["day_number"] == 2
    assert any(line.startswith("lunch:") for line in card["old_day"])
    assert not any(line.startswith("lunch:") for line in card["new_day"])
    assert Decimal(card["difference"]) < 0  # the cost impact is shown before approval
    assert paused["plan"] == before["plan"]  # nothing applied yet

    after = approve(graph)

    assert ids(after, 1) == ids(before, 1)  # rule 7
    assert sorted(ids(after, 2)) == sorted(set(ids(before, 2)) - {6})  # attractions unchanged
    assert TripPlan.model_validate(after["plan"]).days[1].skipped_meals == 1
    assert Decimal(after["cost"]["total"]) < Decimal(before["cost"]["total"])
    assert after["final_answer"].startswith("2-ci gün yeniləndi. Yeni cəm:")
    assert "nahara hazırlıq" not in after["final_answer"]  # no free time for a removed lunch


def test_replacing_dinner_changes_only_the_dinner() -> None:
    llm, graph, before = plan_first()
    llm.structured["ReplacementChoice"] = [{"place_ids": [9]}]  # Pizza Hut

    paused = say(
        llm, graph, "2-ci günün şam yeməyini dəyiş",
        update_day_number=2, update_action="replace", target_slot="dinner",
    )  # fmt: skip
    prompt = str(llm.seen[-1][-1].content)
    after = approve(graph)

    assert "__interrupt__" in paused
    old, new = ids(before, 2), ids(after, 2)
    assert [a for a, b in zip(old, new, strict=True) if a != b] == [8]  # only the dinner differs
    assert 9 in new and ids(after, 1) == ids(before, 1)
    candidates = prompt.split("candidates only")[1]
    for taken in {*ids(before, 1), *ids(before, 2)}:  # other days and the rest of this day
        assert f'"place_id": {taken},' not in candidates


def test_missing_day_is_asked_and_the_short_answer_completes_the_change(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    llm, graph, before = plan_first()
    monkeypatch.setattr(api, "get_graph", lambda *args: graph)
    llm.structured["ParsedRequest"] = [
        parsed(intent="update_day", **NO_TRIP, update_action="remove", target_slot="lunch")
    ]

    question = api.final_result(api.plan_trip("naharı ləğv et", "t1"))

    assert question["status"] == "needs_input" and question["result_kind"] == "text"
    assert question["answer"] == "Hansı gün? (1 və ya 2)"
    assert graph.get_state(graph_config("t1")).values["plan"] == before["plan"]

    # The model reads "2" as two trip days; code knows it answers "Hansı gün?".
    llm.structured["ParsedRequest"] = [parsed(intent="plan", **{**NO_TRIP, "days": 2})]
    card = api.final_result(api.plan_trip("2", "t1"))

    assert card["status"] == "needs_approval" and card["result_kind"] == "approval"
    assert card["pending_approval"]["day_number"] == 2
    assert card["pending_approval"]["action"] == "remove"
    assert graph.get_state(graph_config("t1")).values["trip"]["days"] == 2  # trip untouched


def test_unclear_action_is_asked_then_the_answer_completes_it() -> None:
    llm, graph, before = plan_first()

    asked = say(llm, graph, "2-ci gün nahar haqqında", update_day_number=2, target_slot="lunch")

    assert asked["update_question"] is True and "__interrupt__" not in asked
    assert asked["final_answer"] == (
        "2-ci gün: naharı tamamilə çıxarım, yoxsa başqa restoranla əvəz edim?"
    )
    assert asked["plan"] == before["plan"]

    paused = say(llm, graph, "çıxar", update_action="remove")

    card = paused["__interrupt__"][0].value
    assert card["day_number"] == 2 and card["action"] == "remove"
    assert not any(line.startswith("lunch:") for line in card["new_day"])


@pytest.mark.parametrize(
    ("slot", "start"),
    [
        ("breakfast", "Səhər yeməyi planda ayrıca yer deyil"),
        ("evening", "2-ci gündə axşam yoxdur."),
    ],
)
def test_a_target_that_is_not_in_the_day_lists_the_day_and_asks(slot: str, start: str) -> None:
    llm, graph, before = plan_first()

    asked = say(
        llm, graph, "2-ci gün dəyiş", update_day_number=2, update_action="replace", target_slot=slot
    )

    assert asked["final_answer"].startswith(start)
    assert (
        "nahar: Naxçıvan" in asked["final_answer"] and "Hansını dəyişim?" in asked["final_answer"]
    )
    assert asked["plan"] == before["plan"] and asked["update_question"] is True


def test_rejected_change_is_one_line_and_keeps_the_plan(monkeypatch: pytest.MonkeyPatch) -> None:
    llm, graph, before = plan_first()
    monkeypatch.setattr(api, "get_graph", lambda *args: graph)
    say(llm, graph, "2-ci gün naharı sil", update_day_number=2, update_action="remove",
        target_slot="lunch")  # fmt: skip

    result = api.final_result(api.approve_update("t1", False))

    assert result["result_kind"] == "day_rejected" and result["status"] == "done"
    assert result["answer"].startswith("Bu dəyişiklik tətbiq edilmədi")
    assert graph.get_state(graph_config("t1")).values["plan"] == before["plan"]


def test_approved_change_is_a_short_line_and_the_changed_day_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    llm, graph, before = plan_first()
    monkeypatch.setattr(api, "get_graph", lambda *args: graph)
    say(llm, graph, "2-ci gün naharı sil", update_day_number=2, update_action="remove",
        target_slot="lunch")  # fmt: skip

    result = api.final_result(api.approve_update("t1", True))
    answer = result["answer"]

    assert result["result_kind"] == "day_updated" and result["changed_day"] == 2
    assert answer.startswith(f"2-ci gün yeniləndi. Yeni cəm: {result['data']['cost']['total']}")
    day_1, day_2 = (day["header"] for day in result["data"]["plan"]["days"])
    assert day_2 in answer and day_1 not in answer  # only the changed day
    assert "təxmin" in answer
