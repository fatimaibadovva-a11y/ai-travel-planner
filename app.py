"""Streamlit demo UI for the AI Travel Planner. It calls only travel_planner.api.

The interface is available in Azerbaijani and English (selector in the sidebar). The agent's answer
always follows the language of the user's request. All UI texts live in ``TEXTS`` below.
Run: streamlit run app.py
"""

import re
import uuid
from collections.abc import Iterator
from typing import Any

import pandas as pd
import plotly.express as px
import streamlit as st

from travel_planner import api

LANGUAGES = {"az": "Azərbaycan dili", "en": "English"}

TEXTS: dict[str, dict[str, Any]] = {
    "az": {
        "sample_note": "Qiymətlər nümunə məlumatlara əsaslanan təxminlərdir.",
        "settings": "Ayarlar",
        "language": "Dil · Language",
        "model": "Model",
        "model_help": "Model adları .env faylından oxunur.",
        "model_not_set": "{key} (.env-də təyin edilməyib)",
        "new_chat": "Yeni söhbət",
        "chat_id": "Söhbət ID",
        "request": "Səfər sorğusu",
        "request_placeholder": "3 günlük Qəbələ səfəri, 2 nəfər, 400 AZN, 10 dekabrdan",
        "plan_button": "Planla",
        "working": "Agent işləyir…",
        "done": "Hazırdır",
        "new_day_plan": "**{day} üçün yeni plan:**",
        "approve": "Təsdiq et",
        "reject": "İmtina",
        "steps": "Agentin addımları",
        "per_night": "/ gecə",
        "temp": "🌡️ maks. / min.",
        "rain": "🌧️ Yağış ehtimalı",
        "weather": "Hava",
        "weather_bad": "⚠️ pis",
        "weather_ok": "✅ yaxşı",
        "no_forecast": "{date}: proqnoz hələ yoxdur (16 gündən uzaq tarix)",
        "weather_source": "Hava mənbəyi: {source} · alınma vaxtı: {fetched}",
        "costs": "💰 Xərclər",
        "transport_approx": (
            "Nəqliyyat təxminidir: OSRM əlçatan olmadığı üçün düz xətt məsafəsi götürülüb."
        ),
        "transport_osrm": "Nəqliyyat: OSRM yol məsafəsi əsasında.",
        "total": "Cəmi",
        "budget": "Büdcə",
        "left": "Qalır",
        "over": "Büdcəni aşır",
        "fixes": "Büdcə düzəlişi: {n} raund",
        "change_day": "Günü dəyiş",
        "change_placeholder": "ikinci günü dəyiş, daha çox qapalı yerlər",
        "change_button": "Dəyiş",
        "columns": {
            "time_slot": "vaxt",
            "name": "yer",
            "category": "növ",
            "indoor_outdoor": "qapalı/açıq",
            "price_range": "qiymət",
            "description": "izah",
            "amount": "məbləğ",
            "cost_category": "kateqoriya",
        },
        "slots": {"morning": "səhər", "afternoon": "günorta", "evening": "axşam"},
        "categories": {"hotel": "otel", "restaurant": "restoran", "attraction": "görməli yer"},
        "indoor": {"indoor": "qapalı", "outdoor": "açıq", "mixed": "qarışıq"},
        "cost_categories": {
            "accommodation": "yaşayış",
            "meals": "yemək",
            "activities": "fəaliyyətlər",
            "transport": "nəqliyyat",
        },
        "roles": {
            "MODEL_CLAUDE": "əsas model",
            "MODEL_SECOND": "ikinci model",
            "MODEL_OPEN": "açıq model",
        },
        "nodes": {
            "parse_request": "📝 Sorğu təhlil edilir",
            "ask_user": "❓ Çatışmayan məlumat soruşulur",
            "finalize_plan": "🗺️ Gün-gün plan qurulur",
            "compute": "💰 Xərclər hesablanır və büdcə yoxlanır",
            "fixer": "🔁 Büdcə düzəlişi: daha ucuz yerlər seçilir",
            "update_day": "✏️ Yeni gün hazırlanır",
            "approve": "✅ Qərarınız tətbiq edilir",
            "waiting": "⏸️ Təsdiqiniz gözlənilir",
            "limit_reached": "⛔ Limitə çatıldı",
            "final": "💬 Cavab yazılır",
        },
        "tools": {
            "get_weather": "🌦️ Hava proqnozu alınır (Open-Meteo)",
            "search_places": "📍 Yerlər axtarılır (verilənlər bazası)",
            "distance": "🚕 Məsafələr hesablanır (OSRM)",
        },
    },
    "en": {
        "sample_note": "Prices are estimates based on sample data.",
        "settings": "Settings",
        "language": "Dil · Language",
        "model": "Model",
        "model_help": "Model names are read from the .env file.",
        "model_not_set": "{key} (not set in .env)",
        "new_chat": "New conversation",
        "chat_id": "Conversation ID",
        "request": "Trip request",
        "request_placeholder": "3-day trip to Gabala, 2 people, 400 AZN, from December 10",
        "plan_button": "Plan",
        "working": "The agent is working…",
        "done": "Done",
        "new_day_plan": "**New plan for {day}:**",
        "approve": "Approve",
        "reject": "Reject",
        "steps": "Agent steps",
        "per_night": "/ night",
        "temp": "🌡️ max / min",
        "rain": "🌧️ Chance of rain",
        "weather": "Weather",
        "weather_bad": "⚠️ bad",
        "weather_ok": "✅ good",
        "no_forecast": "{date}: no forecast yet (more than 16 days ahead)",
        "weather_source": "Weather source: {source} · fetched at: {fetched}",
        "costs": "💰 Costs",
        "transport_approx": (
            "Transport is approximate: OSRM was unavailable, so straight-line distance was used."
        ),
        "transport_osrm": "Transport: based on OSRM road distance.",
        "total": "Total",
        "budget": "Budget",
        "left": "Left",
        "over": "Over budget",
        "fixes": "Budget fixes: {n} round(s)",
        "change_day": "Change a day",
        "change_placeholder": "change day two, more indoor places",
        "change_button": "Change",
        "columns": {
            "time_slot": "time",
            "name": "place",
            "category": "type",
            "indoor_outdoor": "indoor/outdoor",
            "price_range": "price",
            "description": "details",
            "amount": "amount",
            "cost_category": "category",
        },
        "slots": {"morning": "morning", "afternoon": "afternoon", "evening": "evening"},
        "categories": {"hotel": "hotel", "restaurant": "restaurant", "attraction": "attraction"},
        "indoor": {"indoor": "indoor", "outdoor": "outdoor", "mixed": "mixed"},
        "cost_categories": {
            "accommodation": "accommodation",
            "meals": "meals",
            "activities": "activities",
            "transport": "transport",
        },
        "roles": {
            "MODEL_CLAUDE": "main model",
            "MODEL_SECOND": "second model",
            "MODEL_OPEN": "open-weight model",
        },
        "nodes": {
            "parse_request": "📝 Reading the request",
            "ask_user": "❓ Asking for missing details",
            "finalize_plan": "🗺️ Building the day-by-day plan",
            "compute": "💰 Calculating costs and checking the budget",
            "fixer": "🔁 Budget fix: choosing cheaper places",
            "update_day": "✏️ Preparing the new day",
            "approve": "✅ Applying your decision",
            "waiting": "⏸️ Waiting for your approval",
            "limit_reached": "⛔ Limit reached",
            "final": "💬 Writing the answer",
        },
        "tools": {
            "get_weather": "🌦️ Getting the weather forecast (Open-Meteo)",
            "search_places": "📍 Searching places (database)",
            "distance": "🚕 Calculating distances (OSRM)",
        },
    },
}
VENDORS = {"anthropic": "Anthropic", "openai": "OpenAI", "qwen": "Alibaba", "meta-llama": "Meta"}


