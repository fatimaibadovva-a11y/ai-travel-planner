# 0005 — Hybrid tool selection: graph-driven planning, LLM tool-calling for questions

- **Status:** Accepted (2026-11-30)
- **Resolves:** open question Q1 in `docs/architecture.md`

## Context
The planner must guarantee budget compliance and byte-identical untouched days, which favours a fixed, graph-driven pipeline.
Phase 6 must also measure each model's *tool selection accuracy* and *parameter accuracy*, which needs places where the
model itself chooses tools.

Options: A) graph-driven only; B) hybrid; C) LLM tool-calling everywhere (ReAct loop).

## Decision
Option **B (hybrid)**:

- **Planning, partial updates and weather replans stay graph-driven.** The graph decides which tool runs. The LLM only
  extracts structured arguments and chooses places from retrieved candidates.
- **`answer_question` is a bounded tool-calling loop** (LangChain `bind_tools`) over **read-only** tools:
  `get_weather`, `search_places`, `calculate_route`, `convert_currency`.
  - It has no tools that change the itinerary, cost or trip state.
  - It shares the per-run tool-call limit and has its own cap (default 6 calls per question).
  - Tool results are data, not instructions. Numbers in the answer must come from tool results.

## Consequences
- The budget and partial-update guarantees are unaffected, because no LLM-chosen tool can modify the plan.
- The evaluation dataset needs question cases with an `expected_tool_sequence` (e.g. "Will it rain in Gabala on
  Saturday?" → `get_weather`) so that tool selection and parameter accuracy are measurable per model.
- Extraction accuracy in `extract_intent` is reported as parameter accuracy for the graph-driven paths.
- Tools must have clear "when to use" descriptions, because the model now chooses among them (ADR-0001 #12).
