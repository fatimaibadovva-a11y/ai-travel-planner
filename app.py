"""Streamlit demo UI for the AI Travel Planner. It calls only travel_planner.api.

The interface is available in Azerbaijani and English (selector in the sidebar). The agent's answer
always follows the language of the user's request. All UI texts live in ``TEXTS`` below.
Run: streamlit run app.py
"""

import re
import uuid
from collections.abc import Iterator
from pathlib import Path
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
        "welcome": (
            "Salam! Mən səyahət planlayıcısıyam. Hara, neçə günlüyə, neçə nəfərlə və hansı "
            "büdcə ilə getmək istədiyinizi yazın, sizə gün-gün plan hazırlayım. "
            "Hava proqnozunu və xərcləri nəzərə alıram."
        ),
        "examples_title": "Nümunə sorğular:",
        "examples": [
            "3 günlük Qəbələ səfəri, 2 nəfər, 900 AZN, 10 dekabrdan",
            "2 günlük Bakı səfəri, 12 dekabrdan, 2 nəfər, 800 AZN. Lüks otel və yaxşı "
            "restoranlar istəyirəm.",
            "Şəkiyə 2 günlük səfər, sabahdan, 1 nəfər, 600 AZN",
        ],
        "chat_placeholder": "Səfər sorğunuzu yazın…",
        "chat_placeholder_plan": (
            "Sual verin və ya dəyişiklik istəyin: “ikinci günü dəyiş, daha çox qapalı yerlər”"
        ),
        "request_limit": (
            "Bu demo sessiyasında {n} sorğu limitinə çatdınız. Maraq göstərdiyiniz üçün "
            "təşəkkürlər! Hazır planınız ekranda qalır."
        ),
        "approval_ready": "Yeni gün hazırdır, təsdiqinizi gözləyirəm.",
        "approval_ready_hotel": "Yeni otel təklifi hazırdır, təsdiqinizi gözləyirəm.",
        "you_approved": "✅ Təsdiq etdim",
        "you_rejected": "❌ İmtina etdim",
        "working": "Agent işləyir…",
        "done": "Hazırdır",
        "new_day_plan": "**{day} üçün yeni plan:**",
        "impact_total": "Təsdiq etsəniz, səfərin yeni cəmi: {total} {currency}.",
        "impact_difference": "Fərq: {value} {currency}.",
        "impact_over": "⚠️ Bu dəyişiklik büdcəni aşır.",
        "impact_within": "Büdcəyə sığır.",
        "impact_unknown": "Yeni xərc hesablana bilmədi.",
        "approve": "Təsdiq et",
        "reject": "İmtina",
        "steps": "Agentin addımları",
        "day_total": "Günün cəmi",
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
        "over_option": "Büdcəni aşan ən ucuz variant",
        "within_budget": "Plan büdcəyə sığır. Qalır: {amount}.",
        "excess_row": "Büdcə / Artıq xərc",
        "approximate": "təxmini",
        "weather_swaps": "Pis hava üçün dəyişdirilən yerlər: {n}",
        "fixes": "Büdcə düzəlişi: {n} raund",
        "no_fix": (
            "Daha ucuz alternativ tapılmadı: seçilmiş yerlər artıq ən ucuz variantlardır. "
            "Plan büdcəni aşır."
        ),
        "columns": {
            "time": "vaxt",
            "name": "yer",
            "category": "növ",
            "indoor_outdoor": "qapalı/açıq",
            "price": "qiymət",
            "description": "izah",
            "amount": "məbləğ",
            "cost_category": "kateqoriya",
        },
        "slots": {
            "breakfast": "səhər yeməyi",
            "hotel": "otel",
            "morning": "səhər",
            "lunch": "nahar",
            "afternoon": "günorta",
            "dinner": "şam yeməyi",
            "evening": "axşam",
        },
        "old_day_plan": "**{day} indi belədir:**",
        "old_hotel": "**İndiki otel:**",
        "new_hotel": "**Yeni otel:**",
        "full_plan": "Bütün plan",
        "categories": {
            "hotel": "otel",
            "restaurant": "restoran",
            "attraction": "görməli yer",
            "leg": "yol",
            "free_time": "sərbəst vaxt",
            "other_meals": "yemək",
        },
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
            "improve_plan": "🧭 Plan havaya uyğunlaşdırılır",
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
            "list_cities": "🏙️ Şəhərlərin siyahısı alınır (verilənlər bazası)",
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
        "welcome": (
            "Hi! I am a travel planner. Tell me where you want to go, for how many days, how many "
            "people and your budget, and I will make a day-by-day plan. "
            "I take the weather forecast and the costs into account."
        ),
        "examples_title": "Example requests:",
        "examples": [
            "3-day trip to Gabala, 2 people, 900 AZN, from December 10",
            "2 days in Baku from December 12 for 2 people, budget 800 AZN. I want a luxury "
            "hotel and fine dining.",
            "2-day trip to Sheki from tomorrow for 1 person, 600 AZN",
        ],
        "chat_placeholder": "Write your trip request…",
        "chat_placeholder_plan": "Ask a question or request a change: “change day two, more "
        "indoor places”",
        "request_limit": (
            "You have reached the limit of {n} requests for this demo session. Thank you for "
            "trying it! Your plan stays on the screen."
        ),
        "approval_ready": "The new day is ready and waiting for your approval.",
        "approval_ready_hotel": "The new hotel is ready and waiting for your approval.",
        "you_approved": "✅ I approve",
        "you_rejected": "❌ I reject",
        "working": "The agent is working…",
        "done": "Done",
        "new_day_plan": "**New plan for {day}:**",
        "impact_total": "New trip total if you approve: {total} {currency}.",
        "impact_difference": "Difference: {value} {currency}.",
        "impact_over": "⚠️ This change is over the budget.",
        "impact_within": "It fits the budget.",
        "impact_unknown": "The new cost could not be calculated.",
        "approve": "Approve",
        "reject": "Reject",
        "steps": "Agent steps",
        "day_total": "Day total",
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
        "left": "Remaining",
        "over": "Over budget",
        "over_option": "Cheapest option found (over budget)",
        "within_budget": "The plan fits the budget. Remaining: {amount}.",
        "excess_row": "Budget / Excess",
        "approximate": "approximate",
        "weather_swaps": "Places swapped because of bad weather: {n}",
        "fixes": "Budget fixes: {n} round(s)",
        "no_fix": (
            "No cheaper alternative found: the chosen places are already the cheapest options. "
            "The plan is over budget."
        ),
        "columns": {
            "time": "time",
            "name": "place",
            "category": "type",
            "indoor_outdoor": "indoor/outdoor",
            "price": "price",
            "description": "details",
            "amount": "amount",
            "cost_category": "category",
        },
        "slots": {
            "breakfast": "breakfast",
            "hotel": "hotel",
            "morning": "morning",
            "lunch": "lunch",
            "afternoon": "afternoon",
            "dinner": "dinner",
            "evening": "evening",
        },
        "old_day_plan": "**{day} now:**",
        "old_hotel": "**Current hotel:**",
        "new_hotel": "**New hotel:**",
        "full_plan": "Full plan",
        "categories": {
            "hotel": "hotel",
            "restaurant": "restaurant",
            "attraction": "attraction",
            "leg": "travel",
            "free_time": "free time",
            "other_meals": "meals",
        },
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
            "improve_plan": "🧭 Fitting the plan to the weather",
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
            "list_cities": "🏙️ Listing the cities (database)",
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
    if node in ("tools", "question_tools"):
        return [f"tool:{t}" for t in tools if t in TEXTS["en"]["tools"]]
    if node == "answer_question" and not tools:  # no more tools requested: the answer is ready
        return ["node:final"]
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
st.session_state.setdefault("messages", [])  # {"role", "content", "steps"?, "status"?}
st.session_state.setdefault("result", None)  # the latest agent result (plan, cost, weather …)
st.session_state.setdefault("ui_lang", "az")