# --- helpers -------------------------------------------------------------------------------------


def ordinal(n: int) -> str:
    """Azerbaijani ordinal: 1-ci, 2-ci, 3-cü, 4-cü, 6-cı, 9-cu, 10-cu, 20-ci …"""
    units = {1: "ci", 2: "ci", 3: "cü", 4: "cü", 5: "ci", 6: "cı", 7: "ci", 8: "ci", 9: "cu"}
    tens = {1: "cu", 2: "ci", 3: "cu", 4: "cı", 5: "ci", 6: "cı", 7: "ci", 8: "ci", 9: "cı"}
    if n % 10:
        return f"{n}-{units[n % 10]}"
    return f"{n}-{tens.get((n // 10) % 10, 'cü')}"  # 100 → 100-cü


def day_label(n: int, lang: str) -> str:
    return f"{ordinal(n)} gün" if lang == "az" else f"Day {n}"


def pretty_model_name(name: str) -> str:
    """'claude-sonnet-5-5' → 'Claude Sonnet 5.5'; 'openai/gpt-6-luna' → 'GPT-6 Luna'."""
    words: list[str] = []
    for part in name.split("/")[-1].split("-"):
        if re.fullmatch(r"\d{4,}", part):  # snapshot dates such as 2507 or 20261026
            continue
        if part.isdigit() and words and re.search(r"\d$", words[-1]):
            words[-1] += f".{part}"  # 5-5 → 5.5
        elif part.isdigit() and words and words[-1] == "GPT":
            words[-1] += f"-{part}"  # gpt-6 → GPT-6
        elif part in ("gpt", "llm") or re.fullmatch(r"[a-z]?\d+[a-z]", part):
            words.append(part.upper())  # 235b → 235B, a22b → A22B
        else:
            words.append(part[:1].upper() + part[1:])
    return " ".join(words)


