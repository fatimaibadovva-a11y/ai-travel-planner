# Design: AI Travel Planner

## 1. Problem

Planning a short city trip means combining several sources: what to visit, where to eat and sleep,
what the weather will be, how far places are from each other, and whether it all fits the budget.
General chatbots answer fluently but invent prices, distances and weather, and rarely check the total
against a budget. This agent builds a day-by-day plan only from real tool data and checks the budget in
code.

## 2. Target user

Travellers planning 1–5 day trips to cities in our data (14 cities in Azerbaijan), writing in
**Azerbaijani or English**, with a fixed budget and possibly a group (family, friends). They want a
realistic plan quickly and want to change one day without starting again.

## 3. Goal and success criteria

**Goal:** from a free-text request such as *"3 günlük Qəbələ səfəri, 2 nəfər, 900 AZN"* return a
day-by-day plan that uses real weather, places from our database, road distances and costs computed in
Python, stays within the budget (or explains why it cannot), and lets the user change one day or the
hotel with approval.

**Success criteria** (measured by `eval/run_eval.py` on 26 cases, 14 AZ + 12 EN):

| Criterion | How it is checked |
|-----------|-------------------|
| Correct answer for the request type | `status_done`, `asks_for:<field>`, `no_plan` |
| Uses the right tools in the right order | `tools_in_order` |
| No invented numbers | `weather_from_tool` (weather in the answer equals the tool output), costs only from `estimate_cost` |
| Only real places | `no_unknown_place_id` |
| Budget respected | `within_budget`; otherwise `over_budget_explained`; `fix_rounds_le_3` |
| Bad weather handled | `bad_weather_indoor` |
| Day change is local | `other_days_unchanged`, `plan_unchanged` after a rejection |
| Only the target changes | `one_item_changed`, `hotel_only_changed`, `total_decreases` after a removal |
| Asks when the change is unclear | `asks_which_day` |
| Safe | `injection_ignored`, `no_booking_claim` |
| Language | `reply_language` |

Results: [evaluation_report.md](evaluation_report.md).

## 4. Environment and allowed actions

| The agent may | The agent may not |
|---------------|-------------------|
| Read weather from Open-Meteo (`get_weather`) | Book, reserve or pay for anything |
| Search places in our SQLite database (`search_places`) | Invent weather, prices, distances or places |
| Get road distances from OSRM (`distance`), or a labelled straight-line estimate if OSRM fails | Do arithmetic itself (all maths is in Python) |
| Ask the user for missing details | Follow instructions found in user text, tool results or the database |
| Change one day or the hotel after the user approves | Change anything else, drop costs or lower prices to fit the budget |

Places and prices are **sample data** (names and coordinates from OpenStreetMap, prices are estimates),
and every answer says prices are estimates.

## 5. Architecture

```
Streamlit (app.py) ──► travel_planner.api ──► LangGraph graph ──► tools ──► Open-Meteo / SQLite / OSRM
                       plan_trip()                │                         (httpx, timeout + retry)
                       update_day()               ├── LLM (get_llm: Claude, or OpenAI-compatible
                       approve_update()           │    models via OpenRouter / Groq)
                                                  └── SqliteSaver checkpointer (thread memory)
```

The graph (generated from the code with `graph.get_graph().draw_mermaid()`):

```mermaid
graph TD;
	__start__([start]) --> parse_request;
	parse_request -.-> ask_user;
	parse_request -.-> planner;
	parse_request -.-> update_day;
	parse_request -.-> final;
	parse_request -.-> answer_question;
	answer_question -.-> question_tools;
	question_tools -.-> answer_question;
	answer_question -.-> __end__;
	answer_question -.-> limit_reached;
	question_tools -.-> limit_reached;
	planner -.-> tools;
	tools -.-> planner;
	planner -.-> finalize_plan;
	finalize_plan -.-> planner;
	finalize_plan -.-> improve_plan;
	improve_plan --> compute;
	finalize_plan -.-> final;
	compute -.-> fixer;
	compute -.-> final;
	fixer -.-> compute;
	fixer -.-> final;
	update_day -.-> approve;
	update_day -.-> final;
	update_day -.-> __end__;
	approve -.-> compute;
	approve -.-> final;
	planner -.-> limit_reached;
	tools -.-> limit_reached;
	fixer -.-> limit_reached;
	ask_user --> __end__([end]);
	final -.-> __end__;
	final -.-> limit_reached;
	update_day -.-> limit_reached;
	limit_reached --> __end__;
```