st.session_state.setdefault("requests_used", 0)  # kept when a new chat is started
st.session_state.setdefault("unlocked", False)

# Streamlit Cloud: top-level secrets become environment variables, which config.py reads.
st.secrets.load_if_toml_exists()

if api.password_required() and not st.session_state.unlocked:
    st.title("🧳 AI Travel Planner")
    typed_password = st.text_input("Demo parolu · Demo password", type="password")
    if typed_password and api.password_ok(typed_password):
        st.session_state.unlocked = True
        st.rerun()
    if typed_password:
        st.error("Parol yanlışdır. · Wrong password.")
    st.stop()


@st.cache_resource(show_spinner="Verilənlər bazası hazırlanır… · Preparing the database…")
def prepare_database() -> bool:
    """Once per container: create and seed the database if it is missing."""
    return api.prepare_database(Path(__file__).parent / "data" / "seed")


prepare_database()

AVATARS = {"user": "✈️", "assistant": "🧳"}


def send(events: Iterator[dict[str, Any]], user_text: str, lang: str) -> None:
    """Show the user's message, stream the agent's steps, then store the answer and redraw."""
    st.session_state.messages.append({"role": "user", "content": user_text})
    with st.chat_message("user", avatar=AVATARS["user"]):
        st.markdown(user_text)
    steps: list[str] = []
    result: dict[str, Any] | None = None
    with (
        st.chat_message("assistant", avatar=AVATARS["assistant"]),
        st.status(TEXTS[lang]["working"], expanded=True) as status,
    ):
        for event in events:
            if event["type"] == "progress":
                for key in step_keys(event):
                    if not steps or steps[-1] != key:  # no repeated lines in a row
                        steps.append(key)
                        st.write(step_text(key, lang))
            else:
                result = event["result"]
        status.update(label=TEXTS[lang]["done"], state="complete", expanded=False)
    result = result or {"status": "error", "answer": "", "data": {}}
    st.session_state.messages.append(
        {
            "role": "assistant",
            "content": result.get("answer") or "",
            "steps": steps,
            "status": result["status"],
            "lang": result.get("language") or lang,
            # What waits for approval: the intro line of this message must not change later.
            "action": (result.get("pending_approval") or {}).get("action"),
        }
    )
    st.session_state.result = result
    st.rerun()


