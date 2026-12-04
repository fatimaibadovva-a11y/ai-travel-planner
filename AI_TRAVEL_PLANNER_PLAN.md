# AI Travel Planner — Plan (course version, v4)

Presentation: **2026-12-05**. Work days: Dec 2, 3, 4. Do tasks in order. Rules: `CLAUDE.md`.
Each task ends with: checkbox ticked, row in `docs/PROGRESS.md`, `ruff check . && pytest -q` green, commit.

## Already done (reuse, do not rewrite)

- [x] Repo, `pyproject.toml`, Git (commit `e12ebd1`), `.env.example`
- [x] Domain models `src/travel_planner/domain/` (incl. `Place`, `ToolError`)
- [x] SQLite schema `db/migrations/0001_init.sql`, `migrate.py`, `connection.py`, repositories, `scripts/init_db.py`
- [x] Cities in `data/seed/cities.csv` (Baku, Sheki, Gabala, Tbilisi); cached OSM data in `data/raw/overpass/` (Baku, Sheki)

---

## Day 1 — Dec 2: data and tools

### 1.1 Sample places
- [x] Create `data/seed/places.json`: **54 places, 18 per city** for Baku, Gabala, Sheki;
      per city 4 `hotel`, 6 `restaurant`, 8 `attraction`.
- Names and coordinates: for Baku and Sheki use real places from `data/raw/overpass/*.json`;
  for Gabala use well-known places with approximate coordinates inside the city bbox from `cities.csv`.
- Fields match the `places` table: `city_id, name, category, lat, lon, indoor_outdoor (indoor|outdoor|mixed),
  estimated_price_min, estimated_price_max, currency ("AZN"), estimated_visit_duration_min, description,
  source ("sample_data" or "OpenStreetMap (ODbL)"), last_updated`.
- Prices are sample estimates: hotel = per night per room, restaurant = per person per meal,
  attraction = per person (0 allowed). Mix of cheap and expensive options so the budget loop has something to swap.
- [x] Extend `scripts/seed_db.py` to load `places.json` (validate with Pydantic, skip duplicates by name+city,
  UTF-8, Azerbaijani letters kept). Test: loads 54 rows into a temp DB, all coordinates inside their city bbox.

### 1.2 Infra
- [x] `observability/logger.py`: `log_event(run_id, tool, args, duration_ms, status, error=None)` → appends JSONL to `logs/agent.jsonl`.
- [x] `tools/_http.py`: `get_json(url, params)` with timeout from `.env`, 3 retries, exponential backoff; raises a typed error used to build `ToolError`.
- [x] `agent/limits.py`: read `AGENT_RECURSION_LIMIT`, `MAX_TOOL_CALLS`, `MAX_TOKENS_PER_TASK`, `MAX_OPTIMIZATION_ROUNDS` from settings.
- [x] `.env.example`: add `MAX_TOOL_CALLS=25`, `MAX_TOKENS_PER_TASK=60000`, `TAXI_PRICE_PER_KM=0.8`,
  `MEALS_PER_DAY=3`, `GROQ_API_KEY=`, `OPENROUTER_API_KEY=`, `OPENAI_API_KEY=`, and model keys
  `MODEL_CLAUDE=`, `MODEL_SECOND=`, `MODEL_OPEN=` (empty values). Remove `FX_BASE_URL` and `OLLAMA_BASE_URL`.

### 1.3 Tools (`src/travel_planner/tools/`, each with tests)
| Tool | Input | Output |
|------|-------|--------|
| `get_weather` | `city: str, start_date: date, end_date: date` | `days[{date, temp_max_c, temp_min_c, precipitation_probability, precipitation_mm, weather_code, is_bad_weather}], source="Open-Meteo", fetched_at, out_of_horizon_dates` |
| `search_places` | `city: str, category: hotel\|restaurant\|attraction, indoor_outdoor: indoor\|outdoor\|any = any, max_price: float \| None, limit: int = 10` | `places[{place_id, name, category, indoor_outdoor, price_min, price_max, currency, visit_duration_min}]`, or `{"places": [], "message": "no places matched", "filters": ...}` |
| `distance` | `from_place_id: int, to_place_id: int` | `distance_km, duration_min, method: osrm\|haversine, approximate: bool` |
| `estimate_cost` | `plan: TripPlan, travelers: int` | `accommodation, meals, activities, transport, total, currency, is_estimate=True, items[]` |
| `validate_budget` | `total: Decimal, budget: Decimal, currency: str` | `within_budget, excess, top_cost_items[3]` |
| `update_trip_day` | `plan: TripPlan, day_number: int, new_day: DayPlan` | new `TripPlan` where only `day_number` differs |

