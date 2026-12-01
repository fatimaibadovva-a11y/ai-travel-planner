# ADR 0001 — Align the build plan with the course materials

- **Status:** Accepted
- **Date:** 2026-11-30
- **Sources:** course notebooks `ders_2.ipynb` (tools, failure demos F1–F9), `ai_agents_lesson4_memory.ipynb`,
  `ai_agents_lesson5_rag.ipynb`, `ai_agents_lesson6_building_agents.ipynb`, `ai_agents_lesson8_langgraph.ipynb`

## Context

The AI Travel Planner is also the course assignment. The course notebooks teach specific LangGraph,
tool-design, memory, RAG and agent-design patterns. The build plan should use those patterns where they fit,
without changing any previously agreed decision (stack, layers, provider interfaces, limits).

## Decision

We adopt the following patterns. None of them changes an agreed technical decision.

| # | Pattern (lesson) | Where it applies |
|---|---|---|
| 1 | Model names come only from config. `claude-sonnet-4-5`, used in every notebook, reached end-of-life on 2026-11-30 | T4.1, T6.2, Definition of done |
| 2 | State reducers (`Annotated[list, operator.add]`) for list fields written by parallel branches (L8 §2) | T4.2 |
| 3 | `with_structured_output` for intent routing; conditional edges instead of `if` chains (L6 §3, L8 §7) | T4.4 |
| 4 | Evaluator–optimizer loop with a hard cap of 3 rounds via a conditional edge (L6 §6, L8 §8) | T4.5 |
| 5 | Explicit `recursion_limit`; catch `GraphRecursionError` and return a safe response (L8 §4) | T4.5, `limits.py` |
| 6 | `SqliteSaver` checkpointer + `thread_id` for short-term memory (L8 §5, L4) | T4.5 |
| 7 | `interrupt()` / `Command(resume=...)` for user approval of wider partial-update changes; no side effects before `interrupt()` because the node re-runs on resume (L8 §6) | T4.4, T4.6, T7.1 |
| 8 | `stream_mode="updates"` for the progress panel (L8 §3) | T4.6, T7.1 |
| 9 | Custom `StateGraph`, not `create_agent`, because we need routing, validation and approval steps (L8 §9) | T4.5 |
| 10 | Five-part system prompt: role, goal, rules, when to stop, when to hand back (L6 §1) | T4.3 |
| 11 | Simplest design that works: one orchestrator graph, no multi-agent system; pass full context to sub-steps (L6 §8) | Architecture |
| 12 | Tool design: clear names/descriptions, correct schema types, actionable errors, explicit "not found", compact outputs (L2 F2–F5, F7) | Phase 3 |
| 13 | Failure modes F1, F2, F3, F5, F6, F9 become test cases (L2 Part 2) | T5.1 |
| 14 | Retrieved/tool/DB text is data, not instructions (L2 F9, L4 §6b, L5 §6c) | T4.3, T5.1 |
| 15 | Frankfurter (L2 Demo 2) is ECB-based and does not cover AZN; D3 stays open and needs a source with AZN | D3 |
| 16 | No vector RAG in the MVP: places, prices, coordinates and routes are structured data (L5). Document RAG with multilingual embeddings (e.g. `bge-m3`) is a future feature | [F] |
| 17 | Long-term memory stays a future feature; when added, store only facts the user stated, and let users view and delete them (L4) | [F] |

## Not adopted

- Read-only LLM-written SQL tool (L2 Demo 3): conflicts with "never execute LLM-generated SQL". We use repositories with parameterized queries.
- Raw `anthropic` SDK tool loop (`run_agent`): we use LangChain chat models behind `LLMProvider` so models are swappable for the comparison phase.

## Consequences

- New dependencies: `langchain-anthropic`, `langgraph-checkpoint-sqlite`.
- State gains `progress_events`; the public API gains `resume_trip(thread_id, decision)`.
- The eval dataset gains failure-mode cases from lesson 2.