def show_steps(steps: list[str], lang: str) -> None:
    if steps:
        with st.expander(TEXTS[lang]["steps"]):
            st.markdown("\n".join(f"{i}. {step_text(k, lang)}" for i, k in enumerate(steps, 1)))


def show_cost_impact(pending: dict[str, Any], lang: str) -> None:
    """New total, difference and budget result of a proposed day, before the user decides."""
    t = TEXTS[lang]
    if pending.get("new_total") is None:
        st.caption(t["impact_unknown"])
        return
    currency = pending.get("currency") or ""
    difference = pending.get("difference")
    text = t["impact_total"].format(total=pending["new_total"], currency=currency)
    if difference is not None:
        sign = "" if difference.startswith("-") else "+"
        text += " " + t["impact_difference"].format(value=f"{sign}{difference}", currency=currency)
    within = pending.get("within_budget")
    if within is False:
        st.error(f"{text} {t['impact_over']}")
    else:
        st.info(f"{text} {t['impact_within']}" if within else text)


def result_kind(result: dict[str, Any]) -> str:
    """plan / approval / day_updated / day_rejected / text (set by the API)."""
    if kind := result.get("result_kind"):
        return str(kind)
    plan_status = result.get("status") in ("done", "over_budget", "budget_unchecked")
    return "plan" if result.get("intent") == "plan" and plan_status else "text"


def should_show_plan(result: dict[str, Any]) -> bool:
    """Only a new plan shows the full plan; questions, clarifying questions, "other" and day
    changes show only what is relevant to them."""
    return result_kind(result) == "plan"


def day_change_lines(title: str, lines: list[str], lang: str) -> str:
    rows = "\n".join(f"- {translate_prefix(line, TEXTS[lang]['slots'])}" for line in lines)
    return f"{title}\n\n{rows or '-'}"


def show_verdict(verdict: dict[str, Any] | None, lang: str) -> None:
    """The budget verdict of the code, above the plan."""
    if not verdict:
        return
    t = TEXTS[lang]
    if verdict["status"] == "over":
        amount = f"{verdict['excess']} {verdict['currency']}"
        st.error(verdict["message"].replace(amount, f"**{amount}**"))
        st.subheader(t["over_option"])
    elif verdict["status"] == "unchecked":
        st.warning(verdict["message"])
    else:
        amount = f"{verdict['remaining']} {verdict['currency']}"
        st.success(t["within_budget"].format(amount=amount))


def show_service_notes(notes: list[dict[str, Any]], lang: str) -> None:
    """Banners about services that failed: weather as a warning, routing as information."""
    for note in notes:
        box = st.warning if note["service"] == "weather" else st.info
        box(note[f"message_{lang}"])


