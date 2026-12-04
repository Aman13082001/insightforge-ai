import re
from calendar import monthrange
from datetime import date

from pydantic import ValidationError

from app.agent.schemas import ChatRequest
from app.analytics.schemas import DateRange


def range_for(year, start_month=1, end_month=12) -> dict:
    return {"start_date": date(year, start_month, 1).isoformat(),
            "end_date": date(year, end_month, monthrange(year, end_month)[1]).isoformat()}


def requested_periods(question, context, dataset):
    dates = re.findall(r"\b\d{4}-\d{2}-\d{2}\b", question)
    if len(dates) >= 2:
        return [{"start_date": start, "end_date": stop} for start, stop in zip(dates[::2], dates[1::2])][:2]
    quarters = re.findall(r"\bq([1-4])\s*(\d{4})\b", question)
    if quarters:
        return [range_for(int(year), int(q) * 3 - 2, int(q) * 3) for q, year in quarters[:2]]
    years = re.findall(r"\b(?:19|20)\d{2}\b", question)
    if years:
        return [range_for(int(year)) for year in years[:2]]
    if dataset.get("last_order_date") and re.search(r"latest (available|dataset) (year|month|quarter)", question):
        last = date.fromisoformat(dataset["last_order_date"])
        first_month = last.month if "month" in question else ((last.month - 1) // 3) * 3 + 1 if "quarter" in question else 1
        first = max(date(last.year, first_month, 1).isoformat(), dataset["first_order_date"])
        return [{"start_date": first, "end_date": last.isoformat()}]
    return [context[key] for key in ("current", "previous") if context.get(key)]


def calendar_context(request: ChatRequest) -> dict:
    context = request.context.model_dump(mode="json", exclude_none=True)
    question = request.question.lower()
    try:
        dates = requested_periods(question, context, {})
        if not dates and re.search(r"same|that period|what about", question):
            historic = next((item.content.lower() for item in reversed(request.history) if item.role == "user"), "")
            dates = requested_periods(historic, {}, {})
        for name, period in zip(("current", "previous"), dates):
            context[name] = DateRange.model_validate(period).model_dump(mode="json")
    except (ValidationError, ValueError):
        pass
    return context


def action_for(question):
    if re.search(r"anomal|unusual|outlier|spike|fluctuat", question):
        return "detect_anomalies"
    if re.search(r"why|investigat|despite|driv|explain|impact", question):
        return "investigate_change"
    if re.search(r"top |which |rank|breakdown|contribut| by ", question):
        return "get_breakdown"
    if re.search(r"compar|versus|\bvs\b|against", question):
        return "compare_periods"
    if re.search(r"trend|over time|monthly", question):
        return "get_trends"
    return "get_kpis"
