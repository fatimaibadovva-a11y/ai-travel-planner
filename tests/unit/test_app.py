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
            "hotel": {"name": "Mirage Inn", "price_range": "60-80 AZN"},
            "days": [
                {
                    "day_number": 1,
                    "date": "2026-12-12",
                    "items": [
                        {
                            "time_slot": "morning",
                            "name": "Maiden Tower",
                            "category": "attraction",
                            "indoor_outdoor": "mixed",
                            "price_range": "10-15 AZN",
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


def test_app_renders_the_request_form() -> None:
    app = AppTest.from_file(str(APP), default_timeout=60).run()

    assert not app.exception
    assert app.title[0].value == "🧳 AI Travel Planner"
    assert app.text_area[0].label == "Səfər sorğusu"


def test_app_renders_a_plan_in_azerbaijani_with_readable_steps() -> None:
    app = AppTest.from_file(str(APP), default_timeout=60)
    app.session_state["result"] = RESULT
    app.session_state["steps"] = ["node:parse_request", "tool:get_weather"]
    app.run()

    assert not app.exception
    assert [tab.label for tab in app.tabs] == ["1-ci gün"]
    assert "Agentin addımları" in [e.label for e in app.expander]
    text = "".join(m.value for m in app.markdown)
    assert "otel: Four Seasons → Mirage Inn" in text
    assert "Hava proqnozu alınır (Open-Meteo)" in text


def test_app_switches_the_whole_interface_to_english() -> None:
    app = AppTest.from_file(str(APP), default_timeout=60)
    app.session_state["result"] = RESULT
    app.session_state["steps"] = ["node:parse_request", "tool:get_weather"]
    app.session_state["ui_lang"] = "en"
    app.run()

    assert not app.exception
    assert app.text_area[0].label == "Trip request"
    assert [tab.label for tab in app.tabs] == ["Day 1"]
    assert "Agent steps" in [e.label for e in app.expander]
    text = "".join(m.value for m in app.markdown)
    assert "hotel: Four Seasons → Mirage Inn" in text
    assert "Getting the weather forecast (Open-Meteo)" in text
    assert "Agentin" not in text and "Səfər sorğusu" not in text