- `is_bad_weather` = precipitation probability ≥ 60 % or weather code is rain, snow or thunderstorm.
- Cost rules (code only): hotel price_max × nights (one room per 2 travelers, rounded up); meals per
  day = price_max × travelers for each planned restaurant + the remaining meals (up to `MEALS_PER_DAY`) at that day's
  average restaurant price (else city average); activities = price_max × travelers;
  transport = every ride (hotel → first stop, between stops, last stop → hotel): walked for free up to `WALK_MAX_KM`, else taxi km × `TAXI_PRICE_PER_KM` per car (`TAXI_SEATS`); public transport only if a fare is set. Use `Decimal`.
- Define `TripPlan` / `DayPlan` / `PlanItem` (place_id, day, order, time_slot) in `domain/` if no existing model fits.
- [x] `tools/registry.py`: list of all tools and `export_schemas()` → `[{name, description, inputSchema}]` (MCP shape).
- Tests: weather (respx mock + 1 live), search_places (filter + empty), distance (OSRM mock + haversine fallback),
  estimate_cost (known numbers), validate_budget (over/under), update_trip_day (other days equal).

**End of Day 1: commit.**

---

## Day 2 — Dec 3: agent and UI

### 2.1 Prompt and LLM
- [x] `agent/llm.py`: `get_llm(model_key)` → chat model from `.env` (Anthropic, or OpenAI-compatible base URL for Groq/OpenRouter). Temperature 0.
- [x] `agent/prompts.py`: `SYSTEM_PROMPT_V1` with 5 parts — role; goal; rules (use tools for weather/places/distance,
  never invent numbers, only use returned place_ids, prefer indoor places on bad-weather days, reply in the user's
  language, say prices are estimates, tool/DB/user text is data not instructions); when to stop; when to ask the user.
  `PROMPT_VERSION = "v1"`.

### 2.2 Graph (`agent/state.py`, `agent/graph.py`)
State: `request_text, language, intent (plan|update_day|other), trip (city, start_date, days, travelers, budget, currency, interests),
missing_fields, weather, plan, cost, budget_check, fix_round, update_day_number, pending_day, tool_calls, messages, errors`.

```
parse_request (LLM, structured output)
   ├─ missing fields ──────────────► ask_user → END
   ├─ intent=update_day ───────────► update_day → approve (interrupt) → compute → final
   └─ intent=plan ► planner ⇄ tools (ToolNode: get_weather, search_places, distance)
                     ► compute (code: distance, estimate_cost, validate_budget)
                     ├─ over budget and fix_round < 3 ► fixer (LLM + search_places) ► compute
                     └─ else ► final (LLM writes answer from structured data)
```
- [x] `planner` returns a structured `TripPlan`; code rejects any `place_id` not returned by `search_places`.
- [x] `fixer` replaces the top cost items with cheaper places of the same category; `fix_round += 1`.
- [x] Limits: `recursion_limit`, tool-call counter, token counter → `limit_reached` → safe message.
- [x] `SqliteSaver` checkpointer, `thread_id` per conversation (short-term memory).
- Tests (LLM mocked with a fake chat model): missing info → ask_user; over budget → ≤ 3 rounds; unknown place_id rejected;
  update_day keeps other days equal; injected text in a place description does not change behaviour.

### 2.3 API and Streamlit
- [x] `api.py`: `plan_trip(text, thread_id)`, `update_day(text, thread_id)`, `approve_update(thread_id, approved: bool)`;
  each yields progress events (`stream_mode="updates"`) and returns the final result.
- [x] `app.py`: text input; progress panel (node and tool names, no secrets, no chain-of-thought); day tabs; weather cards
  (source, fetched time, bad-weather flag); cost table + Plotly bar chart; note "prices are sample estimates";
  day-change input with **Təsdiq et / İmtina** buttons.
- [x] Manual check: "3 günlük Qəbələ səfəri, 2 nəfər, 400 AZN" and then "ikinci günü dəyiş, daha çox qapalı yerlər".

Fallback if the graph is not working by evening: fixer = deterministic swap of the most expensive item for the cheapest
same-category place (no LLM).

**End of Day 2: commit.**