def show_plan(
    data: dict[str, Any], lang: str, request_lang: str, verdict: dict[str, Any] | None = None
) -> None:
    """Hotel, one tab per day with the weather, then costs and the budget check.

    ``lang`` is the interface language, ``request_lang`` the language of the user's request.
    """
    t = TEXTS[lang]
    columns = t["columns"]
    plan = data.get("plan")
    if not plan:
        return
    show_verdict(verdict, lang)
    weather = data.get("weather") or {}
    weather_by_date = {day["date"]: day for day in weather.get("days", [])}
    if plan.get("hotel"):
        hotel = plan["hotel"]
        st.markdown(f"**🏨 {hotel['name']}** · {hotel['price']}")

    tabs = st.tabs([day_label(d["day_number"], lang) for d in plan["days"]])
    for tab, day in zip(tabs, plan["days"], strict=True):
        with tab:
            st.markdown(f"**{day.get('header', day['date'])}**")
            forecast = weather_by_date.get(day["date"])
            if forecast:
                weather_text = t["weather_bad"] if forecast["is_bad_weather"] else t["weather_ok"]
                st.caption(
                    f"{t['rain']}: {forecast['precipitation_probability'] or 0}% · "
                    f"{t['weather']}: {weather_text}"
                )
            elif day["date"] in weather.get("out_of_horizon_dates", []):
                st.info(t["no_forecast"].format(date=day["date"]))
            items = pd.DataFrame(day["items"]).drop(columns=["mode"], errors="ignore")
            for column, labels in (
                ("category", t["categories"]),
                ("indoor_outdoor", t["indoor"]),
            ):
                if column in items:
                    items[column] = items[column].map(lambda v, m=labels: m.get(v, v))
            st.dataframe(
                items.rename(columns=columns), hide_index=True, width="stretch", height="content"
            )
            if day.get("day_total"):
                st.markdown(f"**{t['day_total']}: {day['day_total']}**")
    for warning in data.get("schedule_warnings", []):
        st.warning(warning)
    if swaps := data.get("weather_log"):
        with st.expander(t["weather_swaps"].format(n=len(swaps))):
            st.write("\n".join(f"- {translate_prefix(line, t['categories'])}" for line in swaps))
    if weather.get("days"):
        st.caption(
            t["weather_source"].format(
                source=weather.get("source"), fetched=weather.get("fetched_at")
            )
        )

    cost, check = data.get("cost"), data.get("budget_check")
    if not cost:
        return
    st.markdown(f"**{t['costs']}**")
    if check:
        m1, m2, m3 = st.columns(3)
        m1.metric(t["total"], f"{cost['total']} {cost['currency']}")
        m2.metric(t["budget"], f"{data.get('trip', {}).get('budget')} {check['currency']}")
        if check["within_budget"]:
            m3.metric(t["left"], f"{check['remaining']} {check['currency']}")
        else:
            m3.metric(
                t["over"], f"{check['excess']} {check['currency']}", delta=f"-{check['excess']}"
            )
    left, right = st.columns([1, 1])
    category_col, amount_col = columns["cost_category"], columns["amount"]
    totals = pd.DataFrame(
        {
            category_col: list(t["cost_categories"].values()),
            amount_col: [float(cost[k]) for k in t["cost_categories"]],
        }
    )
    chart = px.bar(
        totals, x=category_col, y=amount_col, text=amount_col, labels={amount_col: cost["currency"]}
    )
    left.plotly_chart(chart, width="stretch")
    approximate = cost.get("transport_approximate")
    left.caption(t["transport_approx"] if approximate else t["transport_osrm"])
    if data.get("budget_note"):
        st.info(data["budget_note"])
    cost_items = pd.DataFrame(cost["items"])
    if cost.get("transport_approximate"):
        rides = cost_items["category"] == "transport"
        cost_items.loc[rides, "description"] += f" (≈ {t['approximate']})"
    if "category" in cost_items:
        cost_items["category"] = cost_items["category"].map(
            lambda v: t["cost_categories"].get(v, v)
        )
    if verdict and verdict["status"] == "over":
        excess_row = {
            "category": t["excess_row"],
            "description": f"{verdict['budget']} {verdict['currency']}",
            "amount": f"+{verdict['excess']}",
        }
        cost_items = pd.concat([cost_items, pd.DataFrame([excess_row])], ignore_index=True)
    right.dataframe(
        cost_items.drop(columns=["place_id"], errors="ignore").rename(
            columns={
                "category": category_col,
                "description": columns["description"],
                "amount": amount_col,
            }
        ),
        hide_index=True,
        width="stretch",
    )
    if data.get("fix_round"):
        with st.expander(t["fixes"].format(n=data["fix_round"])):
            st.write(
                "\n".join(
                    f"- {translate_prefix(line, t['categories'])}"
                    for line in data.get("fix_log", [])
                )
                or TEXTS[request_lang]["no_fix"]  # the fixer found nothing cheaper
            )
    st.caption(t["sample_note"])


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
    options = api.demo_models()
    model_key = st.selectbox(
        T["model"],
        list(options),
        format_func=lambda key: model_label(key, options[key], lang),
        help=T["model_help"],
    )
    if st.button(T["new_chat"]):
        st.session_state.thread_id = uuid.uuid4().hex
        st.session_state.messages = []
        st.session_state.result = None
        st.rerun()
    st.caption(f"{T['chat_id']}: `{st.session_state.thread_id[:8]}`")
    st.caption(T["sample_note"])