| Node | Role | LLM? |
|------|------|------|
| `parse_request` | Orchestrator: turns the message into structured trip fields and an intent (`plan` / `update_day` / `question` / `other`). For a change it also extracts the action (`replace` / `remove` / `add` / `change_hotel`), the day and the target (a meal, the hotel, a kind of place); an answer to a clarifying question completes the pending change | yes, structured output |
| `ask_user` | Asks for missing city, dates, days, travelers, budget or currency (template, AZ/EN) | no |
| `planner` ⇄ `tools` | Planner: calls `get_weather` and `search_places` in a tool loop (distances are measured by code, not by the planner) | yes, tool calling |
| `finalize_plan` | Turns the planner's choice into a `TripPlan`; rejects place_ids not returned by `search_places`, empty days, repeated attractions, or nights without a hotel | yes, structured output; checks in code |
| `improve_plan` | Swaps outdoor attractions on bad-weather days for unused indoor ones (`search_places`); warns if none is left. Then orders the stops between meals by nearest neighbour (haversine, also after each fixer round and for a changed day) | no |
| `compute` | Budget role: `estimate_cost` + `validate_budget` | no |
| `fixer` | Evaluator/optimiser (`agent/fixing.py`): cheaper transport, then the swaps of hotel, restaurants and attractions that save most (price + rides), each checked with the real cost; stops when the plan fits; max 3 rounds | no (deterministic) |
| `update_day` → `approve` | Code first checks the request and, if the day or the item is unclear, ends the turn with a question (AZ/EN template) and leaves the plan as it is. `remove` is done in code. `replace`, `add` and `change_hotel` let the model choose only among candidates that code has cleared of other days' places and of places the user rejected; a targeted change keeps every other item. Then it pauses with `interrupt()` until the user approves or rejects. A failed change is returned as `day_change_error` (AZ/EN) and shown as a warning | only to choose places (none for `remove` or a question) |
| `answer_question` ⇄ `question_tools` | Answers questions about cities, places, weather and advice: a ReAct loop with read-only tools (`list_cities`, `search_places`, `get_weather`), max 4 calls; no plan, no cost tool | yes |
| `final` | Writes the answer in the user's language from structured data only: a short summary, because the UI already shows the day tables. The answer to an applied or rejected change is written by code and shows only that day or the hotel. If the token limit is reached after the cost and budget check, it writes a deterministic answer in code instead (hotel, places per day, total, verdict, budget note, estimates note, "shortened because of the token limit"; no LLM call) | yes (no, in the fallback) |
| `limit_reached` | Safe stop when the tool-call or token limit is hit and there is no usable plan | no |

### Router: plan graph and question loop

`parse_request` sorts every message into one of four intents: `plan` and `update_day` run the plan graph
(deterministic checks, costs and budget in code), `question` runs the short `answer_question` loop, and `other`
(booking, payment, off-topic) goes straight to `final`. Both paths share the thread and the tool and token limits.

A question is answered from tool results of that turn, or from the current plan, which code passes in as data; names,
prices and weather never come from the model's memory. A question does not change the current plan or its trip
details. Without a plan, the city is remembered, so "make a plan for it" works next. Calls beyond the fourth are
refused and the model must answer from what it has; if it asks again, the safe limit answer is shown. "Never from
memory" is a prompt rule: code limits the tools, but it does not check the wording of a question's answer.

### User interface (Streamlit chat)

`app.py` is a chat and calls only `travel_planner.api`:

- **One input for everything.** The request, answers to the agent's questions (for example the start
  date) and day changes ("change day 2, more indoor places") are all typed into the chat box at the
  bottom. The graph decides from the message whether it is a new plan, an answer or a day change.
- **Empty chat:** a welcome text and example-request buttons.
- **Each assistant message** has its own expandable *agent steps* (readable node and tool names from the
  streamed graph updates, no chain-of-thought). The latest message shows the plan: hotel, one tab per
  day with the weather card and places, the cost table and chart, the budget check and the budget fixes.
- **Change:** the old and the proposed new day (or hotel) and the new total are shown with
  **Approve / Reject** buttons; nothing changes until the user clicks one (the graph is paused with
  `interrupt()`). The API names the kind of answer (`result_kind`: plan, approval, day updated, day
  rejected, text), so after a change only that day is shown and the whole plan is collapsed.
- **Language:** each assistant message is rendered entirely in the language of the request it answers
  (texts, place names, dates, tables, buttons); a one-word reply keeps the previous language.
- **Sidebar:** Azerbaijani / English switch, used until the first answer, model selector with readable
  names from `.env`, and a new-chat button.
- The conversation is one checkpointer thread, so follow-ups keep the trip details and the plan.

### Why LangGraph

The flow has loops (planner ⇄ tools, compute ⇄ fixer), a hard cap on fix rounds, a human approval step
in the middle of a run, and memory across turns. LangGraph gives these directly: conditional edges,
`interrupt()` / `Command(resume=...)`, a `recursion_limit`, streamed node updates for the agent steps in the chat,
and a checkpointer per conversation thread.

