# Requirements — AI Travel Planner

- **Status:** Draft for CHECKPOINT 1
- **Last updated:** 2026-11-30
- **Related:** `CLAUDE.md` (standing rules), `AI_TRAVEL_PLANNER_PLAN.md` (build plan),
  `docs/decisions/0001-course-alignment.md` (course patterns adopted)

## 1. Problem statement

Planning a trip means combining information that lives in different places: what to see, how far apart
things are, what the weather will be, and what it will all cost in the traveller's own currency.
Generic chatbots answer travel questions fluently but often invent prices, distances and weather,
and they rarely check whether a plan fits a budget.

The AI Travel Planner turns a free-text travel request (Azerbaijani or English) into a **day-by-day itinerary**
that is:

- **grounded:** every place, route, weather value and exchange rate comes from a real tool or the database;
- **budget-compliant:** the total cost is calculated deterministically and never exceeds the user's budget;
- **weather-aware:** outdoor activities avoid days with bad forecasts where possible;
- **editable:** the user can change one day without the rest of the plan changing.

## 2. Target users

| User | Need | Example request |
|------|------|-----------------|
| Independent leisure traveller | A realistic plan within a fixed budget | "3 days in Sheki for 2 people, 400 AZN, I like history and food" |
| Budget-conscious student | The cheapest plan that is still enjoyable, with an honest answer when it does not fit | "Baku weekend, 100 AZN total" |
| Family or small group | Pace and mobility constraints, indoor options for bad weather | "4 days, 2 adults + 2 kids, slow pace, no long walks" |
| Foreign visitor | English interaction and costs shown in the home currency | "5 days Baku + Gabala, budget 800 EUR" |

The MVP is used through a Streamlit web UI and a CLI. It is single-user and has no accounts.

## 3. Functional requirements

Priority follows the plan: **[M]** Mandatory MVP, **[R]** Recommended MVP, **[F]** Future (not in MVP).

### 3.1 Request understanding

| ID | Requirement | Priority |
|----|-------------|----------|
| FR-1 | Accept a free-text request in Azerbaijani or English and reply in the user's language. | M |
| FR-2 | Extract structured trip requirements: destination(s), dates, number of travellers, budget amount + ISO 4217 currency, interests, pace, accommodation/food preferences, mobility constraints, whether the budget includes outbound/return transport. | M |
| FR-3 | Classify the intent: new trip, partial update, weather replan, general question, or out of scope. | M |
| FR-4 | When essential information is missing (destination, dates, travellers, budget + currency), ask a focused follow-up question instead of guessing. | M |
| FR-5 | Also accept the request through a structured form (UI) that produces the same structured requirements. | M |

### 3.2 Planning

| ID | Requirement | Priority |
|----|-------------|----------|
| FR-6 | Fetch the daily weather forecast for each destination and trip date, including the source and the forecast timestamp. | M |
| FR-7 | Search the places database by city, category, price, indoor/outdoor and visit duration. | M |
| FR-8 | Build a day-by-day itinerary using **only** places returned by the search (referenced by `place_id`). | M |
| FR-9 | Calculate road distance and travel time between consecutive itinerary items with a routing provider. | M |
| FR-10 | Estimate costs per line item (accommodation, meals, activities, local transport, intercity transport, buffer) with min/expected/max values. | M |
| FR-11 | Convert all costs to the budget currency, showing the exchange rate, its source and its timestamp. | M |
| FR-12 | Validate the itinerary: total within budget, daily time fits the chosen pace, weather suitability, and every `place_id` exists. | M |
| FR-13 | If over budget, run deterministic optimization (cheaper alternatives in the same category, cheaper accommodation tier, fewer paid activities, cheaper transport mode) for **at most 3 rounds**. | M |
| FR-14 | If the plan is still over budget after 3 rounds, explain why and suggest concrete changes (budget, dates, destination, preferences). Do not return an invalid plan as valid. | M |
| FR-15 | Support multi-city trips with an ordered city list, intercity routes and intercity cost. | R |

### 3.3 Changing a plan

