# AI Travel Planner

A LangGraph agent that turns a travel request (Azerbaijani or English) into a validated,
budget-compliant, weather-aware, day-by-day itinerary.

> Work in progress. See `AI_TRAVEL_PLANNER_PLAN.md` for the build plan and `docs/PROGRESS.md` for status.

## Setup (macOS)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
pytest -q
```