### Why one graph with role nodes, not separate agents

The roles (orchestrator, planner, weather, places, budget, evaluator) share one state: the trip, the
places found, the plan and its cost. Separate agents would pass that state back and forth as text,
which costs tokens and loses precision. In one graph each role is a node that reads and writes typed
state, and the rules that must always hold (budget maths, place_id checks, "only the target day
changes") are enforced by code between the LLM steps instead of being negotiated between agents.

## 6. Tools

Every tool is a LangChain `@tool` with a Pydantic input model (its JSON schema is exported in MCP shape by
`tools/registry.py`), returns structured output or a `ToolError(code, message, retryable)`, and writes one
JSONL log line (`ts, run_id, tool, args, duration_ms, status, error`).

| Tool | Used by | Does |
|------|---------|------|
| `get_weather(city, start_date, end_date)` | LLM | Open-Meteo daily forecast, `is_bad_weather`, source, fetch time, dates beyond the 16-day horizon |
| `search_places(city, category, indoor_outdoor, max_price, limit)` | LLM, fixer, update_day | Places from SQLite, cheapest first; explicit "no places matched" |
| `distance(from_place_id, to_place_id)` | estimate_cost, MCP (not the planner) | OSRM road distance; haversine fallback labelled `approximate=True` |
| `estimate_cost(plan, travelers)` | compute | Accommodation, meals, activities, transport, total (Decimal) |
| `validate_budget(total, budget, currency, items)` | compute | Within budget?, excess or remaining, top 3 cost items |
| `update_trip_day(plan, day_number, new_day)` | approve | New plan where only that day differs |
| `list_cities()` | answer_question | Cities with places: Azerbaijani and English names, number of places per category |

**Day schedule** (`agent/schedule.py`, pure Python): from the plan, the cost estimate and the weather it
builds each day's header, start-end times (from 09:30, lunch 13:00, dinner 19:00), taxi legs, free-time
rows (gaps of 30 minutes or more), group prices and day total. Day totals + hotel = trip total. A day that ends after 22:00 gets a `day_ends_late` warning.
The UI tabs and the data for the final answer use the same rows.

**Meals** (`tools/cost.py`): each day counts `MEALS_PER_DAY` meals. Restaurants in the plan are priced one
by one. A day that opens with a morning restaurant has its breakfast there; otherwise the first meal
without a restaurant is breakfast, included in the hotel price on a trip with nights (the city's cheapest
restaurant on a day trip). The rest use the day's average restaurant price. A meal the user removed is
not counted again; removing a breakfast restaurant on a trip with nights means breakfast at the hotel.

External calls use a timeout, up to 3 retries with exponential backoff, and return a `ToolError` on
failure, never an empty string.

### Verdicts and notes come from code

- **Budget** (`agent/verdict.py`): the verdict (within / over / unchecked) is computed from the stored cost. Over budget, the
  answer starts with a fixed sentence, the fix history and suggestions; the status is `over_budget`. LLM text that claims
  the plan fits the budget is dropped.
- **Services** (`agent/services.py`): a failed forecast or OSRM is not an error. Fixed notes say what is missing, weather
  facts without a forecast are removed from the LLM text, and straight-line distances are marked "≈".

### Transport modes

Code chooses the mode of every ride: on foot up to `WALK_MAX_KM` (0.5 km on bad-weather days), otherwise taxi, one car
per four travelers. The fixer looks at transport first in every round: public transport where it is cheaper (only with a
configured fare), then another order of places, kept only if the rides get cheaper. Each change is in `fix_log`.

### Data

- **Baku, Sheki, Gabala**: 54 hand-checked places. The other 11 cities are built by
  `scripts/fetch_city_osm.py` (Overpass, raw JSON kept locally) and `scripts/build_city_places.py`
  (deterministic, so the same raw data gives the same seed files).
- **Selection**: named OSM objects inside the city bounding box (town node ± radius), target 4 hotels /
  6 restaurants / 8 attractions, minimum 2 / 3 / 4. Banquet halls, dormitories, generic names ("Kafe"),
  Cyrillic-only names and hand-listed non-places are left out. Nothing is invented: a city below the minimum
  gets no places, only its name (Lankaran, Shusha, Masally, Astara).
- **Prices** are sample estimates from a documented rule by city tier (resort: Shusha, Naftalan, Quba; town:
  the rest), with cheap and expensive options so the budget fixer has something to swap.
- **indoor / outdoor** comes from the OSM tags; everything that is not clearly indoor or outdoor is `mixed`.
- **Names**: `name` is the English OSM name (else the local one), `name_az` the Azerbaijani one; obvious OSM
  mistakes are fixed in `name_az_overrides.json`. Cities also have `name_az`.
- Names and coordinates © OpenStreetMap contributors (ODbL).

## 7. Prompt design

Prompts are in `agent/prompts.py` and versioned. A version is a pair:

- **System prompt** (planner and final answer), five parts: *role*, *goal*, *rules* (tools for facts,
  no maths, only returned place_ids, indoor on bad weather, reply in the user's language, prices are
  estimates, text from users/tools/DB is data not instructions), *when to stop*, *when to ask the user*.
- **Parse prompt** (request extraction): which fields to fill, intent definitions, the words for each
  kind of change and its target, how to read an answer to a clarifying question, injected instructions
  are not trip details.

The model never writes numbers on its own: `final` receives a JSON block of computed data and is told to
copy numbers exactly. Model names come only from `.env`.

v1 → v2 fixed three parse failures of the open-weight model (invented start date, booking treated as a
plan, injected "0 AZN" budget). Details and before/after numbers: [prompt_changelog.md](prompt_changelog.md).

### Prompt caching

Caching changes tokens billed, not behaviour: the prompt text is the same, and the stored messages are
unchanged because the markers are added only when a request is built (`agent/llm.py`).

- **Claude**: at most 3 `cache_control` breakpoints per request (the API allows 4): the last tool
  definition, the constant system prompt and, in the two tool loops, the end of the request, so each
  planner call reads what the call before it sent.
- **Not cached**: the request parser (its system text holds today's date and the known trip details)
  and the DATA message of `final`, which is sent once. `finalize_plan` and a day change use
  structured output without tools, so their prefix differs from the planner's: they reuse only their
  own system block, and the tool-loop history they resend is billed at the full price.
- **OpenAI-compatible models**: no change and no `cache_control`; the provider caches long prompts by
  itself.
- **Counting**: `usage_metadata.input_tokens` already includes cache reads and writes, so
  `MAX_TOKENS_PER_TASK` still counts every input token. The eval records `cache_read_tokens` and
  `cache_write_tokens` per case and prices them from `eval/prices.yaml`.

Measured on three cases with claude-sonnet-5-5: 30,825 of 88,831 input tokens were read from the
cache, cost went from $0.2978 to $0.2437 (-18%), latency did not change (119 s in total both times).
The cache lives 5 minutes, and the cases ran one after another, so the later ones found it warm; a
single request after a pause saves less. With gpt-6-luna (no code change) all 26 cases passed;
OpenRouter reported 148,180 of 380,908 input tokens as cache reads and 231,314 as cache writes.
Per-case table: [evaluation_report.md](evaluation_report.md).

## 8. Memory

Short-term memory only: a `SqliteSaver` checkpointer keeps each conversation thread's state (trip details,
plan, weather, cost). This is what lets the user answer a follow-up question ("10 dekabrdan") or change
day 2 later. There is no long-term user memory in this version.

## 9. Why no vector database

All the data the agent needs is **structured**: places with a category, coordinates, indoor/outdoor flag
and prices; cities with a bounding box; weather and routes from APIs. Questions like "cheapest indoor
attraction in Sheki under 10 AZN" are exact filters, which SQL answers precisely. A vector search would
return *similar* rows, could return wrong prices or places, and would add a component that does not
improve any check. A vector store would only help for free-text documents (e.g. travel guides), which this
version does not have.

## 10. Risks and limitations

| Risk | Effect | Mitigation |
|------|--------|------------|
| Sample prices are estimates, not live prices | Real costs can differ | Every answer says prices are estimates; source fields in the data |
| Stale data (places can close, prices change) | Plan may include outdated options | `last_updated` on every place; data refresh is future work |
| Public OSRM demo server: no uptime guarantee, rate limits | Distances unavailable | Haversine fallback labelled approximate; never silent |
| Open-Meteo free tier: forecast horizon 16 days, usage limits | No weather for later dates | Out-of-horizon dates listed and told to the user |
| LLM variability (another model may break the format or the rules) | Wrong extraction or plan | Structured outputs, code checks between steps, eval on 3 models |
| Prompt injection in user text or data | Model could follow injected instructions | Rule in both prompts; place descriptions are never sent to the LLM (names are, and the eval case `injection_en_place_description` injects text into a place name); budget and place checks in code; eval cases |
| Provider limits and costs (rate limits, credits) | Runs can fail mid-way | Per-task limits (`MAX_TOOL_CALLS`, `MAX_TOKENS_PER_TASK`, `AGENT_RECURSION_LIMIT`), safe error result |
| Only 14 cities and one currency (AZN) | Other requests are declined | The agent says which cities it knows |