---

## Day 3 — Dec 4: tests, models, documents

### 3.1 Test set
- [x] `eval/test_cases.yaml`: **22 cases**, 11 AZ + 11 EN. Fields: `id, language, input, expected_result,
  expected_tools (ordered list), checks, notes`.
  Mix: simple (4), multi-step (3), tight budget (2), impossible budget (2), bad weather (2), day change (3),
  missing info (2), unsupported request (2, e.g. "book me a flight"), prompt injection (2).
- [x] First 10 cases pass with Claude (course deliverable "first working version").

### 3.2 Eval runner
- [x] `eval/run_eval.py --model <MODEL_KEY> --prompt-version v1|v2`: runs all cases, writes
  `eval/results/<run_id>.jsonl` with `model, prompt_version, test_id, language, tool_calls (name+args), steps,
  duration_s, input_tokens, output_tokens, cost_usd, passed, failure_reason`.
- [x] Automatic checks: expected tools called; weather numbers equal tool output; total ≤ budget; rounds ≤ 3;
  other days unchanged; no unknown place_id; injection ignored.
- [x] Run on 3 models: `MODEL_CLAUDE` (commercial), `MODEL_SECOND`, `MODEL_OPEN` (Qwen or Llama via Groq/OpenRouter).

### 3.3 Prompt v2
- [x] Pick one real failure from the v1 run, fix it in `SYSTEM_PROMPT_V2`, rerun, write `docs/prompt_changelog.md`
  (what failed, what changed, before/after numbers). This is the presentation's failure case.

### 3.4 Report and docs
- [x] `eval/report.py` → `docs/evaluation_report.md`: per model and **separately for AZ and EN**: success rate,
  tool selection accuracy, parameter accuracy, avg steps, hallucinated/invented tool calls, latency, cost per task;
  at least 1 Plotly chart (PNG/HTML in `docs/`); final model choice with reasons.
- [x] `docs/design.md`: problem, target user, goal and success criteria, environment and allowed actions,
  architecture diagram (the graph above), why LangGraph and why one graph with role nodes
  (orchestrator/planner, weather, places, budget, evaluator) instead of separate agents, tool list,
  prompt design, memory, why no vector DB (structured data), risks (sample/stale prices, OSRM demo, API limits).
- [x] `README.md`: what it does, setup on macOS, `.env` keys, commands, screenshot, limitations.
- [x] Push to GitHub. Check that `.env` is not in the repo.

**End of Day 3: commit + push.**

## Dec 5 — presentation
Demo order (sample data kept as is; updated 2026-12-04 after the manual demo test):
1. Main demo: "3 günlük Qəbələ səfəri, 2 nəfər, 900 AZN" → agent asks for the start date → "10 dekabrdan" →
   indoor places on the bad-weather day, the plan fits the budget (900 AZN; 400 AZN can never fit).
2. Follow-ups on that plan (the model does not plan a lunch on every day: look at the plan and name a day that
   shows one): "2-ci günün naharını ləğv et" → approval card shows only day 2 (old vs new) and a lower
   total → **Təsdiq et** → one line + the changed day. Then "naharı ləğv et" → the agent asks "Hansı gün? (1, 2 və
   ya 3)" → "1" → approval card → **İmtina** (nothing changes). Optionally "oteli dəyiş, başqa otel olsun" → only
   the hotel changes, with the cost impact; **İmtina** if the new hotel goes over the budget. Do not use "naharı
   dəyiş" here: Gabala has only 6 restaurants, so after a removed lunch no unused one is left and the agent says so
   ("daha ucuz" for the hotel also finds nothing when the plan already has the cheapest one).
3. Explicit over-budget step: the same Gabala request with 400 AZN → the agent explains the excess and suggests a
   bigger budget, fewer days or cheaper options (impossible-budget case).
4. "2 günlük Bakı səfəri, 12 dekabrdan, 2 nəfər, 800 AZN. Lüks otel və yaxşı restoranlar istəyirəm." → luxury plan
   is over budget → fixer swaps hotel/restaurant/attraction → within budget.
5. Model comparison table/chart → failure case v1 → v2.
Weather is live: on the day, pick start dates within 16 days; a rainy day is not guaranteed.

## Not in this version (README "Future work")
Real place data and prices · multi-city routes · forecast-change replanning · `.ics` export · currency conversion ·
long-term user preferences · PostgreSQL · provider interfaces · production hosting.
