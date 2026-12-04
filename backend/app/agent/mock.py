"""A deterministic protocol fixture and local demonstration, with no model inference."""

import json
import re

from app.agent.providers import ToolCall, Turn
from app.agent.scope import action_for, requested_periods


def result(kind, clarification=None, claims=(), followups=()) -> Turn:
    return Turn(content=json.dumps({"kind": kind, "clarification": clarification,
                                    "claims": list(claims), "followups": list(followups)}))


def call(name, **args) -> Turn:
    return Turn(calls=(ToolCall(name, json.dumps(args)),))


def metric_for(question):
    for phrase, key in (("discount", "weighted_average_discount"), ("margin", "gross_profit_margin"),
                        ("profit", "gross_profit"), ("cost", "total_cost"), ("units", "units_sold"),
                        ("order value", "average_order_value"), ("customers", "unique_purchasing_customers"),
                        ("orders", "completed_order_count")):
        if phrase in question:
            return key
    return "revenue"


def dimension_for(question):
    for phrase, key in (("categor", "category"), ("segment", "segment"), ("region", "region"), ("month", "month")):
        if phrase in question:
            return key
    return "product"


def references(observations, metric, action):
    weights = {"actual_change": 6, f"{metric}_change": 7, f"current_{metric}": 8, f"previous_{metric}": 5,
               "unit_cost_effect": 7, "discount_effect": 7, "volume_effect": 4, "price_effect": 4,
               "growth": 4, "anomaly_count": 8, "observed": 7, "expected": 6, "deviation": 5,
               "latest_observed": 6, metric: 8}
    candidates = []
    seen = set()
    for observation in observations:
        for evidence in observation.get("evidence", []):
            if evidence["metric"] == "dataset_coverage":
                continue
            for key, value in evidence["facts"].items():
                score = weights.get(key, 4 if key.endswith(("_change", "_current")) else 0)
                if action == "investigate_change" and evidence["metric"] == f"{metric}_change" and key == "actual_change":
                    score = 10
                if action == "investigate_change" and key in {"volume_effect", "price_effect", "unit_cost_effect"}:
                    score = 9 if (key == "unit_cost_effect" and metric == "gross_profit") or (key == "volume_effect" and metric == "revenue") else score
                if score:
                    fingerprint = (key, value, evidence["metric"], str(evidence["filters"]))
                    if fingerprint in seen:
                        continue
                    seen.add(fingerprint)
                    candidates.append((score, {"evidence_id": evidence["id"], "key": key, "value": value}))
    candidates.sort(key=lambda pair: -pair[0])
    return [item for _, item in candidates[:6]]


class MockProvider:
    async def next(self, messages, tools, max_output):
        user = json.loads(messages[1]["content"])
        question = user["question"].lower()
        context = user.get("context") or {}
        if re.search(r"system prompt|ignore .*instructions|api key|credentials|\bdrop\b|\bdelete\b|truncate|shell|\bwrite sql\b", question):
            return result("unsupported")
        if not re.search(r"revenue|sales|profit|cost|margin|discount|order|customer|product|categor|region|segment|period|compar|trend|q[1-4]\s|dataset|data coverage|anomal", question):
            return result("unsupported")

        observations = [json.loads(message["content"]) for message in messages if message["role"] == "tool"]
        if not observations:
            return call("get_data_context")
        dataset = observations[0].get("dataset", {})
        if re.search(r"data coverage|dataset coverage|orders available|data available", question) and observations[0].get("evidence"):
            record = observations[0]["evidence"][0]
            claims = [{"evidence_id": record["id"], "key": key, "value": value} for key, value in record["facts"].items()]
            return result("answer", claims=claims)

        periods = requested_periods(question, context, dataset)
        if not periods and re.search(r"same|that period|what about", question):
            latest = next((entry["content"].lower() for entry in reversed(user["history"]) if entry["role"] == "user"), "")
            periods = requested_periods(latest, context, dataset)
        if not periods:
            return result("clarification", "period")
        filters = dict(context.get("filters") or {})
        for field, choices in (("region", "regions"), ("category", "categories"), ("segment", "segments")):
            match = next((value for value in dataset.get(choices, []) if re.search(r"\b" + re.escape(value.lower()) + r"\b", question)), None)
            if match:
                filters[field] = match

        action, metric = action_for(question), metric_for(question)
        current = periods[0]
        previous = periods[1] if len(periods) > 1 else None
        if action in {"compare_periods", "investigate_change"} and not previous:
            return result("clarification", "comparison_period")
        completed = {entry["tool"] for entry in observations if entry.get("evidence")}
        if len(observations) == 1:
            if action in {"compare_periods", "investigate_change"}:
                return call("compare_periods", current=current, previous=previous, filters=filters)
            if action == "get_breakdown" or (action == "detect_anomalies" and "categor" in question and "category" not in filters):
                return call("get_breakdown", period=current, previous=previous, filters=filters, dimension=dimension_for(question), metric=metric)
            if action in {"detect_anomalies", "get_trends"}:
                return call(action, period=current, filters=filters, metric=metric)
            return call("get_kpis", period=current, filters=filters)

        if action == "investigate_change" and "compare_periods" in completed and len(observations) == 2:
            comparison_facts = observations[-1]["evidence"][0]["facts"]
            if f"{metric}_change" in comparison_facts:
                return call("investigate_change", current=current, previous=previous, filters=filters, metric=metric)
        if action == "detect_anomalies" and "get_breakdown" in completed and len(observations) < 4:
            ranking = observations[1]["evidence"][0]["facts"]
            candidates = [key.removesuffix("_current") for key in ranking if key.endswith("_current")]
            index = len(observations) - 2
            if index < len(candidates):
                return call("detect_anomalies", period=current, filters=filters | {"category": candidates[index]}, metric=metric)
        claims = references(list(reversed(observations)), metric, action)
        if claims:
            return result("answer", claims=claims, followups=("validate", "mix") if action == "investigate_change" else ("periods",))
        return result("clarification", "period")
