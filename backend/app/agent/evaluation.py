"""Score the public evaluation questions against the deterministic analytics service."""

import asyncio
import json
from collections import deque
from time import monotonic

from sqlalchemy import text

from app.agent.evidence import exact
from app.agent.providers import ProviderError
from app.analytics.schemas import ComparisonPeriods, DateRange, Filters, InvestigateRequest, Periods, TrendOptions
from app.analytics.service import Analytics


def interval(start, end):
    return DateRange(start_date=start, end_date=end)


Q4 = ComparisonPeriods(current=interval("2025-10-01", "2025-12-31"), previous=interval("2024-10-01", "2024-12-31"))
YEAR = ComparisonPeriods(current=interval("2025-01-01", "2025-12-31"), previous=interval("2024-01-01", "2024-12-31"))
Q2 = interval("2025-04-01", "2025-06-30")
TOOLS = ("get_kpis", "compare_periods", "investigate_change", "investigate_change", "get_breakdown",
         "detect_anomalies", "get_breakdown", "get_trends", "get_kpis", None)


def references(engine):
    with engine.begin() as connection:
        connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
        analytics = Analytics(connection)
        unfiltered = Filters()
        end_year = analytics.compare(Q4, unfiltered)
        west = analytics.investigate(InvestigateRequest(**Q4.model_dump(), filters=Filters(region="West")))
        profit = analytics.investigate(InvestigateRequest(**Q4.model_dump(), metric="gross_profit"))
        products = analytics.breakdown(YEAR, unfiltered, "product", "revenue", 8)
        segments = analytics.breakdown(YEAR, unfiltered, "segment", "gross_profit", 8)
        categories = analytics.breakdown(Periods(current=YEAR.current), unfiltered, "category", "revenue", 15)
        names = [item.current_label for item in categories.positive_contributors]
        counts = {name: len(analytics.trends(YEAR.current, Filters(category=name),
                                           TrendOptions(metric="weighted_average_discount")).anomalies) for name in names}
        trends = analytics.trends(YEAR.current, unfiltered, TrendOptions())
        customers = analytics.kpis(Q2, unfiltered).metrics.unique_purchasing_customers
    return end_year, west, profit, products, counts, segments, trends, customers


