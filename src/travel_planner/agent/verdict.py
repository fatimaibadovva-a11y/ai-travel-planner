"""The budget verdict and its messages. Both come from code; the LLM never decides them."""

import re
from decimal import Decimal
from typing import Any

from travel_planner.agent.state import AgentState, TripInfo

BUDGET_TEXT = {
    "az": {
        "over": "Büdcəyə uyğun plan tapılmadı. Tapılan ən ucuz variant {total} {currency} edir, "
        "büdcəniz {budget} {currency}-dir: {excess} {currency} artıq.",
        "unchecked": "Büdcə yoxlanıla bilmədi: {reason}.",
        "rounds": "Büdcə düzəlişi: {n} raund. Dəyişdirilənlər: {changes}.",
        "no_alternative": "Büdcə düzəlişi: {n} raund. Daha ucuz alternativ tapılmadı.",
        "day_change": "Gün dəyişikliyindən sonra digər günlər avtomatik ucuzlaşdırılmır.",
        "suggestions": "Təkliflər:",
        "more_budget": "bu plan üçün büdcəni {total} {currency}-ə qaldırın",
        "fewer_days": "səfəri 1 gün qısaldın: təxminən {total} {currency}",
        "cheaper_hotel": "daha ucuz otel seçin ({name}): təxminən {total} {currency}",
        "fewer_travelers": "səyahətçi sayını azaldın: yemək, bilet və otaq xərci azalır",
        "estimates": "Bütün qiymətlər nümunəvi təxminlərdir.",
        "reason_cost": "xərc hesablana bilmədi",
        "reason_currency": "qiymətlər {cost_currency} ilə, büdcə {budget_currency} ilədir",
        "reason_inconsistent": "büdcə yoxlamasının nəticəsi cəmlə uyğun gəlmir",
        "reason_budget": "büdcə məlum deyil",
    },
    "en": {
        "over": "No plan fits your budget. The cheapest option found costs {total} {currency}; "
        "your budget is {budget} {currency}: {excess} {currency} over.",
        "unchecked": "The budget could not be checked: {reason}.",
        "rounds": "Budget fixes: {n} round(s). Changed: {changes}.",
        "no_alternative": "Budget fixes: {n} round(s). No cheaper alternatives were found.",
        "day_change": "After a day change the other days are not made cheaper automatically.",
        "suggestions": "Suggestions:",
        "more_budget": "raise the budget to {total} {currency} for this plan",
        "fewer_days": "make the trip 1 day shorter: about {total} {currency}",
        "cheaper_hotel": "choose a cheaper hotel ({name}): about {total} {currency}",
        "fewer_travelers": "travel with fewer people: meals, tickets and rooms cost less",
        "estimates": "All prices are sample estimates.",
        "reason_cost": "the cost could not be calculated",
        "reason_currency": "prices are in {cost_currency}, the budget is in {budget_currency}",
        "reason_inconsistent": "the budget check does not match the total",
        "reason_budget": "the budget is not known",
    },
}
FIX_LABELS = {"hotel": "otel", "restaurant": "restoran", "attraction": "görməli yer"}

_WITHIN = re.compile(
    r"\b(?:within|under|inside|fits?|fitting)\s+(?:(?:within|in|into|your|the|this|a)\s+)*"
    r"(?:[\d.,]+\s*\w{3}\s+)?budget"
    r"|\bbudget is (?:enough|sufficient|not exceeded|ok)\b"
    r"|büdcə\w*\s+(?:tam\s+)?(?:uyğundur|uyğun gəlir|sığır|daxilində\w*|çatır|kifayət edir)"
    r"|büdcə\w*\s+(?:aşmır|aşılmayıb|aşılmır)",
    re.IGNORECASE,
)
_NEGATED = re.compile(
    r"\b(?:no|not|cannot|never)\b|n't\b|\bdeyil\b|\btapılmadı\b|\bmümkün olmadı\b", re.IGNORECASE
)
_SELF_NEGATED = re.compile(r"not exceeded|aşmır|aşılmayıb|aşılmır", re.IGNORECASE)


