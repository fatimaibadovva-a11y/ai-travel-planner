"""Smoke tests: the Streamlit app renders without errors (no agent call)."""

from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = Path(__file__).parents[2] / "app.py"

RESULT = {
    "status": "done",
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
        "fix_round": 1,
        "fix_log": ["hotel: Four Seasons → Mirage Inn"],
    },
}


MESSAGES = [
    {"role": "user", "content": "2 günlük Bakı səfəri"},
    {
        "role": "assistant",
        "content": "Plan hazırdır.",
        "steps": ["node:parse_request", "tool:get_weather"],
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
