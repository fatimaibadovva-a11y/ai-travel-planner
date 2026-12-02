"""Streamlit demo UI for the AI Travel Planner. It calls only travel_planner.api.

The interface is in Azerbaijani; the agent's answer follows the language of the request.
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

SAMPLE_NOTE = "Qiymətlər nümunə məlumatlara əsaslanan təxminlərdir."

# --- Azerbaijani labels for values that come from the agent --------------------------------------

STEP_LABELS = {  # graph node → readable step (None = not shown)
    "parse_request": "📝 Sorğu təhlil edilir",
    "ask_user": "❓ Çatışmayan məlumat soruşulur",
    "planner": None,  # the tools it asks for are shown when the "tools" node runs them
    "finalize_plan": "🗺️ Gün-gün plan qurulur",
    "compute": "💰 Xərclər hesablanır və büdcə yoxlanır",
    "fixer": "🔁 Büdcə düzəlişi: daha ucuz yerlər seçilir",
    "update_day": "✏️ Yeni gün hazırlanır",
    "approve": "✅ Qərarınız tətbiq edilir",
    "limit_reached": "⛔ Limitə çatıldı",
    "final": "💬 Cavab yazılır",
}
TOOL_LABELS = {
    "get_weather": "🌦️ Hava proqnozu alınır (Open-Meteo)",
    "search_places": "📍 Yerlər axtarılır (verilənlər bazası)",
    "distance": "🚕 Məsafələr hesablanır (OSRM)",
}
SLOTS = {"morning": "səhər", "afternoon": "günorta", "evening": "axşam"}
CATEGORIES = {"hotel": "otel", "restaurant": "restoran", "attraction": "görməli yer"}
INDOOR = {"indoor": "qapalı", "outdoor": "açıq", "mixed": "qarışıq"}
COST_CATEGORIES = {
    "accommodation": "yaşayış",
    "meals": "yemək",
    "activities": "fəaliyyətlər",
    "transport": "nəqliyyat",
}
VENDORS = {"anthropic": "Anthropic", "openai": "OpenAI", "qwen": "Alibaba", "meta-llama": "Meta"}
MODEL_ROLES = {
    "MODEL_CLAUDE": "əsas model",
    "MODEL_SECOND": "ikinci model",
    "MODEL_OPEN": "açıq model",
}


def ordinal(n: int) -> str:
    """Azerbaijani ordinal: 1-ci, 2-ci, 3-cü, 4-cü, 6-cı, 9-cu, 10-cu, 20-ci …"""
    units = {1: "ci", 2: "ci", 3: "cü", 4: "cü", 5: "ci", 6: "cı", 7: "ci", 8: "ci", 9: "cu"}
    tens = {1: "cu", 2: "ci", 3: "cu", 4: "cı", 5: "ci", 6: "cı", 7: "ci", 8: "ci", 9: "cı"}
    if n % 10:
        return f"{n}-{units[n % 10]}"
    return f"{n}-{tens.get((n // 10) % 10, 'cü')}"  # 100 → 100-cü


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


def model_label(key: str, spec: tuple[str, str] | None) -> str:
    if spec is None:
        return f"{key} (.env-də təyin edilməyib)"
    provider, name = spec
    vendor_id = name.split("/")[0] if "/" in name else provider
    vendor = VENDORS.get(vendor_id, vendor_id.title())
    via = " · OpenRouter" if provider == "openrouter" else ""
    return f"{pretty_model_name(name)} — {vendor}, {MODEL_ROLES.get(key, key)}{via}"


def step_lines(event: dict[str, Any]) -> list[str]:
    node, tools = event["node"], event["tools"]
    if node == "approve" and "waiting for approval" in tools:
        return ["⏸️ Təsdiqiniz gözlənilir"]
    if node == "tools":
        return [TOOL_LABELS[t] for t in tools if t in TOOL_LABELS]
    label = STEP_LABELS.get(node)
    return [label] if label else []


def slot_line(line: str) -> str:
    """'morning: Maiden Tower' → 'səhər: Maiden Tower'."""
    slot, sep, rest = line.partition(": ")
    return f"{SLOTS.get(slot, slot)}: {rest}" if sep else line


def fix_line(line: str) -> str:
    """'hotel: A → B' → 'otel: A → B'."""
    kind, sep, rest = line.partition(": ")
    return f"{CATEGORIES.get(kind, kind)}: {rest}" if sep else line


# --- page state ----------------------------------------------------------------------------------

st.set_page_config(page_title="AI Travel Planner", page_icon="🧳", layout="wide")
st.session_state.setdefault("thread_id", uuid.uuid4().hex)
st.session_state.setdefault("result", None)
st.session_state.setdefault("steps", [])


def run(events: Iterator[dict[str, Any]]) -> None:
    """Show progress while the agent works, then store the result and redraw the page."""
    steps: list[str] = []
    result: dict[str, Any] | None = None
    with st.status("Agent işləyir…", expanded=True) as status:
        for event in events:
            if event["type"] == "progress":
                for line in step_lines(event):
                    if not steps or steps[-1] != line:  # no repeated lines in a row
                        steps.append(line)
                        st.write(line)
            else:
                result = event["result"]
        status.update(label="Hazırdır", state="complete", expanded=False)
    st.session_state.result = result
    st.session_state.steps = steps
    st.rerun()


# --- sidebar -------------------------------------------------------------------------------------

with st.sidebar:
    st.header("Ayarlar")
    options = api.model_options()
    model_key = st.selectbox(
        "Model",
        list(options),
        format_func=lambda key: model_label(key, options[key]),
        help="Model adları .env faylından oxunur.",
    )
    if st.button("Yeni söhbət"):
        st.session_state.thread_id = uuid.uuid4().hex
        st.session_state.result = None
        st.session_state.steps = []
        st.rerun()
    st.caption(f"Söhbət ID: `{st.session_state.thread_id[:8]}`")

# --- request -------------------------------------------------------------------------------------

st.title("🧳 AI Travel Planner")
st.caption(SAMPLE_NOTE)

with st.form("request", clear_on_submit=False):
    text = st.text_area(
        "Səfər sorğusu",
        placeholder="3 günlük Qəbələ səfəri, 2 nəfər, 400 AZN, 10 dekabrdan",
        height=90,
    )
    if st.form_submit_button("Planla", type="primary") and text.strip():
        run(api.plan_trip(text.strip(), st.session_state.thread_id, model_key))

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
        f"**{ordinal(day_number)} gün üçün yeni plan:**\n\n"
        + "\n".join(f"- {slot_line(line)}" for line in pending.get("new_day", []))
    )
    approve_col, reject_col, _ = st.columns([1, 1, 4])
    if approve_col.button("Təsdiq et", type="primary"):
        run(api.approve_update(st.session_state.thread_id, True, model_key))
    if reject_col.button("İmtina"):
        run(api.approve_update(st.session_state.thread_id, False, model_key))

with st.expander("Agentin addımları"):
    st.markdown("\n".join(f"{i}. {s}" for i, s in enumerate(st.session_state.steps, 1)) or "—")

plan = data.get("plan")
if not plan:
    st.stop()

# --- plan: hotel, days, weather ------------------------------------------------------------------

weather = data.get("weather") or {}
weather_by_date = {day["date"]: day for day in weather.get("days", [])}
if plan.get("hotel"):
    hotel = plan["hotel"]
    st.subheader(f"🏨 {hotel['name']}")
    st.caption(f"{hotel['price_range']} / gecə")

tabs = st.tabs([f"{ordinal(d['day_number'])} gün" for d in plan["days"]])
for tab, day in zip(tabs, plan["days"], strict=True):
    with tab:
        forecast = weather_by_date.get(day["date"])
        if forecast:
            c1, c2, c3 = st.columns(3)
            c1.metric("🌡️ maks. / min.", f"{forecast['temp_max_c']}° / {forecast['temp_min_c']}°")
            c2.metric("🌧️ Yağış ehtimalı", f"{forecast['precipitation_probability'] or 0}%")
            c3.metric("Hava", "⚠️ pis" if forecast["is_bad_weather"] else "✅ yaxşı")
        elif day["date"] in weather.get("out_of_horizon_dates", []):
            st.info(f"{day['date']}: proqnoz hələ yoxdur (16 gündən uzaq tarix)")
        items = pd.DataFrame(day["items"])
        for column, labels in (
            ("time_slot", SLOTS),
            ("category", CATEGORIES),
            ("indoor_outdoor", INDOOR),
        ):
            if column in items:
                items[column] = items[column].map(lambda v, m=labels: m.get(v, v))
        st.dataframe(
            items.rename(
                columns={
                    "time_slot": "vaxt",
                    "name": "yer",
                    "category": "növ",
                    "indoor_outdoor": "qapalı/açıq",
                    "price_range": "qiymət",
                }
            ),
            hide_index=True,
            use_container_width=True,
        )
        st.caption(day["date"])
if weather:
    st.caption(f"Hava mənbəyi: {weather.get('source')} · alınma vaxtı: {weather.get('fetched_at')}")

# --- cost and budget -----------------------------------------------------------------------------

cost, check = data.get("cost"), data.get("budget_check")
if cost:
    st.subheader("💰 Xərclər")
    left, right = st.columns([1, 1])
    totals = pd.DataFrame(
        {
            "kateqoriya": list(COST_CATEGORIES.values()),
            "məbləğ": [float(cost[k]) for k in COST_CATEGORIES],
        }
    )
    left.plotly_chart(
        px.bar(
            totals,
            x="kateqoriya",
            y="məbləğ",
            text="məbləğ",
            labels={"məbləğ": cost["currency"]},
        ),
        use_container_width=True,
    )
    left.caption(
        "Nəqliyyat təxminidir: OSRM əlçatan olmadığı üçün düz xətt məsafəsi götürülüb."
        if cost.get("transport_approximate")
        else "Nəqliyyat: OSRM yol məsafəsi əsasında."
    )
    cost_items = pd.DataFrame(cost["items"])
    if "category" in cost_items:
        cost_items["category"] = cost_items["category"].map(lambda v: COST_CATEGORIES.get(v, v))
    right.dataframe(
        cost_items.drop(columns=["place_id"], errors="ignore").rename(
            columns={"category": "kateqoriya", "description": "izah", "amount": "məbləğ"}
        ),
        hide_index=True,
        use_container_width=True,
    )
    if check:
        m1, m2, m3 = st.columns(3)  # full width: the right column is too narrow for the numbers
        m1.metric("Cəmi", f"{cost['total']} {cost['currency']}")
        m2.metric("Büdcə", f"{data.get('trip', {}).get('budget')} {check['currency']}")
        if check["within_budget"]:
            m3.metric("Qalır", f"{check['remaining']}")
        else:
            m3.metric("Büdcəni aşır", f"{check['excess']}", delta=f"-{check['excess']}")
    if data.get("fix_round"):
        with st.expander(f"Büdcə düzəlişi: {data['fix_round']} raund"):
            st.write("\n".join(f"- {fix_line(line)}" for line in data.get("fix_log", [])) or "—")
    st.info(SAMPLE_NOTE)

# --- change one day ------------------------------------------------------------------------------

if result["status"] != "needs_approval":
    with st.form("change_day"):
        change = st.text_input(
            "Günü dəyiş", placeholder="ikinci günü dəyiş, daha çox qapalı yerlər"
        )
        if st.form_submit_button("Dəyiş") and change.strip():
            run(api.update_day(change.strip(), st.session_state.thread_id, model_key))