def model_label(key: str, spec: tuple[str, str] | None, lang: str) -> str:
    texts = TEXTS[lang]
    if spec is None:
        return texts["model_not_set"].format(key=key)
    provider, name = spec
    vendor_id = name.split("/")[0] if "/" in name else provider
    vendor = VENDORS.get(vendor_id, vendor_id.title())
    via = " · OpenRouter" if provider == "openrouter" else ""
    return f"{pretty_model_name(name)} — {vendor}, {texts['roles'].get(key, key)}{via}"


def step_keys(event: dict[str, Any]) -> list[str]:
    """Language-independent step keys for one progress event ('node:x' or 'tool:y')."""
    node, tools = event["node"], event["tools"]
    if node == "approve" and "waiting for approval" in tools:
        return ["node:waiting"]
    if node == "tools":
        return [f"tool:{t}" for t in tools if t in TEXTS["en"]["tools"]]
    return [f"node:{node}"] if node in TEXTS["en"]["nodes"] else []  # planner etc. are not shown


def step_text(key: str, lang: str) -> str:
    kind, _, name = key.partition(":")
    return TEXTS[lang]["tools" if kind == "tool" else "nodes"].get(name, name)


def translate_prefix(line: str, labels: dict[str, str]) -> str:
    """'morning: Maiden Tower' → 'səhər: Maiden Tower'; 'hotel: A → B' → 'otel: A → B'."""
    head, sep, rest = line.partition(": ")
    return f"{labels.get(head, head)}: {rest}" if sep else line


# --- page state ----------------------------------------------------------------------------------

st.set_page_config(page_title="AI Travel Planner", page_icon="🧳", layout="wide")
st.session_state.setdefault("thread_id", uuid.uuid4().hex)
st.session_state.setdefault("result", None)
st.session_state.setdefault("steps", [])
st.session_state.setdefault("ui_lang", "az")


def run(events: Iterator[dict[str, Any]], lang: str) -> None:
    """Show progress while the agent works, then store the result and redraw the page."""
    steps: list[str] = []
    result: dict[str, Any] | None = None
    with st.status(TEXTS[lang]["working"], expanded=True) as status:
        for event in events:
            if event["type"] == "progress":
                for key in step_keys(event):
                    if not steps or steps[-1] != key:  # no repeated lines in a row
                        steps.append(key)
                        st.write(step_text(key, lang))
            else:
                result = event["result"]
        status.update(label=TEXTS[lang]["done"], state="complete", expanded=False)
    st.session_state.result = result
    st.session_state.steps = steps
    st.rerun()


# --- sidebar -------------------------------------------------------------------------------------

with st.sidebar:
    lang: str = st.radio(
        TEXTS["az"]["language"],
        list(LANGUAGES),
        format_func=LANGUAGES.get,
        key="ui_lang",
        horizontal=True,
    )
    T = TEXTS[lang]
    st.header(T["settings"])
    options = api.model_options()
    model_key = st.selectbox(
        T["model"],
        list(options),
        format_func=lambda key: model_label(key, options[key], lang),
        help=T["model_help"],
    )
    if st.button(T["new_chat"]):
        st.session_state.thread_id = uuid.uuid4().hex
        st.session_state.result = None
        st.session_state.steps = []
        st.rerun()
    st.caption(f"{T['chat_id']}: `{st.session_state.thread_id[:8]}`")

# --- request -------------------------------------------------------------------------------------

st.title("🧳 AI Travel Planner")
st.caption(T["sample_note"])

with st.form("request", clear_on_submit=False):
    text = st.text_area(T["request"], placeholder=T["request_placeholder"], height=90)
    if st.form_submit_button(T["plan_button"], type="primary") and text.strip():
        run(api.plan_trip(text.strip(), st.session_state.thread_id, model_key), lang)

result: dict[str, Any] | None = st.session_state.result
if not result:
    st.stop()

# --- answer and approval -------------------------------------------------------------------------

data: dict[str, Any] = result.get("data") or {}
if result["status"] in ("limit", "error"):
    st.error(result["answer"])
elif result["answer"]:
    with st.chat_message("assistant"):
        st.markdown(result["answer"])

