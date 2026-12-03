"""Failed services: fixed notes, no invented weather, labelled routes (fake LLM, mocked HTTP)."""

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage

from tests.unit.agent.test_graph import (  # noqa: F401  (env = autouse fixture)
    FORECAST,
    NO_TRIP,
    START,
    call,
    env,
    parsed,
    planning_llm,
    question_llm,
)
from tests.unit.agent.test_verdict import ask
from travel_planner.agent.services import (
    _NUMBERS,
    _WORDS,
    remove_weather_facts,
    service_notes,
    weather_status,
)

NO_WEATHER = "Hava proqnozu alınmadı (Open-Meteo əlçatan deyil). Plan havanı nəzərə almadan"
NO_ROUTES = "Marşrut xidməti (OSRM) cavab vermədi"
INVENTED = (
    "Gözəl plan. Hava 15° günəşli olacaq. Yağıntı ehtimalı 10%-dir.\n13:00 Qartal Kafe ~18 AZN"
)


@pytest.fixture(autouse=True)
def osrm_works(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(FORECAST, "osrm_works", True)


def plan_with(monkeypatch: pytest.MonkeyPatch, text: str, **services: Any) -> dict[str, Any]:
    for name, value in services.items():
        monkeypatch.setitem(FORECAST, name, value)
    llm = planning_llm()
    llm.chat[-1] = AIMessage(text)
    return ask(monkeypatch, llm)[0]


def test_weather_down_plan_is_built_without_invented_weather(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = plan_with(monkeypatch, INVENTED, status=503)

    answer = result["answer"]
    assert result["status"] == "done" and result["data"]["plan"]["days"]
    assert answer.startswith(NO_WEATHER) and NO_ROUTES not in answer
    own_text = answer.split("\n\n", 1)[1]
    assert own_text == "Gözəl plan.\n13:00 Qartal Kafe ~18 AZN"
    assert not _NUMBERS.search(own_text) and not _WORDS.search(own_text.split("\n")[0])
    (note,) = result["service_notes"]
    assert (note["service"], note["status"]) == ("weather", "unavailable")
    assert note["message_en"].startswith("The weather forecast is unavailable")
    headers = [day["header"] for day in result["data"]["plan"]["days"]]
    assert all(header.endswith("Hava: proqnoz yoxdur") for header in headers)


def test_routing_down_has_a_note_and_approximate_legs(
    monkeypatch: pytest.MonkeyPatch,
    env: Path,  # noqa: F811
) -> None:
    result = plan_with(monkeypatch, "PLAN", osrm_works=False)

    assert result["status"] == "done" and result["answer"].startswith(NO_ROUTES)
    rides = [
        i for d in result["data"]["plan"]["days"] for i in d["items"] if i["category"] == "leg"
    ]
    assert rides and all("≈" in r["name"] and "təxmini" in r["name"] for r in rides)
    assert float(result["data"]["cost"]["total"]) > 0
    lines = (env.parent / "logs" / "agent.jsonl").read_text(encoding="utf-8").splitlines()
    osrm = [event for event in map(json.loads, lines) if event["tool"] == "osrm"]
    assert len(osrm) == 1 and osrm[0]["fallback_used"] is True  # one retry sequence only


def test_both_services_down_has_both_notes_and_a_plan(monkeypatch: pytest.MonkeyPatch) -> None:
    result = plan_with(monkeypatch, "PLAN", status=503, osrm_works=False)

    assert result["status"] == "done" and result["data"]["plan"]["days"]
    assert NO_WEATHER in result["answer"] and NO_ROUTES in result["answer"]
    assert [n["service"] for n in result["service_notes"]] == ["weather", "routing"]


def test_normal_run_has_no_notes_and_keeps_the_text(monkeypatch: pytest.MonkeyPatch) -> None:
    result = plan_with(monkeypatch, INVENTED)

    assert (result["answer"], result["service_notes"]) == (INVENTED, [])


def test_dates_beyond_the_horizon_are_listed(monkeypatch: pytest.MonkeyPatch) -> None:
    far = START + timedelta(days=60)
    llm = planning_llm()
    llm.structured["ParsedRequest"] = [parsed(start_date=far.isoformat())]
    for tool in llm.chat[0].tool_calls:
        if tool["name"] == "get_weather":
            tool["args"] |= {
                "start_date": far.isoformat(),
                "end_date": (far + timedelta(days=1)).isoformat(),
            }

    result, _ = ask(monkeypatch, llm)

    dates = f"{far}, {far + timedelta(days=1)}"
    assert result["answer"].startswith(f"Bu tarixlər üçün proqnoz yoxdur: {dates}.")
    assert result["service_notes"][0]["status"] == "partial"


def test_weather_question_with_the_api_down_gives_no_invented_weather(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(FORECAST, "status", 503)
    day = {"city": "Gabala", "start_date": START.isoformat(), "end_date": START.isoformat()}
    llm = question_llm(call("get_weather", day, "q1"), AIMessage("Sabah 15° və günəşli olacaq."))

    result, _ = ask(monkeypatch, llm, "Qəbələdə sabah hava necə olacaq?")

    assert result["answer"] == "Hava proqnozu alınmadı (Open-Meteo əlçatan deyil)."
    assert result["status"] == "done" and result["service_notes"][0]["service"] == "weather"


def test_weather_question_without_a_tool_call_is_not_answered_from_memory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    llm = question_llm(AIMessage("Sabah Qəbələdə 15° olacaq."))
    result, _ = ask(monkeypatch, llm, "Qəbələdə sabah hava?")
    assert "15" not in result["answer"] and "yalnız proqnozdan" in result["answer"]


def test_weather_question_with_a_forecast_keeps_its_numbers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    day = {"city": "Gabala", "start_date": START.isoformat(), "end_date": START.isoformat()}
    llm = question_llm(call("get_weather", day, "q1"), AIMessage("Sabah 12° olacaq (Open-Meteo)."))
    result, _ = ask(monkeypatch, llm, "Qəbələdə sabah hava?")
    assert (result["answer"], result["service_notes"]) == ("Sabah 12° olacaq (Open-Meteo).", [])


def test_service_notes_do_not_follow_into_the_next_question(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(FORECAST, "status", 503)
    llm = planning_llm()
    _, graph = ask(monkeypatch, llm)
    llm.structured["ParsedRequest"] = [parsed(**NO_TRIP, intent="question")]
    llm.chat.append(AIMessage("650 AZN"))
    result, _ = ask(monkeypatch, llm, "otel neçəyədir?", graph)
    assert (result["answer"], result["service_notes"]) == ("650 AZN", [])


def test_partial_forecast_only_removes_facts_about_the_missing_day() -> None:
    start = date(2026, 12, 4)
    text = (
        "**4 dekabr 2026** · 🌧️ maks. 7.8°\n09:30 Qız Qalası\n"
        "**5 dekabr 2026** · ☀️ maks. 20°\nGünəşli olacaq. Gözəl gündür.\n10:00 Rain Cafe"
    )

    cleaned = remove_weather_facts(text, {date(2026, 12, 5)}, start, 2)

    assert "🌧️ maks. 7.8°" in cleaned and "20°" not in cleaned and "Günəşli" not in cleaned
    assert "**5 dekabr 2026**" in cleaned and "Gözəl gündür." in cleaned
    assert "10:00 Rain Cafe" in cleaned  # a place name in a schedule row


@pytest.mark.parametrize(
    "fact",
    [
        "It will be 15 degrees.",
        "Temperatur 15 dərəcə olacaq.",
        "Güclü külək gözlənilir.",
        "Expect rain in the evening.",
        "There is a 40% chance of showers.",
        "Qar yağacaq.",
        "Cloudy and windy.",
    ],
)
def test_weather_facts_are_removed(fact: str) -> None:
    assert remove_weather_facts(f"Plan hazırdır. {fact} Uğurlar!") == "Plan hazırdır. Uğurlar!"


def test_weather_status_values() -> None:
    days = [date(2026, 12, 4), date(2026, 12, 5)]
    both = {"days": [{"date": "2026-12-04"}, {"date": "2026-12-05"}]}
    assert weather_status(both, days)["status"] == "ok"
    one = {"days": [{"date": "2026-12-04"}], "out_of_horizon_dates": ["2026-12-05"]}
    assert weather_status(one, days) == {"status": "partial", "missing_dates": ["2026-12-05"]}
    for nothing in (None, {"days": []}):
        assert weather_status(nothing, days)["status"] == "unavailable"
    assert service_notes({"status": "ok", "missing_dates": []}, {"status": "ok"}) == []