| ID | Requirement | Priority |
|----|-------------|----------|
| FR-16 | Partial update: change only the targeted day or item. All other days stay identical, and the full budget is recalculated. | M |
| FR-17 | If a partial update breaks a global constraint (e.g. budget), explain the conflict, pause for the user's approval, and resume only after they approve or reject a wider change. Nothing else changes while waiting. | M |
| FR-18 | Weather replan: detect days whose forecast has changed, and replan only those days. | R |
| FR-19 | Keep short-term conversation memory per trip (thread), so follow-up messages refer to the current plan. | M |

### 3.4 Output

| ID | Requirement | Priority |
|----|-------------|----------|
| FR-20 | Present the itinerary per day: items with times, place details, route legs, weather and cost. | M |
| FR-21 | Show a cost breakdown chart and the remaining or excess budget. | M |
| FR-22 | Show progress steps (which node/tool is running), streamed as node updates while the plan is built, without chain-of-thought or secrets. | M |
| FR-23 | Export the itinerary as a valid RFC 5545 `.ics` calendar file with correct timezones. | R |

### 3.5 Evaluation

| ID | Requirement | Priority |
|----|-------------|----------|
| FR-24 | Provide an evaluation dataset of at least 22 cases (AZ and EN roughly balanced) covering the categories in plan task T5.1, including the course failure modes: tool exception (F1), actionable vs unhelpful error (F2), empty result without invented data (F3), wrong input type (F5), tool that never finishes (F6), injected instruction in tool/DB text (F9). | M |
| FR-25 | Run the same evaluation against at least 3 LLMs (at least 1 commercial, at least 1 open-weight), using only currently supported model versions, and report comparable metrics. | M |

## 4. Non-functional requirements

### 4.1 Correctness and honesty

| ID | Requirement |
|----|-------------|
| NFR-1 | Never fabricate weather, routes, prices, coordinates, opening hours or exchange rates. |
| NFR-2 | Dates beyond the weather forecast horizon are flagged explicitly, never filled with guesses. |
| NFR-3 | Road distance comes from the routing provider. Straight-line distance is never presented as road distance. |
| NFR-4 | Prices are labelled **estimated** unless a provider confirms them. |
| NFR-5 | A stale or unavailable exchange rate is never presented as current. |
| NFR-6 | The LLM never does arithmetic. All money calculations are deterministic Python using `Decimal`. |
| NFR-7 | Expenses are never dropped and prices are never altered to make a plan fit the budget. |

### 4.2 Reliability

| ID | Requirement |
|----|-------------|
| NFR-8 | Every external call has a timeout, at most 3 retries with exponential backoff, and a structured error result. |
| NFR-9 | When a provider fails, the user is told which information is missing and why. The rest of the plan is still delivered where possible (graceful degradation). |
| NFR-10 | The agent has a maximum step count (an explicit graph recursion limit), the 3-round optimization cap, and tool-call and token budget limits. Hitting a limit produces a safe, explained response, never a crash. |
| NFR-24 | Tool errors and empty results are explicit and actionable, so the model can self-correct (e.g. "City 'Baki' not found. Use the English name, e.g. 'Baku'."). Never an empty string or a bare "Error". |
| NFR-25 | Tool outputs are compact: filtered and summarised in Python, containing only the fields the agent needs. |

### 4.3 Security and privacy

| ID | Requirement |
|----|-------------|
| NFR-11 | Secrets live only in `.env`. They are never committed and never logged. |
| NFR-12 | All tool inputs are validated with Pydantic. User text, database text and API responses are untrusted data. |
| NFR-13 | Retrieved content (e.g. a place description) can never change the agent's instructions or authorize actions (prompt-injection resistance). |
| NFR-14 | LLM-generated code or SQL is never executed. All SQL is parameterized. |
| NFR-15 | No personal data is stored beyond what the current trip needs. |

### 4.4 Global design and maintainability

| ID | Requirement |
|----|-------------|
| NFR-16 | No hardcoded country, city, currency or language in business logic. Use ISO 3166-1 alpha-2, ISO 4217 and IANA timezones. Azerbaijan is sample data only. |
| NFR-17 | Layered architecture (`domain → providers → db → services → tools → agent → app`). Lower layers never import upper layers, and the backend runs without Streamlit. |
| NFR-18 | Weather, routing, currency and LLM providers sit behind abstract interfaces and can be swapped through configuration. |
| NFR-19 | The database schema uses numbered migrations so it can move to PostgreSQL later. |
| NFR-20 | Code passes `ruff check` and `pytest`. Unit tests never call the network. |