if result["status"] == "needs_approval":
    pending = result["pending_approval"] or {}
    day_number = pending.get("day_number") or 0
    st.warning(
        T["new_day_plan"].format(day=day_label(day_number, lang))
        + "\n\n"
        + "\n".join(
            f"- {translate_prefix(line, T['slots'])}" for line in pending.get("new_day", [])
        )
    )
    approve_col, reject_col, _ = st.columns([1, 1, 4])
    if approve_col.button(T["approve"], type="primary"):
        run(api.approve_update(st.session_state.thread_id, True, model_key), lang)
    if reject_col.button(T["reject"]):
        run(api.approve_update(st.session_state.thread_id, False, model_key), lang)

with st.expander(T["steps"]):
    st.markdown(
        "\n".join(f"{i}. {step_text(key, lang)}" for i, key in enumerate(st.session_state.steps, 1))
        or "—"
    )

plan = data.get("plan")
if not plan:
    st.stop()

# --- plan: hotel, days, weather ------------------------------------------------------------------

columns = T["columns"]
weather = data.get("weather") or {}
weather_by_date = {day["date"]: day for day in weather.get("days", [])}
if plan.get("hotel"):
    hotel = plan["hotel"]
    st.subheader(f"🏨 {hotel['name']}")
    st.caption(f"{hotel['price_range']} {T['per_night']}")

tabs = st.tabs([day_label(d["day_number"], lang) for d in plan["days"]])
for tab, day in zip(tabs, plan["days"], strict=True):
    with tab:
        forecast = weather_by_date.get(day["date"])
        if forecast:
            c1, c2, c3 = st.columns(3)
            c1.metric(T["temp"], f"{forecast['temp_max_c']}° / {forecast['temp_min_c']}°")
            c2.metric(T["rain"], f"{forecast['precipitation_probability'] or 0}%")
            c3.metric(
                T["weather"], T["weather_bad"] if forecast["is_bad_weather"] else T["weather_ok"]
            )
        elif day["date"] in weather.get("out_of_horizon_dates", []):
            st.info(T["no_forecast"].format(date=day["date"]))
        items = pd.DataFrame(day["items"])
        for column, labels in (
            ("time_slot", T["slots"]),
            ("category", T["categories"]),
            ("indoor_outdoor", T["indoor"]),
        ):
            if column in items:
                items[column] = items[column].map(lambda v, m=labels: m.get(v, v))
        st.dataframe(items.rename(columns=columns), hide_index=True, use_container_width=True)
        st.caption(day["date"])
if weather:
    st.caption(
        T["weather_source"].format(source=weather.get("source"), fetched=weather.get("fetched_at"))
    )

# --- cost and budget -----------------------------------------------------------------------------

cost, check = data.get("cost"), data.get("budget_check")
if cost:
    st.subheader(T["costs"])
    left, right = st.columns([1, 1])
    category_col, amount_col = columns["cost_category"], columns["amount"]
    totals = pd.DataFrame(
        {
            category_col: list(T["cost_categories"].values()),
            amount_col: [float(cost[k]) for k in T["cost_categories"]],
        }
    )
    left.plotly_chart(
        px.bar(
            totals,
            x=category_col,
            y=amount_col,
            text=amount_col,
            labels={amount_col: cost["currency"]},
        ),
        use_container_width=True,
    )
    left.caption(
        T["transport_approx"] if cost.get("transport_approximate") else T["transport_osrm"]
    )
    cost_items = pd.DataFrame(cost["items"])
    if "category" in cost_items:
        cost_items["category"] = cost_items["category"].map(
            lambda v: T["cost_categories"].get(v, v)
        )
    right.dataframe(
        cost_items.drop(columns=["place_id"], errors="ignore").rename(
            columns={
                "category": category_col,
                "description": columns["description"],
                "amount": amount_col,
            }
        ),
        hide_index=True,
        use_container_width=True,
    )
    if check:
        m1, m2, m3 = st.columns(3)  # full width: the right column is too narrow for the numbers
        m1.metric(T["total"], f"{cost['total']} {cost['currency']}")
        m2.metric(T["budget"], f"{data.get('trip', {}).get('budget')} {check['currency']}")
        if check["within_budget"]:
            m3.metric(T["left"], f"{check['remaining']}")
        else:
            m3.metric(T["over"], f"{check['excess']}", delta=f"-{check['excess']}")
    if data.get("fix_round"):
        with st.expander(T["fixes"].format(n=data["fix_round"])):
            st.write(
                "\n".join(
                    f"- {translate_prefix(line, T['categories'])}"
                    for line in data.get("fix_log", [])
                )
                or "—"
            )
    st.info(T["sample_note"])

# --- change one day ------------------------------------------------------------------------------

if result["status"] != "needs_approval":
    with st.form("change_day"):
        change = st.text_input(T["change_day"], placeholder=T["change_placeholder"])
        if st.form_submit_button(T["change_button"]) and change.strip():
            run(api.update_day(change.strip(), st.session_state.thread_id, model_key), lang)
