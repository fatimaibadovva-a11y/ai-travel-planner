"""Streamlit demo UI for the AI Travel Planner. It calls only travel_planner.api.

Run: streamlit run app.py
"""

import uuid
from collections.abc import Iterator
from typing import Any

import pandas as pd
import plotly.express as px
import streamlit as st

from travel_planner import api

MODEL_KEYS = ["MODEL_CLAUDE", "MODEL_SECOND", "MODEL_OPEN"]
SAMPLE_NOTE = "Qiymətlər nümunə təxminlərdir (sample data). · Prices are sample estimates."

st.set_page_config(page_title="AI Travel Planner", page_icon="🧳", layout="wide")
st.session_state.setdefault("thread_id", uuid.uuid4().hex)
st.session_state.setdefault("result", None)
st.session_state.setdefault("steps", [])


def run(events: Iterator[dict[str, Any]]) -> None:
    """Show progress while the agent works, then store the result and redraw the page."""
    steps: list[str] = []
    result: dict[str, Any] | None = None
    with st.status("Agent işləyir… · Working…", expanded=True) as status:
        for event in events:
            if event["type"] == "progress":
                tools = f" → {', '.join(event['tools'])}" if event["tools"] else ""
                steps.append(f"{event['node']}{tools}")
                st.write(f"`{steps[-1]}`")
            else:
                result = event["result"]
        status.update(label="Hazırdır · Done", state="complete", expanded=False)
    st.session_state.result = result
    st.session_state.steps = steps
    st.rerun()


# --- sidebar -------------------------------------------------------------------------------------

with st.sidebar:
    st.header("Ayarlar · Settings")
    model_key = st.selectbox("Model", MODEL_KEYS, help="Model names come from .env")
    if st.button("Yeni söhbət · New conversation"):
        st.session_state.thread_id = uuid.uuid4().hex
        st.session_state.result = None
        st.session_state.steps = []
        st.rerun()
    st.caption(f"thread: `{st.session_state.thread_id[:8]}`")

# --- request -------------------------------------------------------------------------------------

st.title("🧳 AI Travel Planner")
st.caption(SAMPLE_NOTE)

with st.form("request", clear_on_submit=False):
    text = st.text_area(
        "Səfər sorğusu · Trip request",
        placeholder="3 günlük Qəbələ səfəri, 2 nəfər, 400 AZN, 10 dekabrdan",
        height=90,
    )
    if st.form_submit_button("Planla · Plan", type="primary") and text.strip():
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
    st.warning(
        f"**{pending.get('day_number')}-ci gün üçün yeni plan · New plan for day "
        f"{pending.get('day_number')}:**\n\n"
        + "\n".join(f"- {line}" for line in pending.get("new_day", []))
    )
    approve_col, reject_col, _ = st.columns([1, 1, 4])
    if approve_col.button("Təsdiq et", type="primary"):
        run(api.approve_update(st.session_state.thread_id, True, model_key))
    if reject_col.button("İmtina"):
        run(api.approve_update(st.session_state.thread_id, False, model_key))

with st.expander("Addımlar · Steps"):
    st.write("\n".join(f"- `{step}`" for step in st.session_state.steps) or "—")

plan = data.get("plan")
if not plan:
    st.stop()

# --- plan: hotel, days, weather ------------------------------------------------------------------

weather = data.get("weather") or {}
weather_by_date = {day["date"]: day for day in weather.get("days", [])}
if plan.get("hotel"):
    hotel = plan["hotel"]
    st.subheader(f"🏨 {hotel['name']}")
    st.caption(f"{hotel['price_range']} / gecə · night")

tabs = st.tabs([f"{d['day_number']}-ci gün · Day {d['day_number']}" for d in plan["days"]])
for tab, day in zip(tabs, plan["days"], strict=True):
    with tab:
        forecast = weather_by_date.get(day["date"])
        if forecast:
            c1, c2, c3 = st.columns(3)
            c1.metric("🌡️ max / min", f"{forecast['temp_max_c']}° / {forecast['temp_min_c']}°")
            c2.metric("🌧️ yağış ehtimalı · rain", f"{forecast['precipitation_probability'] or 0}%")
            c3.metric(
                "Hava · Weather", "⚠️ pis · bad" if forecast["is_bad_weather"] else "✅ yaxşı · ok"
            )
        elif day["date"] in weather.get("out_of_horizon_dates", []):
            st.info(f"{day['date']}: proqnoz hələ yoxdur · no forecast yet (beyond 16 days)")
        st.dataframe(
            pd.DataFrame(day["items"]).rename(
                columns={
                    "time_slot": "vaxt · time",
                    "name": "yer · place",
                    "category": "növ · type",
                    "indoor_outdoor": "qapalı/açıq",
                    "price_range": "qiymət · price",
                }
            ),
            hide_index=True,
            use_container_width=True,
        )
        st.caption(day["date"])
if weather:
    st.caption(
        f"Hava mənbəyi · Weather source: {weather.get('source')} · "
        f"alınıb · fetched {weather.get('fetched_at')}"
    )

# --- cost and budget -----------------------------------------------------------------------------

cost, check = data.get("cost"), data.get("budget_check")
if cost:
    st.subheader("💰 Xərclər · Costs")
    left, right = st.columns([1, 1])
    totals = pd.DataFrame(
        {
            "category": ["accommodation", "meals", "activities", "transport"],
            "amount": [
                float(cost[k]) for k in ("accommodation", "meals", "activities", "transport")
            ],
        }
    )
    left.plotly_chart(
        px.bar(
            totals, x="category", y="amount", text="amount", labels={"amount": cost["currency"]}
        ),
        use_container_width=True,
    )
    left.caption(
        "Nəqliyyat təxminidir (OSRM əlçatan deyildi) · Transport is approximate."
        if cost.get("transport_approximate")
        else "Nəqliyyat: OSRM yol məsafəsi · OSRM road distance."
    )
    right.dataframe(pd.DataFrame(cost["items"]), hide_index=True, use_container_width=True)
    if check:
        m1, m2, m3 = right.columns(3)
        m1.metric("Cəmi · Total", f"{cost['total']} {cost['currency']}")
        m2.metric("Büdcə · Budget", f"{data.get('trip', {}).get('budget')} {check['currency']}")
        if check["within_budget"]:
            m3.metric("Qalır · Left", f"{check['remaining']}")
        else:
            m3.metric("Artıq · Over", f"{check['excess']}", delta=f"-{check['excess']}")
    if data.get("fix_round"):
        with st.expander(f"Büdcə düzəlişi · Budget fixes: {data['fix_round']} raund"):
            st.write("\n".join(f"- {line}" for line in data.get("fix_log", [])) or "—")
    st.info(SAMPLE_NOTE)

# --- change one day ------------------------------------------------------------------------------

if result["status"] != "needs_approval":
    with st.form("change_day"):
        change = st.text_input(
            "Günü dəyiş · Change a day", placeholder="ikinci günü dəyiş, daha çox qapalı yerlər"
        )
        if st.form_submit_button("Dəyiş · Change") and change.strip():
            run(api.update_day(change.strip(), st.session_state.thread_id, model_key))
