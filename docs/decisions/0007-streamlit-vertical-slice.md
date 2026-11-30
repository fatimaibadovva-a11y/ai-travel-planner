# 0007 — Streamlit vertical slice first, lean tests, production roadmap

- **Status:** Accepted (2026-11-30)
- **Decided by:** developer

## Context
After T2.2 the project has a solid domain model and database layer (143 tests), but nothing the developer
can run and see yet. In the original order the agent appears only at CHECKPOINT 4 and the UI in Phase 7.
The developer wants to see a working agent in Streamlit early to demonstrate it for the course, and plans to take the product to production later. Streamlit is the course demo UI only; it is not the commercial product UI.

## Decision
1. **Vertical slice next.** Build Milestone S (S1–S5) right after T2.2: one city, `get_weather`, `search_places`,
   Anthropic LLM, a minimal LangGraph graph, `api.plan_trip`, and a Streamlit app. Each step builds the real module
   from the target layout, so the remaining tasks extend it rather than replace it.
2. **Lean tests.** Per function: the main happy path plus the 1–2 most important failure cases. Product rules
   from CLAUDE.md §5 always get a test. Existing tests stay.
3. **Phase 8 — Production readiness** is added to the plan as a roadmap only: provider licences, hosted
   backend with cost caps, PostgreSQL, auth, monitoring, privacy, and a separate product UI (not Streamlit).

## Consequences
- The developer can run `streamlit run app/streamlit_app.py` after CHECKPOINT S.
- Routes, budget, optimization, partial updates and multi-city are still built, after the slice, in plan order.
- The slice shows a visible note that cost and budget checks are not implemented yet, so it is never presented
  as a budget-validated plan.
- Commercial use of the free Open-Meteo, public OSRM demo and free FX APIs must be re-checked before production (Phase 8).
