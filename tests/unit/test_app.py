"""Smoke tests: the Streamlit app renders without errors (no agent call)."""

import sqlite3
from pathlib import Path
from typing import Any

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from travel_planner import api
from travel_planner.db.seed import SeedError

APP = Path(__file__).parents[2] / "app.py"


@pytest.fixture(autouse=True)
def demo_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Local defaults (no gate), a fresh DB path and no real .env values for the demo settings."""
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "data" / "app.db"))
    monkeypatch.setenv("DEMO_PASSWORD", "")
    monkeypatch.setenv("MAX_REQUESTS_PER_SESSION", "")
    monkeypatch.setenv("ALLOWED_MODELS", "")
    st.cache_resource.clear()
    return tmp_path / "data" / "app.db"


RESULT = {
    "status": "done",
    "intent": "plan",
    "answer": "Plan hazırdır.",
    "pending_approval": None,
    "data": {
        "trip": {"budget": "800.00"},
        "plan": {
            "hotel": {"name": "Mirage Inn", "price": "~80 AZN / gecə"},
            "days": [
                {
                    "day_number": 1,
                    "date": "2026-12-12",
                    "header": "12 dekabr 2026, şənbə · ☀️ maks. 9.2° / min. 1.0°",
                    "day_total": "~135.00 AZN",
                    "items": [
                        {
                            "time": "09:30–10:30",
                            "name": "Maiden Tower",
                            "category": "attraction",
                            "indoor_outdoor": "mixed",
                            "price": "~30 AZN (2 nəfər)",
                        }
                    ],
                }
            ],
        },
        "weather": {"source": "Open-Meteo", "fetched_at": "now", "days": []},
        "cost": {
            "accommodation": "80",
            "meals": "100",
            "activities": "30",
            "transport": "5",
            "total": "215",
            "currency": "AZN",
            "items": [
                {
                    "category": "meals",
                    "description": "3 meals/day",
                    "amount": "100",
                    "place_id": None,
                }
            ],
        },
        "budget_check": {
            "within_budget": True,
            "remaining": "585",
            "excess": "0",
            "currency": "AZN",
        },
        "budget_note": "Büdcəyə Bakı şəhərinə gediş-gəliş daxil deyil.",
        "fix_round": 1,
        "fix_log": ["hotel: Four Seasons → Mirage Inn"],
    },
}


MESSAGES = [
    {"role": "user", "content": "2 günlük Bakı səfəri"},
    {
        "role": "assistant",
        "content": "Plan hazırdır.",
        "steps": ["node:parse_request", "tool:list_cities", "tool:get_weather"],
        "status": "done",
    },
]


def run_app(lang: str = "az", with_plan: bool = True) -> AppTest:
    app = AppTest.from_file(str(APP), default_timeout=60)
    app.session_state["ui_lang"] = lang
    if with_plan:
        app.session_state["messages"] = MESSAGES
        app.session_state["result"] = RESULT
    return app.run()


def all_markdown(app: AppTest) -> str:
    return "".join(m.value for m in app.markdown)


def test_empty_chat_shows_welcome_examples_and_the_chat_input() -> None:
    app = run_app(with_plan=False)

    assert not app.exception
    assert app.title[0].value == "🧳 AI Travel Planner"
    assert app.chat_input[0].placeholder == "Səfər sorğunuzu yazın…"
    assert "Salam!" in all_markdown(app)
    assert any(b.label.startswith("3 günlük Qəbələ") for b in app.button)


def test_chat_shows_messages_steps_and_the_plan_in_azerbaijani() -> None:
    app = run_app("az")

    assert not app.exception
    assert [m.name for m in app.chat_message] == ["assistant", "user", "assistant"]
    assert [tab.label for tab in app.tabs] == ["1-ci gün"]
    assert "Agentin addımları" in [e.label for e in app.expander]
    text = all_markdown(app)
    assert "Plan hazırdır." in text
    assert "otel: Four Seasons → Mirage Inn" in text
    assert "12 dekabr 2026, şənbə" in text and "Günün cəmi: ~135.00 AZN" in text
    assert {m.label: m.value for m in app.metric}["Qalır"] == "585 AZN"
    assert "Hava proqnozu alınır (Open-Meteo)" in text
    assert "Şəhərlərin siyahısı alınır" in text
    assert "gediş-gəliş daxil deyil" in app.info[0].value
    assert app.chat_input[0].placeholder.startswith("Sual verin")


def test_app_switches_the_whole_interface_to_english() -> None:
    app = run_app("en")

    assert not app.exception
    assert [tab.label for tab in app.tabs] == ["Day 1"]
    assert "Agent steps" in [e.label for e in app.expander]
    text = all_markdown(app)
    assert "hotel: Four Seasons → Mirage Inn" in text
    assert "Getting the weather forecast (Open-Meteo)" in text
    assert "Agentin" not in text and "Salam!" not in text
    assert app.chat_input[0].placeholder.startswith("Ask a question")


def test_approval_buttons_appear_while_a_day_change_waits() -> None:
    app = AppTest.from_file(str(APP), default_timeout=60)
    app.session_state["messages"] = [
        *MESSAGES,
        {"role": "user", "content": "ikinci günü dəyiş"},
        {"role": "assistant", "content": "", "steps": ["node:waiting"], "status": "needs_approval"},
    ]
    app.session_state["result"] = {
        **RESULT,
        "status": "needs_approval",
        "answer": "",
        "pending_approval": {"day_number": 2, "new_day": ["morning: Carpet Museum"]},
    }
    app.run()

    assert not app.exception
    assert {"Təsdiq et", "İmtina"} <= {b.label for b in app.button}
    assert "səhər: Carpet Museum" in "".join(w.value for w in app.warning)
    assert "hesablana bilmədi" in "".join(c.value for c in app.caption)  # no cost in this payload


@pytest.mark.parametrize(
    ("lang", "within", "texts"),
    [
        ("az", False, ["900.00 AZN", "+120.50 AZN", "büdcəni aşır"]),
        ("en", True, ["900.00 AZN", "+120.50 AZN", "fits the budget"]),
    ],
)
def test_approval_card_shows_the_cost_impact(lang: str, within: bool, texts: list[str]) -> None:
    app = AppTest.from_file(str(APP), default_timeout=60)
    app.session_state["ui_lang"] = lang
    app.session_state["messages"] = [
        *MESSAGES,
        {"role": "assistant", "content": "", "steps": [], "status": "needs_approval"},
    ]
    app.session_state["result"] = {
        **RESULT,
        "status": "needs_approval",
        "pending_approval": {
            "day_number": 2,
            "new_day": ["morning: Carpet Museum"],
            "new_total": "900.00",
            "difference": "120.50",
            "within_budget": within,
            "currency": "AZN",
        },
    }
    app.run()

    assert not app.exception
    shown = " ".join(box.value for box in (*app.info, *app.error))
    assert all(text in shown for text in texts)
    assert len(app.error) == (0 if within else 1)


@pytest.mark.parametrize(
    ("ui_lang", "request_lang", "text"),
    [
        ("az", "az", "Daha ucuz alternativ tapılmadı"),
        ("az", "en", "No cheaper alternative found"),  # the request language wins
    ],
)
def test_exhausted_fixer_explains_why_nothing_changed(
    ui_lang: str, request_lang: str, text: str
) -> None:
    app = AppTest.from_file(str(APP), default_timeout=60)
    app.session_state["ui_lang"] = ui_lang
    app.session_state["messages"] = MESSAGES
    app.session_state["result"] = {
        **RESULT,
        "language": request_lang,
        "data": {**RESULT["data"], "fix_round": 1, "fix_log": []},
    }
    app.run()

    assert not app.exception
    assert text in all_markdown(app) and "Four Seasons → Mirage Inn" not in all_markdown(app)
    assert text not in all_markdown(run_app(ui_lang))  # a filled fix_log keeps its list


@pytest.mark.parametrize(
    ("intent", "status", "shown"),
    [
        ("plan", "done", True),
        ("update_day", "done", False),  # a day change shows only the changed day
        ("update_day", "needs_approval", False),  # the approval card, no plan below it
        ("question", "done", False),
        ("other", "done", False),
        ("plan", "needs_input", False),
        ("plan", "error", False),
        (None, "done", False),
    ],
)
def test_plan_is_rendered_only_for_plan_turns(intent: str | None, status: str, shown: bool) -> None:
    app = AppTest.from_file(str(APP), default_timeout=60)
    app.session_state["messages"] = [*MESSAGES[:-1], {**MESSAGES[-1], "status": status}]
    app.session_state["result"] = {**RESULT, "intent": intent, "status": status}
    app.run()

    assert not app.exception
    assert bool(app.tabs) is shown and bool(app.metric) is shown
    assert ("🏨 Mirage Inn" in all_markdown(app)) is shown
    assert app.chat_input[0].placeholder.startswith("Sual verin")  # the thread still has a plan


OVER = {
    "status": "over",
    "budget": "100.00",
    "excess": "115.00",
    "currency": "AZN",
    "message": "Büdcəyə uyğun plan tapılmadı: 115.00 AZN artıq.",
}


@pytest.mark.parametrize(
    ("status", "verdict", "box", "text"),
    [
        ("over_budget", OVER, "error", "**115.00 AZN** artıq"),
        ("done", {"status": "within", "remaining": "585.00", "currency": "AZN"}, "success", "585"),
        ("budget_unchecked", {"status": "unchecked", "message": "YOX"}, "warning", "YOX"),
    ],
)
def test_budget_verdict_box_and_label(
    status: str, verdict: dict[str, str], box: str, text: str
) -> None:
    app = AppTest.from_file(str(APP), default_timeout=60)
    app.session_state["messages"] = [*MESSAGES[:-1], {**MESSAGES[-1], "status": status}]
    app.session_state["result"] = {**RESULT, "status": status, "budget_verdict": verdict}
    app.run()

    assert not app.exception
    assert text in getattr(app, box)[0].value and app.tabs  # the plan is still shown
    labels = [s.value for s in app.subheader]
    assert ("Büdcəni aşan ən ucuz variant" in labels) is (status == "over_budget")
    cost_table = app.dataframe[-1].value
    assert ("Büdcə / Artıq xərc" in set(cost_table["kateqoriya"])) is (status == "over_budget")


def test_service_notes_are_banners_and_missing_weather_has_no_icon() -> None:
    notes = [
        {
            "service": "weather",
            "status": "unavailable",
            "message_az": "HAVA YOX",
            "message_en": "x",
        },
        {"service": "routing", "status": "fallback", "message_az": "OSRM YOX", "message_en": "y"},
    ]
    day = {**RESULT["data"]["plan"]["days"][0], "header": "12 dekabr · Hava: proqnoz yoxdur"}
    data = {
        **RESULT["data"],
        "plan": {**RESULT["data"]["plan"], "days": [day]},
        "weather": None,
        "cost": {
            **RESULT["data"]["cost"],
            "transport_approximate": True,
            "items": [
                {"category": "transport", "description": "taksi", "amount": "5", "place_id": None}
            ],
        },
    }
    app = AppTest.from_file(str(APP), default_timeout=60)
    app.session_state["messages"] = MESSAGES
    app.session_state["result"] = {**RESULT, "data": data, "service_notes": notes}
    app.run()

    assert not app.exception
    assert app.warning[0].value == "HAVA YOX" and app.info[0].value == "OSRM YOX"
    text = all_markdown(app) + "".join(c.value for c in app.caption)
    assert "Hava: proqnoz yoxdur" in text
    assert "Open-Meteo ·" not in text and "Yağış ehtimalı" not in text
    assert app.dataframe[-1].value["izah"][0] == "taksi (≈ təxmini)"


@pytest.mark.parametrize("status", ["done", "over_budget"])
def test_plan_with_a_real_forecast_renders_down_to_the_cost_table(status: str) -> None:
    """The weather part must not overwrite the budget verdict (it crashed the page once)."""
    forecast = {
        "date": "2026-12-12",
        "temp_max_c": 9.2,
        "temp_min_c": 1.0,
        "precipitation_probability": 13,
        "weather_code": 1,
        "is_bad_weather": False,
    }
    weather = {"source": "Open-Meteo", "fetched_at": "now", "days": [forecast]}
    within = {"status": "within", "remaining": "585.00", "currency": "AZN"}
    app = AppTest.from_file(str(APP), default_timeout=60)
    app.session_state["messages"] = [*MESSAGES[:-1], {**MESSAGES[-1], "status": status}]
    app.session_state["result"] = {
        **RESULT,
        "status": status,
        "data": {**RESULT["data"], "weather": weather},
        "budget_verdict": within if status == "done" else OVER,
    }
    app.run()

    assert not app.exception
    assert len(app.chat_input) == 1  # below the plan: missing when the page crashes
    cost_table = app.dataframe[-1].value
    assert "izah" in cost_table and "13%" in "".join(c.value for c in app.caption)
    assert ("Büdcə / Artıq xərc" in set(cost_table["kateqoriya"])) is (status == "over_budget")


def test_day_change_error_is_a_warning_in_the_interface_language() -> None:
    app = AppTest.from_file(str(APP), default_timeout=60)
    app.session_state["messages"] = MESSAGES
    error = {"az": "Gün 2 dəyişdirilə bilmədi.", "en": "Could not change day 2."}
    app.session_state["result"] = {**RESULT, "intent": "update_day", "day_change_error": error}
    app.run()

    assert not app.exception and app.warning[0].value == "Gün 2 dəyişdirilə bilmədi."
    assert "Gün 2 dəyişdirilə bilmədi." not in all_markdown(app)  # shown once, as the warning
    assert not app.tabs  # no plan under a failed change


@pytest.mark.parametrize(
    ("kind", "expander"),
    [("day_updated", True), ("day_rejected", False), ("text", False)],
)
def test_after_a_day_change_only_the_answer_and_a_collapsed_full_plan(
    kind: str, expander: bool
) -> None:
    app = AppTest.from_file(str(APP), default_timeout=60)
    answer = "2-ci gün yeniləndi. Yeni cəm: 215 AZN."
    app.session_state["messages"] = [*MESSAGES[:-1], {**MESSAGES[-1], "content": answer}]
    app.session_state["result"] = {
        **RESULT,
        "intent": "update_day",
        "result_kind": kind,
        "answer": answer,
    }
    app.run()

    assert not app.exception and answer in all_markdown(app)
    assert ("Bütün plan" in [e.label for e in app.expander]) is expander
    assert not app.metric or expander  # the cost metrics only inside the collapsed full plan


def test_approval_card_shows_the_old_and_the_new_day_without_the_plan() -> None:
    app = AppTest.from_file(str(APP), default_timeout=60)
    app.session_state["messages"] = [
        *MESSAGES,
        {"role": "assistant", "content": "", "steps": [], "status": "needs_approval"},
    ]
    app.session_state["result"] = {
        **RESULT,
        "intent": "update_day",
        "status": "needs_approval",
        "result_kind": "approval",
        "pending_approval": {
            "day_number": 2,
            "action": "remove",
            "old_day": ["lunch: Sədəf", "dinner: Firuzə"],
            "new_day": ["dinner: Firuzə"],
            "new_total": "780.00",
            "difference": "-24.00",
            "within_budget": True,
            "currency": "AZN",
        },
    }
    app.run()

    assert not app.exception
    old = " ".join(box.value for box in app.info)
    assert "nahar: Sədəf" in old and "-24.00 AZN" in old
    assert "nahar" not in "".join(w.value for w in app.warning)  # the new day has no lunch
    assert not app.tabs  # no full plan under the card


# --- online demo ---------------------------------------------------------------------------------


def test_password_gate_hides_the_chat_until_the_password_is_right(
    demo_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEMO_PASSWORD", "şifrə-123")
    app = run_app(with_plan=False)

    assert not app.exception
    assert len(app.chat_input) == 0 and len(app.text_input) == 1
    assert not demo_env.exists()  # nothing is prepared behind the gate

    app.text_input[0].input("wrong").run()
    assert len(app.chat_input) == 0 and "Wrong password" in app.error[0].value

    app.text_input[0].input("şifrə-123").run()
    assert len(app.chat_input) == 1 and len(app.text_input) == 0


def test_no_password_means_no_gate() -> None:
    app = run_app(with_plan=False)

    assert len(app.chat_input) == 1 and len(app.text_input) == 0


@pytest.mark.parametrize(("lang", "text"), [("az", "2 sorğu limitinə"), ("en", "limit of 2")])
def test_request_limit_stops_before_the_agent(
    lang: str, text: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, str]] = []

    def fake_plan(request: str, thread: str, model_key: str):  # type: ignore[no-untyped-def]
        calls.append((request, model_key))
        yield {"type": "result", "result": {"status": "done", "answer": "ok", "data": {}}}

    monkeypatch.setattr(api, "plan_trip", fake_plan)
    monkeypatch.setenv("MAX_REQUESTS_PER_SESSION", "2")
    app = run_app(lang, with_plan=False)

    for request in ("one", "two"):
        app.chat_input[0].set_value(request).run()
    assert not app.warning
    app.chat_input[0].set_value("three").run()

    assert text in app.warning[0].value
    assert calls == [("one", "MODEL_SECOND"), ("two", "MODEL_SECOND")]  # the cheapest model


def test_only_allowed_models_are_offered(monkeypatch: pytest.MonkeyPatch) -> None:
    assert list(api.demo_models()) == ["MODEL_SECOND"]

    monkeypatch.setenv("ALLOWED_MODELS", "model_claude, MODEL_SECOND, MODEL_UNKNOWN")
    assert list(api.demo_models()) == ["MODEL_SECOND", "MODEL_CLAUDE"]


def test_first_start_creates_and_seeds_the_database(demo_env: Path) -> None:
    run_app(with_plan=False)

    conn = sqlite3.connect(demo_env)
    assert conn.execute("SELECT count(*) FROM places").fetchone()[0] >= 54
    conn.close()
    assert [p.name for p in demo_env.parent.iterdir()] == ["app.db"]  # no temporary file left
    assert api.prepare_database(Path("unused")) is False  # an existing database is not touched


def test_failed_bootstrap_leaves_no_database(demo_env: Path, tmp_path: Path) -> None:
    with pytest.raises(SeedError):
        api.prepare_database(tmp_path / "no-seed-files")

    assert not demo_env.exists() and list(demo_env.parent.iterdir()) == []


AZ_UI_WORDS = ("Təsdiq", "İmtina", "indi belədir", "yeni plan", "Yağış", "Cəm", "Xərclər")


def approval_turn(answer_lang: str) -> dict[str, Any]:
    return {
        **RESULT,
        "intent": "update_day",
        "language": answer_lang,
        "status": "needs_approval",
        "result_kind": "approval",
        "answer": "",
        "pending_approval": {
            "day_number": 1,
            "action": "replace",
            "old_day": ["morning: Maiden Tower"],
            "new_day": ["morning: Carpet Museum"],
            "new_total": "900.00",
            "difference": "10.00",
            "within_budget": True,
            "currency": "AZN",
        },
    }


def rendered_text(app: AppTest) -> str:
    boxes = (*app.markdown, *app.info, *app.warning, *app.error, *app.caption)
    return " ".join(str(b.value) for b in boxes) + " ".join(b.label for b in app.button)


def test_an_english_answer_in_an_azerbaijani_ui_is_english_everywhere() -> None:
    app = AppTest.from_file(str(APP), default_timeout=60)
    app.session_state["ui_lang"] = "az"
    app.session_state["messages"] = [
        {"role": "user", "content": "Change day 1"},
        {"role": "assistant", "content": "", "steps": [], "status": "needs_approval", "lang": "en"},
    ]
    app.session_state["result"] = approval_turn("en")
    app.run()

    assert not app.exception
    assert {"Approve", "Reject"} <= {b.label for b in app.button}
    answer = rendered_text(app).split("Change day 1", 1)[1]  # after the welcome text
    assert "The new day is ready" in answer and "Day 1 now:" in answer
    assert not any(word in answer for word in AZ_UI_WORDS)
    assert app.chat_input[0].placeholder.startswith("Ask a question")  # the conversation is EN


def test_the_next_azerbaijani_answer_is_azerbaijani_and_old_answers_keep_theirs() -> None:
    app = AppTest.from_file(str(APP), default_timeout=60)
    app.session_state["ui_lang"] = "en"
    app.session_state["messages"] = [
        {"role": "user", "content": "Plan 2 days in Baku"},
        {"role": "assistant", "content": "Plan is ready.", "steps": [], "status": "done",
         "lang": "en"},
        {"role": "user", "content": "1-ci günü dəyiş"},
        {"role": "assistant", "content": "", "steps": [], "status": "needs_approval", "lang": "az"},
    ]  # fmt: skip
    app.session_state["result"] = approval_turn("az")
    app.run()

    assert not app.exception
    assert {"Təsdiq et", "İmtina"} <= {b.label for b in app.button}
    shown = rendered_text(app)
    assert "Yeni gün hazırdır" in shown and "Plan is ready." in shown
    assert "Approve" not in shown and "The new day is ready" not in shown


def test_a_hotel_change_card_talks_about_the_hotel_not_a_new_day() -> None:
    app = AppTest.from_file(str(APP), default_timeout=60)
    app.session_state["ui_lang"] = "az"
    app.session_state["messages"] = [
        {"role": "user", "content": "oteli dəyiş"},
        {"role": "assistant", "content": "", "steps": [], "status": "needs_approval", "lang": "az",
         "action": "change_hotel"},
    ]  # fmt: skip
    turn = approval_turn("az")
    turn["pending_approval"].update(
        action="change_hotel", old_day=["Karvan Motel"], new_day=["Hill Chalet Hotel Gabala"]
    )
    app.session_state["result"] = turn
    app.run()

    assert not app.exception
    shown = rendered_text(app)
    assert "Yeni otel təklifi hazırdır" in shown and "Yeni otel:" in shown
    assert "Yeni gün hazırdır" not in shown


@pytest.mark.parametrize("button", ["Təsdiq et", "İmtina"])
def test_the_hotel_intro_line_stays_after_the_user_answers(
    monkeypatch: pytest.MonkeyPatch, button: str
) -> None:
    turn = approval_turn("az")
    turn["pending_approval"].update(
        action="change_hotel", old_day=["Karvan Motel"], new_day=["Hill Chalet Hotel Gabala"]
    )
    answered = {**RESULT, "language": "az", "answer": "Hazırdır.", "result_kind": "text"}
    monkeypatch.setattr(api, "plan_trip", lambda *args: iter([{"type": "result", "result": turn}]))
    monkeypatch.setattr(
        api, "approve_update", lambda *args: iter([{"type": "result", "result": answered}])
    )
    app = AppTest.from_file(str(APP), default_timeout=60)
    app.session_state["ui_lang"] = "az"
    app.run()
    app.chat_input[0].set_value("oteli dəyiş").run()

    next(b for b in app.button if b.label == button).click().run()

    assert not app.exception
    shown = rendered_text(app)
    assert "Hazırdır." in shown
    assert "Yeni otel təklifi hazırdır" in shown and "Yeni gün hazırdır" not in shown
