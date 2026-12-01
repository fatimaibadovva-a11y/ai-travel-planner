"""Smoke test: the Streamlit app renders its first screen without errors (no agent call)."""

from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = Path(__file__).parents[2] / "app.py"


def test_app_renders_the_request_form() -> None:
    app = AppTest.from_file(str(APP), default_timeout=60).run()

    assert not app.exception
    assert app.title[0].value == "🧳 AI Travel Planner"
    assert app.text_area[0].label.startswith("Səfər sorğusu")
