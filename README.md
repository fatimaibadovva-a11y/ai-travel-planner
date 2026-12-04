# AI Travel Planner

An AI agent that turns a travel request in **Azerbaijani or English** into a day-by-day plan built from
real data, and keeps it within the budget.

> *"3 günlük Qəbələ səfəri, 2 nəfər, 900 AZN"* · *"2 days in Baku from tomorrow for 2 people, 900 AZN"*

- **Real weather** from Open-Meteo, with source and fetch time; days beyond the 16-day forecast are named.
- **Questions too**: "hansı şəhərləri planlaya bilirsən?", "Şəkidə ucuz otel?", "Quba or Gabala with kids?" are
  answered from the database and Open-Meteo with at most 4 tool calls, without changing your plan.
- **Places from our database** (hotels, restaurants and sights in 14 cities, see [Cities](#cities); names and
  coordinates from OpenStreetMap). The plan can only use places the search tool returned.
- **Distances from OSRM** (road distance); if OSRM is down, a straight-line estimate labelled as approximate.
- **All maths in Python**: accommodation, meals, activities, transport, total and the budget check. Breakfast is
  counted as included in the hotel price (on a day trip it is priced at the city's cheapest restaurant), unless
  the day starts at a restaurant.
- **Budget fixing**: if the plan is over budget, the most expensive items are swapped for cheaper places of
  the same category, at most 3 rounds. If it still does not fit, the agent explains why and what to change.
- **Bad weather**: indoor places are preferred on rainy days.
- **Change the plan in words**: remove, replace or add a place on one day, redo a day, or change the hotel
  ("2-ci günün naharını ləğv et", "add a museum on day 3", "oteli dəyiş"). Only the target changes, after you
  approve it, and the full cost is recalculated. If the request is not clear (which day? which item?), the
  agent asks; a place you refused is not offered again.
- **Safe by design**: no booking or payment, prices are always called estimates, and text from the user,
  tools or the database is treated as data, not instructions.

Built with LangGraph, Pydantic, SQLite and Streamlit. Design: [docs/design.md](docs/design.md).

## Using the app

The app is a **chat** (`streamlit run app.py`, then open http://localhost:8501):

1. **Ask for a trip** in the chat box at the bottom, or click one of the example requests.
   If something essential is missing (city, start date, days, travelers, budget, currency), the agent asks,
   and you answer in the chat ("10 dekabrdan"); it keeps what you already said.
2. **Read the plan** in the latest message: the hotel, one tab per day with the weather card and places,
   the cost table and chart, the budget check and any budget fixes. Every assistant message has an
   expandable **agent steps** list (which nodes and tools ran; no hidden reasoning, no secrets).
3. **Change the plan by typing** in the same chat box, for example *"ikinci günü dəyiş, daha çox qapalı yerlər"*,
   *"remove lunch on day 2"* or *"oteli dəyiş"*. The old and the new day (or hotel) and the new total appear with
   **Approve / Reject** buttons (Təsdiq et / İmtina); nothing changes until you click one. After approval the answer
   shows only the changed day; the whole plan stays in a collapsed section.

Each answer is written entirely in the language of your latest message, including tables and buttons. In the
sidebar: the **language switch** (Azərbaycan dili / English), used until the first answer, the **model** selector
(models from `.env`), and **new chat**.

| Empty chat with example requests | A plan with day tabs, weather, costs and budget check | Changing a day: Approve / Reject |
|---|---|---|
| ![Empty chat](docs/screenshot_chat_empty.jpg) | ![Plan in the chat](docs/screenshot_chat_plan.jpg) | ![Day change](docs/screenshot_chat_day_change.jpg) |

## Results

26 test cases (14 Azerbaijani, 12 English) across simple, multi-step, tight and impossible budgets, bad
weather, day changes, missing information, unsupported requests and prompt injection, run on three models:

| Model (prompt v2) | Passed | Cost per task | Average latency |
|-------------------|--------|---------------|-----------------|
| GPT-6 Luna (via OpenRouter), **used by the app** | 24/26 | $0.0024 | 25.8 s |
| Claude Sonnet 5.5 | 25/26 | $0.0749 | 28.1 s |
| Qwen3 235B (open-weight, via OpenRouter) | 25/26 | $0.0026 | 53.7 s |

Measured on commit `fc54235` (2026-12-04), **each case once per model**, so a difference of one case is not
meaningful. Every failure in these runs came from a check or a case, not from a wrong plan. The three failures of
Luna and Qwen were fixed in `eval/` only (commit `6690f22`, same agent code) and passed when those cases alone
were rerun; the table keeps the full runs. The Claude one (the booking check misreads a sentence about an ignored
injection) is not fixed. Qwen's average latency includes one case of 645 s. After these runs the meal rule was
corrected (a day that starts at a restaurant no longer also gets a free breakfast); the eval was not rerun.

Two more cases make one service unreachable (Open-Meteo, then OSRM). With GPT-6 Luna both passed: a plan is still
made, no weather is invented, and straight-line distances are labelled approximate. See the
[evaluation report](docs/evaluation_report.md#api-failure).

Full metrics (tool selection, parameters, steps, latency, cost, AZ vs EN, every failed case):
[docs/evaluation_report.md](docs/evaluation_report.md). What failed in v1 and how v2 fixed it:
[docs/prompt_changelog.md](docs/prompt_changelog.md).

## Setup (macOS)

Requirements: Python 3.11+ and Git.

```bash
git clone https://github.com/fatimaibadovva-a11y/ai-travel-planner.git && cd ai-travel-planner
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env          # then fill in the keys below
python scripts/init_db.py && python scripts/seed_db.py
```

### `.env` keys

| Key | Needed for | Example |
|-----|------------|---------|
| `ANTHROPIC_API_KEY` | Claude | your key |
| `OPENROUTER_API_KEY` / `GROQ_API_KEY` / `OPENAI_API_KEY` | the other models (whichever provider you use) | your key |
| `MODEL_CLAUDE`, `MODEL_SECOND`, `MODEL_OPEN` | which models to run, as `<provider>:<model name>`; provider = `anthropic`, `openai`, `groq` or `openrouter` | `anthropic:claude-sonnet-5-5`, `openrouter:qwen/qwen3-235b-a22b-2507` |
| `LLM_MAX_TOKENS` | max output tokens per LLM call | `4096` |
| `DATABASE_PATH`, `CHECKPOINT_DB_PATH` | SQLite files for places and conversation memory | `data/travel_planner.db` |
| `OPEN_METEO_BASE_URL`, `OSRM_BASE_URL` | weather and routing services | defaults in `.env.example` |
| `HTTP_TIMEOUT_SECONDS`, `HTTP_MAX_RETRIES` | external calls | `10`, `3` |
| `AGENT_RECURSION_LIMIT`, `MAX_TOOL_CALLS`, `MAX_TOKENS_PER_TASK`, `MAX_OPTIMIZATION_ROUNDS` | per-task safety limits | `50`, `25`, `60000`, `3` |
| `TAXI_PRICE_PER_KM`, `TAXI_SEATS`, `MEALS_PER_DAY` | cost rules (sample values; taxi price per car) | `0.8`, `4`, `3` |
| `WALK_MAX_KM`, `WALK_MAX_KM_BAD_WEATHER`, `WALK_SPEED_KMH` | rides up to this distance are walked, for free | `1.5`, `0.5`, `4.5` |
| `PUBLIC_TRANSPORT_FARE`, `PUBLIC_TRANSPORT_TIME_FACTOR` | fare per person and ride; empty = never offered | empty, `1.5` |
| `DEMO_PASSWORD` | password box before the chat; empty = no gate (local run) | empty |
| `MAX_REQUESTS_PER_SESSION` | chat requests per browser session, also in a local run | `10` |
| `ALLOWED_MODELS` | models the UI offers besides `MODEL_SECOND`, comma-separated; empty = only `MODEL_SECOND` | `MODEL_CLAUDE,MODEL_OPEN` |
| `LOG_DIR` | JSONL tool log (`logs/agent.jsonl`) | `logs` |
| `LOG_LEVEL` | reserved; not read by the code yet | `INFO` |

These are the same keys as in `.env.example`. Never commit `.env` (it is in `.gitignore`).

## Commands

```bash
streamlit run app.py                                              # the chat app, http://localhost:8501
pytest -q                                                         # tests, no network
pytest -q -m live                                                 # live API smoke tests
python eval/run_eval.py --model MODEL_CLAUDE --prompt-version v2  # evaluation (26 cases + 2 API failure)
python eval/run_eval.py --model MODEL_OPEN --cases 1-10           # a subset
python eval/report.py                                             # docs/evaluation_report.md + chart
```

## Project layout

```
app.py                      Streamlit chat UI, AZ/EN (calls only travel_planner.api)
src/travel_planner/
  api.py                    plan_trip(), update_day(), approve_update()
  agent/                    LangGraph graph, state, prompts (v1, v2), LLM factory, limits
  tools/                    get_weather, search_places, distance, estimate_cost, validate_budget,
                            update_trip_day, registry (MCP-shaped schemas)
  domain/  db/              Pydantic models; SQLite schema, migrations, repositories, seed loader
  observability/logger.py   JSONL tool log
data/seed/                  places.json and reference CSVs
eval/                       test_cases.yaml, run_eval.py, report.py, results/
docs/                       design, evaluation report, prompt changelog, progress log
```

`run_eval.py` writes the git commit into every result row and refuses to run with uncommitted changes
(use `--allow-dirty` to override). `eval/report.py` warns when its runs come from different commits.

### MCP server (optional)

The seven tools in `tools/registry.py` are also available over the Model Context Protocol (stdio):

```bash
pip install -e ".[mcp]"
python -m travel_planner.mcp_server
```

Example client configuration (run `init_db.py` and `seed_db.py` first; `cwd` is the project folder):

```json
{"mcpServers": {"travel-planner": {"command": ".venv/bin/python",
  "args": ["-m", "travel_planner.mcp_server"], "cwd": "/path/to/the/project"}}}
```

The server adds no logic: every call goes to the same tool as in the agent, with the same validation, JSONL log
line and `ToolError` results. The Streamlit app and the agent do not use it.

## Online demo

Link: <https://ai-travel-planner-ltysn58gnev2xrjsbxndu7.streamlit.app/> (open, no password at the moment). This is an
**online demo, not production**: no user accounts, sample prices, and conversations are lost when the container restarts.

**Deploy on Streamlit Community Cloud** ([docs](https://docs.streamlit.io/deploy/streamlit-community-cloud)):

1. <https://share.streamlit.io> → **Create app** → "Yup, I have an app".
2. Repository `fatimaibadovva-a11y/ai-travel-planner`, branch `main`, main file `app.py`.
3. **Advanced settings** → **Python version** 3.14 (the version the tests run on; 3.11 or newer is needed). It
   cannot be changed later without deleting and redeploying the app.
4. **Secrets**: paste top-level TOML keys (they become environment variables, which `config.py` reads):

```toml
OPENROUTER_API_KEY = "..."      # key of the provider used by MODEL_SECOND
MODEL_SECOND = "..."            # <provider>:<model name>, same value as in your .env
DEMO_PASSWORD = "..."           # recommended for a public link; empty = no gate
MAX_REQUESTS_PER_SESSION = "10"
ALLOWED_MODELS = ""             # e.g. "MODEL_CLAUDE"; then also set MODEL_CLAUDE and ANTHROPIC_API_KEY
```

Every other key of `.env.example` is optional here because it has a default in `config.py`. Dependencies come from
`requirements.txt` (runtime only, no dev tools), with exact versions from `constraints.txt`. After a change in either
file or in the secrets, reboot the app. Reboot it also after a push that changes `src/`: the running process can
keep the old package while `app.py` is already new (seen on 2026-12-04). On the first start the app creates and seeds the database.

**Cost protection.** The password, the request limit and the cheap default model only slow misuse down: a page reload
starts a new session with a new limit. **Set a spend or credit limit on every provider key in the provider's console**
and use a separate key for the demo.

**Errors.** The message ends with a short code: `(LLM 401)` wrong or missing API key, `(LLM 402)` no credits,
`(LLM 429)` rate limit, `(LLM)` other model problem, `(DB)` database, `(APP)` anything else. The full traceback, with keys
masked, is in the app's log (**Manage app** in the lower right corner, for the owner).

**Sleep.** An app without traffic for 12 hours goes to sleep; a visitor wakes it with "Yes, get this app back up!".
Open it shortly before a presentation. After a push that changes `data/seed/`, reboot the app, because an existing
database is not seeded again.

Local secrets can also go into `.streamlit/secrets.toml` (git-ignored).

## Cities

A trip can be planned in **Baku, Sheki, Gabala, Ganja, Shamakhi, Quba, Qusar, Zaqatala, Ismayilli, Sumgait,
Mingachevir, Naftalan, Goygol and Nakhchivan**. Azerbaijani and English spellings both work (Quba /
Guba, Gəncə / Ganja …). Lankaran, Shusha, Masally, Astara and Tbilisi are known by name but have no places yet, so
the agent says so and lists the cities it can plan for.

Place names and coordinates: © OpenStreetMap contributors, [ODbL](https://www.openstreetmap.org/copyright),
read through the Overpass API. **Prices are sample estimates**, not real prices. To rebuild the data:

```bash
python scripts/fetch_city_osm.py     # raw OSM data → data/raw/ (git-ignored)
python scripts/build_city_places.py  # → data/seed/ (same raw data, same output)
```

## Known limitations

- **Sample prices**: 14 cities, 250 places. Prices are not real: for the 11 added cities a script gives every place a
  step of a fixed price ladder per city tier, ordered by OSM stars and name; Baku, Sheki and Gabala have hand-set
  sample prices.
- **No public transport by default**: we have no real fare data, so buses are offered only if `PUBLIC_TRANSPORT_FARE` is
  set, only by the budget fixer, and with a guessed travel time. Walking uses the driving distance, because the public
  OSRM server has no walking profile.
- **The budget excludes travel to and from the city** (flights, trains, buses); the answer and the UI say so.
- **One currency**: the budget is checked in AZN; other currencies are not converted.
- **Public services**: the OSRM public demo server has no uptime guarantee (the agent falls back to a labelled
  straight-line estimate for the rest of the run); Open-Meteo forecasts cover 16 days.
- **The fixer is a local search**: it applies the swaps that save most (price and taxi rides) and stops as soon as the plan
  fits, at most 4 swaps in each of 3 rounds. It never removes a place, so "cheapest option found" is the cheapest plan it
  found with the same number of stops, not a proven minimum. A cheap restaurant may come again on another day.
- **LLM prose can be imprecise**: numbers come from code, but the explanatory text is written by the model
  (for example it once wrote "2 nights" for a 2-day trip while the cost table correctly used 1 night).
- **Small cities have few places** (Gabala: 6 restaurants), so a replacement can fail; the agent then says no
  unused place is left and keeps the plan.
- **Changes by kind**: "remove the restaurants" removes every restaurant of that day (you see it before you
  approve).
- **Simple schedule**: places are reordered only between meals (nearest neighbour); lunch waits for 13:00 and dinner for 19:00, so a day
  can have free time, and a long morning can push lunch later. Days that end after 22:00 get a warning.
- **Question answers are not verified by code**: the tools are limited, but "facts only from tools" is a prompt rule.
- **Online demo**: the request limit is per browser session and resets on a page reload; all visitors share one SQLite
  checkpoint file, separated only by a random thread id.
- **Short-term memory only** (one conversation thread); no user accounts.

## Future work

Real place data and live prices · multi-city trips with intercity routes · replanning when the forecast
changes · `.ics` calendar export · currency conversion · long-term user preferences · PostgreSQL ·
production hosting.