def assess(index, answer, truth, completed):
    end_year, west, profit, products, counts, segments, trends, customers = truth
    records = {row["id"]: row for row in answer.get("evidence", [])}
    metrics = answer.get("metrics", [])
    primary = TOOLS[index - 1]

    def exact_match(row):
        evidence = records.get(row["evidence_id"], {})
        value = evidence.get("numerical_evidence", {}).get(row["key"])
        return value is not None and exact(value) == exact(row["value"]) and bool(evidence.get("query_provenance"))

    grounded_count = sum(map(exact_match, metrics))

    def claim(key, value, *, period=None, metric=None, filters=None):
        for row in metrics:
            evidence = records.get(row["evidence_id"], {})
            scope = evidence.get("periods") or {}
            if (row["key"] == key and exact(row["value"]) == exact(value)
                    and (period is None or scope.get("current") == period.model_dump(mode="json"))
                    and (metric is None or evidence.get("metric_name") == metric)
                    and (filters is None or all(evidence.get("applied_filters", {}).get(name) == val for name, val in filters.items()))):
                return True
        return False

    def ranking(expected, dimension):
        baseline = [*expected.positive_contributors, *expected.negative_contributors]
        actual = {row["label"]: exact(row["value"]) for row in answer.get("ranked_contributions", []) if row["dimension"] == dimension}
        relevant = baseline[:1] if dimension == "product" else baseline
        return bool(relevant) and all(actual.get(item.current_label or item.previous_label) == item.change.absolute_change
                                      for item in relevant)

    def driver(result, metric, filters):
        decomposition = result.decomposition
        evidence = decomposition.revenue_evidence if metric == "revenue_change" else decomposition.profit_evidence
        values = evidence.numerical_evidence
        keys = ("volume_effect", "price_effect", "selling_price_effect", "unit_cost_effect", "discount_effect")
        return (claim("actual_change", values["actual_change"], period=Q4.current, metric=metric, filters=filters)
                and any(key in values and claim(key, values[key], metric=metric, filters=filters) for key in keys)
                and any(record["metric_name"] == metric and (record["periods"] or {}).get("previous") == Q4.previous.model_dump(mode="json")
                        for record in records.values()))

    matches = False
    if answer.get("kind") == ("clarification" if index == 10 else "answer"):
        match index:
            case 1:
                matches = claim("revenue", end_year.current.metrics.revenue, period=Q4.current)
            case 2:
                matches = all(claim(key, value, period=Q4.current) for key, value in {
                    "current_revenue": end_year.current.metrics.revenue,
                    "previous_revenue": end_year.previous.metrics.revenue,
                    "revenue_change": end_year.changes["revenue"].absolute_change,
                }.items())
            case 3:
                matches = driver(west, "revenue_change", {"region": "West"})
            case 4:
                matches = driver(profit, "gross_profit_change", {})
                matches &= claim("revenue_change", end_year.changes["revenue"].absolute_change, period=Q4.current) or any(
                    record["numerical_evidence"].get("revenue_change") is not None
                    and exact(record["numerical_evidence"]["revenue_change"]) == end_year.changes["revenue"].absolute_change
                    for record in records.values())
            case 5:
                matches = ranking(products, "product")
            case 6:
                flagged = {name: count for name, count in counts.items() if count > 0}
                matches = bool(flagged) and all(claim("anomaly_count", count, period=YEAR.current,
                                                      metric="weighted_average_discount", filters={"category": name})
                                                for name, count in flagged.items())
            case 7:
                matches = ranking(segments, "segment")
            case 8:
                expected = {point.period.start_date.isoformat(): exact(point.observed) for point in trends.points}
                matches = any({p["label"]: exact(p["value"]) for p in chart["points"] if p["value"] is not None} == expected
                              for chart in answer.get("charts", []) if chart["kind"] == "line")
            case 9:
                matches = claim("unique_purchasing_customers", customers, period=Q2)
            case 10:
                matches = not metrics and set(completed) <= {"get_data_context"}
    return {"accuracy_check": bool(matches and grounded_count == len(metrics)),
            "expected_primary_tool": primary, "tool_selection_ok": primary in completed if primary else matches,
            "grounded_claims": grounded_count, "displayed_claims": len(metrics),
            "unsupported_numeric_claims": len(metrics) - grounded_count}


class EvaluationQuota:
    """Conservatively pace a serial evaluation against the measured Groq quota."""

    def __init__(self, tokens_per_minute):
        self.limit = tokens_per_minute
        self.turns = deque()
        self.http_statuses = []
        self.wait_seconds = 0.0

    async def room_for(self, amount):
        if amount > self.limit:
            raise ProviderError("The evaluation request is larger than its Groq quota.", "evaluation_quota", 429)
        while self.turns:
            now = monotonic()
            if now - self.turns[0][0] >= 61:
                self.turns.popleft()
                continue
            if sum(tokens for _, tokens in self.turns) + amount <= self.limit:
                break
            delay = self.turns[0][0] + 61 - now
            await asyncio.sleep(delay)
            self.wait_seconds += delay

    async def before_request(self, request):
        # This intentionally overestimates the prompt and reserves completion tokens.
        payload = json.loads(request.content)
        amount = (len(request.content) + 2) // 3 + payload.get("max_completion_tokens", payload.get("max_tokens", 1024))
        await self.room_for(amount)
        self.turns.append((monotonic(), amount))

    async def after_response(self, response):
        self.http_statuses.append(response.status_code)
        if response.is_success:
            await response.aread()
            usage = response.json().get("usage", {})
            if type(usage.get("total_tokens")) is int and usage["total_tokens"] >= 0:
                stamp, _ = self.turns.pop()
                self.turns.append((stamp, usage["total_tokens"]))