# --- conversation --------------------------------------------------------------------------------

st.title("🧳 AI Travel Planner")
thread = st.session_state.thread_id
messages: list[dict[str, Any]] = st.session_state.messages
result: dict[str, Any] | None = st.session_state.result
pending_input: str | None = None

with st.chat_message("assistant", avatar=AVATARS["assistant"]):
    st.markdown(T["welcome"])
    if not messages:
        st.markdown(T["examples_title"])
        for i, example in enumerate(T["examples"]):
            if st.button(example, key=f"example_{i}"):
                pending_input = example

for index, message in enumerate(messages):
    is_last = index == len(messages) - 1
    with st.chat_message(message["role"], avatar=AVATARS[message["role"]]):
        if message["role"] == "user":
            st.markdown(message["content"])
            continue
        # Every part of an answer uses the language of that answer (its request), not the UI's.
        last_lang = (result or {}).get("language") if is_last else None
        m_lang = message.get("lang") or last_lang or lang
        TM = TEXTS[m_lang]
        status = message.get("status")
        day_error = (result or {}).get("day_change_error") if is_last else None
        if status in ("limit", "error"):
            st.error(message["content"])
        elif day_error:
            st.warning(day_error[m_lang])  # instead of the text: the reason
        elif message["content"]:
            st.markdown(message["content"])
        elif status == "needs_approval":
            hotel = message.get("action") == "change_hotel"
            st.markdown(TM["approval_ready_hotel" if hotel else "approval_ready"])
        show_steps(message.get("steps", []), m_lang)
        if not (is_last and result):
            continue
        data: dict[str, Any] = result.get("data") or {}
        kind = result_kind(result)
        if result["status"] == "needs_approval":
            pending = result.get("pending_approval") or {}
            day = day_label(pending.get("day_number") or 0, m_lang)
            old_title = TM["old_day_plan"].format(day=day)
            new_title = TM["new_day_plan"].format(day=day)
            if pending.get("action") == "change_hotel":
                old_title, new_title = TM["old_hotel"], TM["new_hotel"]
            if pending.get("old_day"):
                st.info(day_change_lines(old_title, pending["old_day"], m_lang))
            st.warning(day_change_lines(new_title, pending.get("new_day", []), m_lang))
            show_cost_impact(pending, m_lang)
            approve_col, reject_col, _ = st.columns([1, 1, 4])
            if approve_col.button(TM["approve"], type="primary"):
                send(api.approve_update(thread, True, model_key), TM["you_approved"], m_lang)
            if reject_col.button(TM["reject"]):
                send(api.approve_update(thread, False, model_key), TM["you_rejected"], m_lang)
        if kind == "plan":
            show_service_notes(result.get("service_notes", []), m_lang)
            show_plan(data, m_lang, m_lang, result.get("budget_verdict"))
        elif kind == "day_updated":  # the answer shows the changed day; the rest on request
            with st.expander(TM["full_plan"]):
                show_plan(data, m_lang, m_lang, result.get("budget_verdict"))

has_plan = bool(result and (result.get("data") or {}).get("plan"))
# Before the first answer the sidebar language is used; after it, the conversation's language.
answered = [m.get("lang") for m in messages if m["role"] == "assistant" and m.get("lang")]
conversation_lang = answered[-1] if answered else lang
TC = TEXTS[conversation_lang]
typed = st.chat_input(TC["chat_placeholder_plan"] if has_plan else TC["chat_placeholder"])
user_text = (typed or pending_input or "").strip()
if user_text and st.session_state.requests_used >= api.max_requests_per_session():
    st.warning(TC["request_limit"].format(n=api.max_requests_per_session()))
elif user_text:
    st.session_state.requests_used += 1
    send(api.plan_trip(user_text, thread, model_key), user_text, conversation_lang)