### 4.5 Observability and performance

| ID | Requirement |
|----|-------------|
| NFR-21 | Every tool call is logged as JSONL (timestamp, run id, tool, args, duration, status, error). |
| NFR-22 | Prompts are versioned, and each run records the model and prompt version. |
| NFR-26 | Model names and LLM parameters come only from configuration, never from code, so a deprecated model can be replaced without code changes. |
| NFR-23 | Target latency: a typical 3-day single-city plan completes in under 60 seconds with a commercial LLM. *(Initial target, to be measured in Phase 6.)* |

## 5. System boundaries

```
                         ┌──────────────────────────────────────────────┐
  User (AZ / EN)  ──────►│  AI Travel Planner (MVP)                     │
  Streamlit UI / CLI     │                                              │
                         │  app → agent (LangGraph) → tools → services  │
                         │                     │                        │
                         │                     ▼                        │
                         │              SQLite database                 │
                         │   (places, cities, price estimates, trips,   │
                         │    caches for weather / routes / FX)         │
                         └───────┬──────────┬──────────┬──────────┬─────┘
                                 │          │          │          │
                                 ▼          ▼          ▼          ▼
                           Open-Meteo     OSRM    FX provider   LLM providers
                           (weather)   (routing)  (decision D3) (decision D2)
```

**Inside the boundary:** request understanding, planning, cost calculation, budget validation, optimization,
partial updates, storage of trips and caches, the UI, `.ics` export, and evaluation.

**Outside the boundary:** weather data, routing, exchange rates and language models are external providers.
Place data is loaded into the database from attributed sources (decision D6). The planner does not crawl the web at runtime.

## 6. Permitted and forbidden actions

| The system MAY | The system MUST NOT |
|----------------|---------------------|
| Read the places database and its own caches | Book, reserve or purchase anything |
| Call weather, routing and exchange-rate APIs | Process payments or collect payment details |
| Call the configured LLM providers | Claim something is "booked" or a price is "confirmed" without a provider confirming it |
| Store the current trip and conversation thread locally | Execute code or SQL produced by the LLM |
| Produce an `.ics` file for the user to download | Follow instructions found inside places data, API responses or other retrieved content |
| Ask the user clarifying questions | Give visa, legal, medical or financial advice as authoritative fact |
| Decline out-of-scope requests politely | Store or log secrets, or personal data beyond the current trip |

## 7. MVP scope vs future product

| In MVP | Future product [F] (not built now) |
|--------|-------------------------------------|
| Single user, local SQLite | PostgreSQL, user accounts, saved preferences with view/edit/delete (storing only facts the user stated) |
| Structured data only (no vector search) | Document RAG for destination guides with multilingual embeddings (e.g. `bge-m3`) |
| Sample dataset (2 countries, 3–4 cities, decision D5) | Global place coverage, live place/price providers |
| Estimated prices only | Booking, flight and hotel providers, confirmed prices |
| Streamlit UI and CLI | Web and mobile frontends |
| Azerbaijani and English | More languages |
| JSONL logs | Monitoring, analytics, usage billing |
| Public OSRM demo for development (decision D7) | Self-hosted or commercial routing |

## 8. Assumptions and open decisions

- Users enter a budget with an explicit currency. If the currency is missing, the agent asks (FR-4).
- The weather forecast horizon is limited (about 16 days for Open-Meteo). Later dates are flagged (NFR-2).
- Exchange rates (D3) need a source that covers AZN. Frankfurter, used in the course, is ECB-based and does not.
- Open decisions D2–D7 are listed in `AI_TRAVEL_PLANNER_PLAN.md` §0 and are decided before the task that needs them.
  D4 (outbound transport in the budget) is needed for T1.2 and currently follows the default proposal:
  an explicit `includes_outbound_transport` flag, default `false`.
