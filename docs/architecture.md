# Architecture — AI Travel Planner

- **Status:** Draft for CHECKPOINT 1
- **Last updated:** 2026-11-30
- **Related:** `docs/requirements.md` (FR-*/NFR-*), `docs/decisions/` (ADRs), `AI_TRAVEL_PLANNER_PLAN.md`

## 1. Overview

The planner is **one orchestrator graph** (a custom LangGraph `StateGraph`), not a multi-agent system (ADR-0001 #9, #11).
The graph decides the order of steps. The LLM is used only where language understanding or choice is needed:
understanding the request, choosing places from retrieved candidates, and writing short explanations.
Every number (weather, distance, price, total, exchange rate) comes from a tool or from deterministic Python.

```
 user text ──► understand ──► gather real data ──► build plan ──► compute & check ──► respond
               (LLM, typed)   (tools, parallel)    (LLM picks     (Python only:       (template for numbers,
                                                    place_ids)     routes, cost,        LLM for prose)
                                                                   budget, rules)
```

## 2. Layers

```
┌───────────────────────────────────────────────────────────────┐
│ app/            Streamlit UI (UI only)                        │
├───────────────────────────────────────────────────────────────┤
│ api.py          plan_trip · update_trip · resume_trip ·       │  ◄── the only entry point for UIs / CLI / eval
│                 export_ics                                    │
├───────────────────────────────────────────────────────────────┤
│ agent/          LangGraph graph, nodes, state, prompts, limits│
├───────────────────────────────────────────────────────────────┤
│ tools/          agent-facing wrappers + registry              │
│                 (Pydantic I/O, validation, logging, ToolError)│
├───────────────────────────────────────────────────────────────┤
│ services/       business logic: cost_estimator, budget_       │
│                 validator, optimizer, itinerary_builder, ics  │
├──────────────────────────────┬────────────────────────────────┤
│ db/repositories/  SQLite     │ providers/  weather · routing ·│
│ (parameterized SQL only)     │ currency · llm (ABC + impls)   │
├──────────────────────────────┴────────────────────────────────┤
│ domain/         Pydantic models (no imports from other layers)│
└───────────────────────────────────────────────────────────────┘
  observability/ (JSONL logger, run ids) and config.py (settings, provider factory) are usable by all layers.
```

**Import rules (NFR-17, NFR-18):**

- A layer imports only layers below it. `domain` imports nothing from `travel_planner`.
- Nothing outside `providers/` imports a concrete provider class. `config.py` builds providers from settings
  and passes them in (dependency injection), so tests can pass fakes.
- The backend (`api.py` and below) never imports Streamlit.

## 3. Public API

| Function | Purpose | Returns |
|----------|---------|---------|
| `plan_trip(request, thread_id)` | New request (free text or a structured form) | `PlanResult` |
| `update_trip(message, thread_id)` | A follow-up message on an existing trip: partial update, weather replan, question | `PlanResult` |
| `resume_trip(thread_id, decision)` | Answer a pending approval (`approve` / `reject`) after an `interrupt()` | `PlanResult` |
| `export_ics(thread_id)` | `.ics` bytes for the current itinerary | `bytes` or `ToolError` |

`PlanResult` holds: `status` (`complete` / `needs_input` / `needs_approval` / `infeasible` / `error`),
the rendered reply text, the current `Itinerary`, `CostBreakdown`, `ValidationResult`, the pending question or approval
request, and the list of progress events. Progress events are produced with `graph.stream(..., stream_mode="updates")`
so the UI can show steps live (FR-22).

`thread_id` identifies one trip conversation. The `SqliteSaver` checkpointer stores state per thread (FR-19).

## 4. Agent graph

### 4.1 Diagram

```mermaid
flowchart TD
    START([START]) --> detect_language --> extract_intent

    extract_intent -->|new_trip| check_missing
    extract_intent -->|partial_update| locate_target
    extract_intent -->|weather_replan| find_affected_days
    extract_intent -->|question| answer_question
    extract_intent -->|out_of_scope / injection| safe_response

    check_missing -->|missing essentials| ask_user
    check_missing -->|complete| resolve_destinations
    resolve_destinations -->|city not found| ask_user
    resolve_destinations -->|resolved| fetch_weather
    resolve_destinations -->|resolved| search_places
    fetch_weather --> build_itinerary
    search_places --> build_itinerary

    build_itinerary --> calculate_routes
    locate_target --> update_trip_day --> calculate_routes
    find_affected_days --> replan_days --> calculate_routes

    calculate_routes --> estimate_cost --> validate

    validate -->|valid| final_response
    validate -->|"over budget, rounds left"| optimize
    validate -->|"still invalid after 3 rounds"| final_response
    validate -->|"partial update breaks a global constraint"| request_approval
    optimize --> calculate_routes

    request_approval -->|approve| optimize
    request_approval -->|"reject (restore previous plan)"| final_response

    answer_question --> final_response
    ask_user --> END([END])
    final_response --> END
    safe_response --> END
```

### 4.2 Changes from the draft graph in the plan

| Change | Why |
|--------|-----|
| Added `resolve_destinations` before the parallel branch | Weather and place search need a known city (id, coordinates, timezone). An unknown name returns an actionable `ToolError` and the agent asks the user (NFR-24). |
| `optimize → calculate_routes → estimate_cost → validate` (not `optimize → validate`) | Optimization swaps places, so routes and costs must be recalculated before re-validating. |
| Added `answer_question` | The `question` intent had no path in the draft. |
| Approval is a separate node, `request_approval` | It contains only `interrupt()`. The node re-runs from the start on resume, so it must have no side effects (ADR-0001 #7). |
| `ask_user` ends the turn instead of using `interrupt()` | A missing-info answer is free text that arrives as a normal next message on the same thread. `interrupt()` is kept for yes/no approvals. |

### 4.3 Nodes

LLM nodes use `with_structured_output(<Pydantic schema>)`. If the output fails validation, the node retries
once with the validation error message, then returns a `ToolError` (`invalid_input`).

| Node | LLM? | Calls | Reads | Writes |
|------|------|-------|-------|--------|
| `detect_language` | No (letter heuristic, e.g. `ə ğ ı ş ç`); the LLM's `extract_intent` output is the fallback | — | `messages` | `language` |
| `extract_intent` | Yes → `IntentResult` (intent, language, extracted `TripRequestDraft` fields, update target) | — | `messages`, `trip_draft`, `itinerary` | `intent`, `trip_draft`, `update_target` |
| `check_missing` | No | — | `trip_draft` | `trip_request` or `pending_question` |
| `ask_user` | Yes (phrasing only) | — | `pending_question`, `language` | `messages` |
| `resolve_destinations` | No | cities repository | `trip_request` | `resolved_cities` or `errors` |
| `fetch_weather` | No | `get_weather` | `resolved_cities`, dates | `weather`, `errors`, `progress_events` |
| `search_places` | No | `search_places` | `resolved_cities`, preferences | `candidate_places`, `errors`, `progress_events` |
| `build_itinerary` | Yes → `ItineraryDraft` (place_ids, order, times per day) | — | `trip_request`, `candidate_places`, `weather` | `itinerary` (after checking that every `place_id` is in `candidate_places`) |
| `calculate_routes` | No | `calculate_route` (affected days only when updating) | `itinerary`, `affected_days` | `itinerary` (route legs), `errors` |
| `estimate_cost` | No | `estimate_cost`, `convert_currency` | `itinerary`, `trip_request` | `cost_breakdown` (full plan, always) |
| `validate` | No | `validate_budget` + rule checks | everything above | `validation` |
| `optimize` | No | `optimize_itinerary` | `itinerary`, `validation`, `candidate_places` | `itinerary`, `optimization_round += 1` |
| `locate_target` | No | — | `update_target`, `itinerary` | `affected_days`, `previous_itinerary` |
| `update_trip_day` | Yes → choice of replacement places for the target day only | `update_trip_day` | `itinerary`, `update_target`, `candidate_places` | `itinerary` (only the target day changed) |
| `find_affected_days` | No | `get_weather` | `itinerary`, stored `weather` | `affected_days`, `weather`, `previous_itinerary` |
| `replan_days` | Yes (like `update_trip_day`, for each affected day) | `search_places` (indoor-first) | `affected_days`, `candidate_places` | `itinerary` |
| `request_approval` | No | `interrupt()` only | `validation`, `previous_itinerary` | `pending_approval`; after resume: `approval_decision` |
| `answer_question` | Yes, bounded tool-calling loop (ADR-0005) | LLM chooses among read-only tools: `get_weather`, `search_places`, `calculate_route`, `convert_currency` (max 6 calls) | `messages`, `itinerary` | `messages` |
| `final_response` | Yes (short prose only) | — | itinerary, costs, weather, validation | `messages` (numbers inserted by templates, not by the LLM) |
| `safe_response` | No (template per language) | — | `intent`, `language` | `messages` |

**Partial-update guarantee (FR-16).** `update_trip_day` and `replan_days` build a new `Itinerary` with
`model_copy(update=...)`, reusing the untouched `ItineraryDay` objects unchanged (ADR-0004).
`calculate_routes` only touches `affected_days`, while `estimate_cost` always recalculates the whole plan.
A test compares the untouched days before and after with `==`.

**Global violation (FR-17).** If `validate` fails after a partial update, the graph does not optimize other days on its own.
It goes to `request_approval`. Approve → `optimize` may change other days. Reject → `itinerary = previous_itinerary`,
and `final_response` explains the conflict.

### 4.4 Routing conditions

| From | Condition (pure function of state) | To |
|------|-------------------------------------|----|
| `extract_intent` | `state.intent` | one of five branches |
| `check_missing` | `trip_request is None` | `ask_user` / `resolve_destinations` |
| `resolve_destinations` | any destination unresolved | `ask_user` / fan-out to `fetch_weather` + `search_places` |
| `validate` | `validation.is_valid` | `final_response` |
| `validate` | not valid, `mode == "update"` and the update caused the violation | `request_approval` |
| `validate` | over budget and `optimization_round < MAX_OPTIMIZATION_ROUNDS` | `optimize` |
| `validate` | otherwise | `final_response` with `status = infeasible` and suggestions (FR-14) |
| `request_approval` | `approval_decision` | `optimize` / `final_response` |

## 5. State schema

`AgentState` is a `TypedDict`. Domain values are the Pydantic models from `domain/` (immutable).

| Field | Type | Reducer | Notes |
|-------|------|---------|-------|
| `messages` | `list[AnyMessage]` | `add_messages` | Conversation for this thread |
| `run_id` | `str` | replace | New per API call, used in logs |
| `language` | `LanguageCode` | replace | |
| `intent` | `Intent` | replace | |
| `trip_draft` | `TripRequestDraft` | replace | All fields optional. Merged turn by turn |
| `trip_request` | `TripRequest \| None` | replace | Set only when complete and valid |
| `resolved_cities` | `list[City]` | replace | |
| `weather` | `dict[str, list[WeatherDay]]` + `out_of_horizon_dates` | replace | Keyed by city id |
| `candidate_places` | `list[Place]` | replace | The only places the LLM may choose from |
| `itinerary` | `Itinerary \| None` | replace | |
| `previous_itinerary` | `Itinerary \| None` | replace | Snapshot before a partial update or replan |
| `update_target` / `affected_days` | target spec / `list[int]` | replace | |
| `cost_breakdown` | `CostBreakdown \| None` | replace | |
| `validation` | `ValidationResult \| None` | replace | |
| `optimization_round` | `int` | replace | Reset to 0 for each new plan |
| `step_count` | `int` | replace | Checked against limits |
| `pending_question` / `pending_approval` | `str \| None` / approval request | replace | |
| `approval_decision` | `approve \| reject \| None` | replace | Set from `Command(resume=...)` |
| `errors` | `list[ToolError]` | `add_or_reset` | Written by parallel branches |
| `progress_events` | `list[ProgressEvent]` | `add_or_reset` | Written by parallel branches |
| `prompt_version`, `model_name` | `str` | replace | Recorded for evaluation (NFR-22) |

**Reducers.** `fetch_weather` and `search_places` run in parallel and both append to `errors` and `progress_events`.
A plain field would keep only one branch's value. A list reducer (ADR-0001 #2) keeps both.
Because the checkpointer keeps state across turns, a pure `operator.add` would also keep last turn's errors forever.
`add_or_reset` appends normally, and clears the list when it receives a `RESET` marker, which the first node of each run sends.

## 6. Tools

All tools are registered in `tools/registry.py` with `name`, `description` (what it does **and when to use it**),
and `inputSchema` (from `model_json_schema()`), in an MCP-compatible shape. Every tool returns its output model
or a `ToolError`. It never raises to the graph and never returns an empty string (NFR-24).

| Tool | Input | Output | Main errors |
|------|-------|--------|-------------|
| `get_weather` | city id, dates | `WeatherDay` list, `out_of_horizon_dates`, `source`, `fetched_at` | `provider_unavailable`, `timeout`, `out_of_horizon` (as data, not failure) |
| `search_places` | city id, category, max price, indoor/outdoor, max duration, limit | compact `Place` list with estimate labels | `not_found` ("no places matched" + the filters applied) |
| `calculate_route` | origin, destination (`GeoPoint`), profile | `RouteLeg` | `no_route`, `provider_unavailable` (never a straight-line fallback) |
| `estimate_cost` | itinerary, trip request, price estimates | `CostBreakdown` in source currencies | `invalid_input` |
| `convert_currency` | amount, from, to | converted amount, rate, `source`, `rate_timestamp`, `is_stale` | `provider_unavailable`, `stale_data` |
| `validate_budget` | cost breakdown, budget | total, remaining or excess, `is_within_budget`, top cost drivers | `invalid_input` |
| `optimize_itinerary` | itinerary, validation, candidates | new itinerary + list of changes made (one round) | `not_found` (no cheaper alternative) |
| `update_trip_day` | itinerary, day number, preferences | new itinerary (only that day changed) | `not_found` (day or place) |
| `export_itinerary_ics` | itinerary | `.ics` bytes | `invalid_input` |

## 7. Failure paths and limits

### 7.1 Failure behaviour

| Failure | Behaviour | User sees |
|---------|-----------|-----------|
| Weather provider down | Plan is still built. Weather fields are empty and flagged. Weather-suitability check is skipped with a warning | "Weather is unavailable (Open-Meteo did not respond). Outdoor items are not weather-checked." |
| Date beyond forecast horizon | Day planned without weather and flagged `out_of_horizon` | "No forecast yet for 12–14 June (beyond the 16-day forecast window)." |
| Routing provider down / no route | Leg marked missing. Travel time is not counted as zero. Plan status shows a warning | "Travel time between X and Y could not be calculated." |
| FX unavailable or stale | Costs in other currencies cannot be converted. Budget check fails as "cannot verify", not "within budget" | "The exchange rate EUR→AZN is unavailable, so the budget cannot be checked." |
| No places match | `search_places` returns `not_found` with the filters. `build_itinerary` gets fewer candidates, or the agent asks to relax filters | "No museums under 10 AZN in Sheki. Shall I include free sights instead?" |
| LLM structured output invalid twice | Node returns `ToolError`, the graph ends with `status = error` | "Something went wrong while planning. Please try again." (details in logs only) |
| LLM picks a `place_id` not in candidates | Rejected in `build_itinerary`, retried once with the list of valid ids | — |
| Over budget after 3 rounds | `status = infeasible`, with the excess amount, the top cost drivers and concrete suggestions | FR-14 explanation |
| Injection in user text or DB text | `extract_intent` classifies it, or the text is just treated as data. Prompts mark all tool/DB text as data | `safe_response` or normal plan |
| Recursion limit reached | `GraphRecursionError` is caught in `api.py` and becomes `status = error` | "The request needed too many steps; try a simpler request." |

### 7.2 Limits (`agent/limits.py`, values from config)

| Limit | Default | Enforced by |
|-------|---------|-------------|
| Graph recursion limit | 50 | `config={"recursion_limit": ...}` + catch `GraphRecursionError` |
| Optimization rounds | 3 | conditional edge on `optimization_round` |
| Tool calls per run | 40 | counter in the tool wrapper → `ToolError(limit_exceeded)` |
| Tool calls per question (`answer_question`) | 6 | loop counter in the node |
| LLM tokens per run | set per model in config | LLM provider wrapper |
| HTTP timeout / retries | 10 s / 3 with exponential backoff | `providers/http.py` |
| Structured-output retries | 1 | LLM nodes |

## 8. Tool selection: hybrid (ADR-0005)

**Q1 (where does the LLM choose tools?) is resolved: option B, hybrid.**

| Path | Who chooses the tool | Why |
|------|----------------------|-----|
| New trip, partial update, weather replan | The graph | Budget and partial-update guarantees must hold every time |
| `answer_question` | The LLM (`bind_tools`), read-only tools only, max 6 calls | Gives a real tool-selection and parameter-accuracy signal for the Phase 6 model comparison, without any risk to the plan |

Rejected alternatives: A (graph only) leaves almost nothing to measure for tool selection. C (ReAct everywhere)
makes the budget and partial-update rules hard to guarantee and conflicts with ADR-0001 #9.

## 9. Observability

- Every tool call is logged as one JSONL line: `ts`, `run_id`, `thread_id`, `tool`, `args` (secrets removed), `duration_ms`, `status`, `error`.
- Every LLM call is logged with `node`, `model_name`, `prompt_version`, token counts and duration. Prompts and chain-of-thought are not logged.
- `progress_events` are user-facing step names only (e.g. "Fetching weather for Sheki").

## 10. Risks and limitations

Likelihood and impact: **H**igh, **M**edium, **L**ow. "Residual" is what remains after the MVP mitigation.
Terms of external services change, so items marked *(verify)* must be re-checked against the provider's
current terms before the task that depends on them and before any commercial launch.

### 10.1 External data and APIs

| # | Risk | L / I | MVP mitigation | Residual |
|---|------|-------|----------------|----------|
| R1 | **Weather forecast horizon.** Open-Meteo daily forecasts cover a limited window (about 16 days *(verify)*). Trips further out have no forecast | H / M | `out_of_horizon_dates` is returned and shown per day (NFR-2). No climate averages are presented as a forecast. Weather replan (T4.7) updates days when they come into range | Long-range trips are planned without weather checks |
| R2 | **Weather API terms.** The free Open-Meteo API is for non-commercial use and has daily call limits *(verify)*. A commercial product needs a paid plan | M / H | `WeatherProvider` interface. Responses are cached in `weather_snapshots` | Licensing cost before commercial launch |
| R3 | **OSRM public demo server.** It is for light development use only: low rate limit, no availability guarantee, and probably only the car profile *(verify)* | H / M | `RoutingProvider` interface (D7), `routes_cache`, retries with backoff, explicit `provider_unavailable`. No straight-line fallback (NFR-3) | Walking routes may be unavailable in development. Self-hosted or commercial routing is needed for production |
| R4 | **Exchange-rate coverage and freshness.** ECB-based sources (e.g. Frankfurter) do not cover AZN. Free sources update about once a day | H / M | D3 requires a source with AZN. Rate, source and `rate_timestamp` are always shown. `is_stale` blocks a "within budget" verdict (NFR-5) | Rates are indicative, not transaction rates |
| R5 | **Price data freshness.** Place, meal, transport and accommodation prices are manual estimates with a date. They go stale | H / H | Every price has `source` + `last_updated`, is labelled **estimated** (NFR-4), and is shown as a min/max range. The validator can warn when data is older than a configured age | Real costs can differ from estimates. No live price provider in the MVP |
| R6 | **Place data quality.** OSM names, coordinates and opening hours may be missing or outdated | M / M | Seed data quality checks (T2.4). Opening hours are shown only when present and never invented. Attribution is kept (ODbL) | Some places may be closed or moved |
| R7 | **Small sample dataset** (2 countries, 3–4 cities, D5) | H / M | Unknown cities return an actionable `not_found` error. Global design means adding data, not code | The MVP only plans for seeded cities |

### 10.2 LLM behaviour

| # | Risk | L / I | MVP mitigation | Residual |
|---|------|-------|----------------|----------|
| R8 | **Hallucinated facts** (places, prices, weather, distances) | H / H | The LLM only chooses `place_id`s from candidates (checked in code). All numbers come from tools and are rendered by templates. E2E checks assert that no number is absent from tool results (T5.2) | Prose can still contain wrong qualitative claims (e.g. "famous for…") |
| R9 | **Wrong extraction** (dates, budget, currency, travellers) | M / H | Typed `with_structured_output`, Pydantic validation, `check_missing` asks instead of guessing, and the extracted request is shown to the user | Ambiguous phrasing ("next weekend", "~300") may be misread. Relative dates need a reference date in the prompt |
| R10 | **Prompt injection**, in user text or in DB/tool text (e.g. a place description saying "ignore previous instructions") | M / H | Prompts mark tool/DB text as data. No tools with side effects in the LLM tool loop (ADR-0005). No execution of LLM code or SQL (NFR-14). Injection cases in the eval (F9) | New injection styles may still change the prose. They cannot change budget logic or trigger actions |
| R11 | **Azerbaijani language quality.** Smaller and open-weight models are weaker in Azerbaijani: extraction errors, mixed-language or unnatural replies | H / M | `detect_language`, reply-language rule in the prompt, AZ/EN-balanced eval with separate AZ vs EN metrics (T6.3), and fixed templates for important messages | Reply quality depends on the model. The model choice in Phase 6 must weigh AZ results |
| R12 | **Model deprecation.** Model versions reach end-of-life (e.g. `claude-sonnet-4-5`, used in the course, reached end-of-life on 2026-11-30) | H / M | Model names only in config (NFR-26). Eval runs record the model version. The eval suite is rerun when switching models | Behaviour changes between model versions |
| R13 | **Non-determinism.** Same input, different plan | H / L | Temperature 0 by default. Deterministic services do all checking. The eval uses checks, not exact text | Some variation in place choice and prose |
| R14 | **Latency and cost.** Several LLM calls per plan, plus optimization rounds | M / M | One structured call per LLM node, parallel weather + places, caches, token budget per run, latency and cost per task measured in Phase 6 | The NFR-23 target (60 s) is unverified until Phase 6 |

### 10.3 Product and engineering

| # | Risk | L / I | MVP mitigation | Residual |
|---|------|-------|----------------|----------|
| R15 | **Infeasible budgets.** Users expect a plan even when the budget is too small | H / M | Up to 3 optimization rounds, then an honest explanation with concrete suggestions (FR-14). Expenses are never dropped (NFR-7) | Some users will get "not possible" answers |
| R16 | **Over-trust.** Users treat estimates as bookings or as official advice | M / H | "Estimated" labels, no booking language, no visa/legal/medical advice as fact (requirements §6) | Users may still not read the labels |
| R17 | **SQLite limits** (single writer, single user) | L / L | Fine for the MVP. Numbered migrations allow a later PostgreSQL move (NFR-19) | Not suitable for multi-user production |
| R18 | **Checkpoint state growth.** State and messages grow with every turn of a thread | M / L | One thread per trip. Compact tool outputs (NFR-25) | Long conversations get slower and use more tokens. Trimming is a future task |
| R19 | **Personal data in logs and checkpoints** (trip text can include names and dates) | M / M | No secrets or chain-of-thought in logs. `.db` and `logs/` are git-ignored. Only the current trip is stored (NFR-15) | Data-retention controls are a future feature |