def budget_verdict(state: AgentState) -> dict[str, Any]:
    """``within`` only if the check says so AND total <= budget; ``over``; or ``unchecked``."""
    trip = TripInfo.model_validate(state.get("trip") or {})
    cost, check = state.get("cost"), state.get("budget_check")
    verdict: dict[str, Any] = {
        "status": "unchecked",
        "total": None,
        "budget": None if trip.budget is None else f"{trip.budget:.2f}",
        "excess": None,
        "remaining": None,
        "currency": trip.currency,
        "rounds": state.get("fix_round", 0),
        "fix_exhausted": bool(state.get("fix_exhausted")),
        "reason": None,
    }
    if not cost:
        return verdict | {"reason": "cost"}
    total = Decimal(cost["total"])
    verdict |= {"total": f"{total:.2f}", "cost_currency": cost["currency"]}
    if trip.budget is None:
        return verdict | {"reason": "budget"}
    if cost["currency"] != trip.currency or check is None:
        return verdict | {"reason": "currency" if cost["currency"] != trip.currency else "cost"}
    difference = total - trip.budget
    if difference > 0:
        return verdict | {"status": "over", "excess": f"{difference:.2f}"}
    if not check["within_budget"]:
        return verdict | {"reason": "inconsistent"}
    return verdict | {"status": "within", "remaining": f"{-difference:.2f}"}


def budget_sentence(verdict: dict[str, Any], language: str) -> str:
    """The fixed first sentence for ``over`` and ``unchecked``; empty for ``within``."""
    text = BUDGET_TEXT[language]
    if verdict["status"] == "over":
        return text["over"].format(**verdict)
    if verdict["status"] == "unchecked":
        reason = text[f"reason_{verdict['reason']}"].format(
            cost_currency=verdict.get("cost_currency"), budget_currency=verdict["currency"]
        )
        return text["unchecked"].format(reason=reason)
    return ""


def suggestions(
    state: AgentState, verdict: dict[str, Any], language: str, hotel: tuple[str, Decimal] | None
) -> list[str]:
    """2-3 suggestions with numbers from the cost estimate. ``hotel`` = (cheaper hotel, its price
    for the whole stay)."""
    text, currency = BUDGET_TEXT[language], verdict["currency"]
    cost = state["cost"] or {}
    total, stay = Decimal(cost["total"]), Decimal(cost["accommodation"])
    days = cost.get("days", [])
    result = [text["more_budget"].format(total=verdict["total"], currency=currency)]
    if len(days) > 1:
        nights = len(days) - 1
        shorter = total - Decimal(days[-1]["total"]) - stay / nights
        if nights == 1:  # a day trip needs no hotel, so no hotel rides either
            rides = (days[0].get("from_hotel"), days[0].get("to_hotel"))
            shorter -= sum((Decimal(r["amount"]) for r in rides if r), Decimal(0))
        result.append(text["fewer_days"].format(total=f"{shorter:.2f}", currency=currency))
    if hotel:
        cheaper = total - stay + hotel[1]
        result.append(
            text["cheaper_hotel"].format(name=hotel[0], total=f"{cheaper:.2f}", currency=currency)
        )
    if len(result) < 3 and (state.get("trip") or {}).get("travelers", 1) > 1:
        result.append(text["fewer_travelers"])
    return result


def budget_message(
    state: AgentState, verdict: dict[str, Any], language: str, hotel: tuple[str, Decimal] | None
) -> str:
    """Everything the user must know about a plan that is not within budget. Empty for within."""
    sentence, text = budget_sentence(verdict, language), BUDGET_TEXT[language]
    if verdict["status"] != "over":
        return sentence
    log = state.get("fix_log") or []
    if state.get("intent") == "update_day":
        history = text["day_change"]
    elif log:
        changes = "; ".join(_translated(line, language) for line in log)
        history = text["rounds"].format(n=verdict["rounds"], changes=changes)
    else:
        history = text["no_alternative"].format(n=verdict["rounds"])
    tips = "\n".join(f"- {tip}" for tip in suggestions(state, verdict, language, hotel))
    return f"{sentence}\n\n{history}\n\n{text['suggestions']}\n{tips}\n\n{text['estimates']}"


def _translated(line: str, language: str) -> str:
    head, sep, rest = line.partition(": ")
    return f"{FIX_LABELS.get(head, head)}{sep}{rest}" if language == "az" else line


def claims_within_budget(text: str) -> bool:
    """Does any sentence say that the plan fits the budget (and does not negate it)?"""
    for sentence in re.split(r"(?<=[.!?])\s+|\n", text):
        match = _WITHIN.search(sentence)
        if match and (_SELF_NEGATED.search(match[0]) or not _NEGATED.search(sentence)):
            return True
    return False
