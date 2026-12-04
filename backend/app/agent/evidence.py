from dataclasses import dataclass, field
from decimal import Decimal

from pydantic import BaseModel

from app.agent.schemas import AnomalyScreen, ChartPoint, ChartSpec, DataContext, EvidenceRecord, RankedContribution, Units
from app.analytics.schemas import BreakdownResponse, Evidence, InvestigationResponse, TrendsResponse

RATES = ("gross_profit_margin", "weighted_average_discount")
COUNT_METRICS = ("units_sold", "completed_order_count", "unique_purchasing_customers")
MONEY_METRICS = ("revenue", "total_cost", "gross_profit", "average_order_value", "weighted_average_selling_price")


def units(evidence: EvidenceRecord, key: str) -> Units:
    metric = evidence.metric_name
    if key.endswith("percentage_change") or key.endswith("_pct"):
        return "percent"
    if key.endswith(("_count", "_days")) or key in {"lookback", "min_history", "baseline_count"}:
        return "count"
    if key in {"modified_z_score", "threshold"}:
        return "number"
    if metric in RATES or any(name in key for name in RATES):
        return "ratio"
    if metric in COUNT_METRICS or any(name in key for name in COUNT_METRICS):
        return "count"
    if metric in MONEY_METRICS or any(name in key for name in MONEY_METRICS) or metric in {"revenue_change", "gross_profit_change"}:
        return "usd"
    return "number"


def label(key: str) -> str:
    name = key.replace("_", " ")
    return name[:1].upper() + name[1:]


def exact(value) -> Decimal:
    return Decimal(value) if isinstance(value, int | Decimal) else Decimal(str(value))


@dataclass
class Observation:
    evidence: list[EvidenceRecord] = field(default_factory=list)
    charts: list[ChartSpec] = field(default_factory=list)
    contributions: list[RankedContribution] = field(default_factory=list)
    category_summaries: list[EvidenceRecord] = field(default_factory=list)
    context: dict | None = None

    def for_provider(self) -> dict:
        records = sorted(self.evidence, key=lambda record: "observed" in record.numerical_evidence)
        result = {"evidence": [
            {"id": record.id, "metric": record.metric_name,
             "periods": record.periods.model_dump(mode="json") if record.periods else None,
             "filters": record.applied_filters.model_dump(mode="json", exclude_none=True),
             "facts": {key: format(exact(value), "f") for key, value in list(record.numerical_evidence.items())[:26]
                       if value is not None}}
            for record in records
        ]}
        if self.context is not None:
            result["dataset"] = self.context
        return result


def project(result: BaseModel, next_id: int) -> Observation:
    projection = Observation()

    def add(evidence: Evidence | EvidenceRecord, numbers: dict | None = None) -> EvidenceRecord:
        payload = evidence.model_dump(exclude={"id"})
        if numbers:
            payload["numerical_evidence"] = numbers | payload["numerical_evidence"]
        record = EvidenceRecord(id=f"E{next_id + len(projection.evidence)}", **payload)
        projection.evidence.append(record)
        return record

    def breakdown(data: BreakdownResponse) -> None:
        record = add(data.evidence)
        ranking = []
        for row in [*data.positive_contributors[:5], *data.negative_contributors[:5]]:
            key = f"{row.key}_{'change' if row.change else 'current'}"
            value = record.numerical_evidence.get(key)
            if value is None:
                continue
            name = row.current_label or row.previous_label or row.key
            ranking.append(RankedContribution(evidence_id=record.id, dimension=data.dimension, label=name,
                                              value=exact(value), unit=units(record, key)))
        if ranking:
            projection.contributions.extend(ranking)
            projection.charts.append(ChartSpec(
                evidence_id=record.id, title=f"{label(data.metric)} by {data.dimension}", kind="bar",
                unit=ranking[0].unit, points=[ChartPoint(label=row.label, value=row.value) for row in ranking],
            ))

    def trends(data: TrendsResponse) -> EvidenceRecord:
        points = data.points[-60:]
        numbers = {f"{point.period.start_date}_observed": point.observed for point in points}
        numbers |= {f"{point.period.start_date}_expected": point.expected for point in points if point.expected is not None}
        # The newest observation and coverage counters come first in the provider projection.
        latest = next((point for point in reversed(points) if point.observed is not None), None)
        summary = {"latest_observed": latest.observed} if latest else {}
        summary |= data.evidence.numerical_evidence
        record = add(data.evidence, summary | numbers)
        if points:
            projection.charts.append(ChartSpec(
                evidence_id=record.id, title=f"{label(data.metric)} trend", kind="line", unit=units(record, "latest_observed"),
                points=[ChartPoint(label=point.period.start_date.isoformat(),
                                   value=exact(point.observed) if point.observed is not None else None,
                                   expected=exact(point.expected) if point.expected is not None else None) for point in points],
            ))
        flags = sorted(data.anomalies, key=lambda anomaly: -abs(anomaly.numerical_evidence.get("modified_z_score", 0)))
        for flag in flags[:3]:
            add(flag)
        return record

    match result:
        case DataContext():
            add(result.evidence)
            projection.context = result.model_dump(mode="json", exclude={"evidence"})
        case BreakdownResponse():
            breakdown(result)
        case TrendsResponse():
            trends(result)
        case AnomalyScreen():
            for screen in result.results:
                if result.category_count is not None:
                    checked = len(result.results)
                    screen.evidence.limitations.append(
                        f"The tool screened {checked} of {result.category_count} catalog categories separately in name order."
                    )
                summary = trends(screen)
                if result.category_count is not None:
                    projection.category_summaries.append(summary)
        case InvestigationResponse():
            if result.decomposition:
                add(result.decomposition.revenue_evidence)
                add(result.decomposition.profit_evidence)
            add(result.comparison.evidence)
            for data in result.breakdowns.values():
                breakdown(data)
            add(result.catalog_events.evidence)
        case _:
            add(result.evidence)
    return projection
