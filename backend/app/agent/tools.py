import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import Engine, text

from app.agent.schemas import AgentInput, AnomalyScreen, DataContext, EvidenceRecord, ToolName
from app.analytics.queries import OPTIONS_SQL, analytics_options
from app.analytics.schemas import (
    BreakdownResponse, CompareRequest, ComparisonPeriods, ComparisonResponse, DateRange, Dimension, Filters,
    InvestigateRequest, InvestigationResponse, KpiResponse, Metric, Periods, QueryProvenance, TrendOptions, TrendsResponse,
)
from app.analytics.service import Analytics


class Scoped(AgentInput):
    period: DateRange
    filters: Filters = Field(default_factory=Filters)


class TrendArgs(Scoped, TrendOptions):
    def options(self) -> TrendOptions:
        return TrendOptions(**self.model_dump(include=set(TrendOptions.model_fields)))


class AnomalyArgs(TrendArgs):
    group_by: Literal["category"] | None = None

    @model_validator(mode="after")
    def check_category(self):
        if self.group_by and self.filters.category:
            raise ValueError("Specify a category filter or group by category")
        return self


class BreakdownArgs(Scoped):
    previous: DateRange | None = None
    dimension: Dimension
    metric: Metric = "revenue"
    limit: int = Field(default=8, ge=1, le=15)


class InvestigationArgs(InvestigateRequest):
    limit: int = Field(default=8, ge=1, le=15)


@dataclass(frozen=True)
class ToolSpec:
    description: str
    arguments: type[BaseModel]
    result: type[BaseModel]


REGISTRY: dict[ToolName, ToolSpec] = {
    "get_kpis": ToolSpec("Completed sales KPIs for one period.", Scoped, KpiResponse),
    "get_trends": ToolSpec("One metric over calendar buckets.", TrendArgs, TrendsResponse),
    "compare_periods": ToolSpec("Compare all KPIs across two explicit date ranges.", CompareRequest, ComparisonResponse),
    "get_breakdown": ToolSpec("Rank groups for one dimension, optionally by change against a previous period.", BreakdownArgs, BreakdownResponse),
    "investigate_change": ToolSpec("Reconcile revenue and gross profit effects, ranks and catalog events across two periods.",
                                   InvestigationArgs, InvestigationResponse),
    "detect_anomalies": ToolSpec("Screen one metric against rolling median and MAD. Set group_by to category to screen up to 8 categories separately.",
                                 AnomalyArgs, AnomalyScreen),
    "get_data_context": ToolSpec("Get observed order date coverage and filter labels for the synthetic dataset.", AgentInput, DataContext),
}


def provider_tools() -> list[dict]:
    return [{"type": "function", "function": {"name": name, "description": spec.description,
            "parameters": portable_schema(spec.arguments.model_json_schema())}} for name, spec in REGISTRY.items()]


def portable_schema(schema: dict) -> dict:
    definitions = schema.get("$defs", {})

    def inline(value):
        if isinstance(value, list):
            return [inline(item) for item in value]
        if not isinstance(value, dict):
            return value
        if ref := value.get("$ref"):
            return inline(definitions[ref.rsplit("/", 1)[-1]])
        return {key: inline(item) for key, item in value.items() if key not in {"$defs", "title", "default"}}

    return inline(schema)


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def validate_call(name: str, arguments: str) -> BaseModel:
    if name not in REGISTRY or len(arguments.encode("utf-8")) > 4096:
        raise ValueError("Invalid tool name or argument size")
    json.loads(arguments, object_pairs_hook=unique_object)
    return REGISTRY[name].arguments.model_validate_json(arguments, strict=True)


def data_context(analytics: Analytics) -> DataContext:
    options = analytics_options(analytics.connection, analytics.source)
    first, last = options.first_order_date, options.last_order_date
    days = (last - first).days + 1 if first and last else None
    periods = Periods(current=DateRange(start_date=first, end_date=last)) if days and days <= 3660 else None
    evidence = EvidenceRecord(
        id="", metric_name="dataset_coverage",
        numerical_evidence={"covered_days": days, "region_count": len(options.regions),
                            "category_count": len(options.categories), "segment_count": len(options.segments)},
        periods=periods, applied_filters=Filters(), calculation_method="Read the earliest and latest order dates and distinct filter labels.",
        query_provenance=[analytics.coverage_query, QueryProvenance(source="customers", sql=OPTIONS_SQL, parameters={})],
        limitations=["This is a synthetic dataset. The outer order dates do not establish completeness within that range."],
    )
    return DataContext(**options.model_dump(), evidence=evidence)


def dispatch(analytics: Analytics, name: ToolName, args: BaseModel) -> BaseModel:
    match name:
        case "get_kpis":
            return analytics.kpis(args.period, args.filters)
        case "get_trends":
            return analytics.trends(args.period, args.filters, args.options())
        case "detect_anomalies":
            if not args.group_by:
                return AnomalyScreen(results=[analytics.trends(args.period, args.filters, args.options())])
            categories = analytics_options(analytics.connection, analytics.source).categories
            results = [analytics.trends(args.period, args.filters.model_copy(update={"category": category}), args.options())
                       for category in categories[:8]]
            return AnomalyScreen(results=results, category_count=len(categories))
        case "compare_periods":
            return analytics.compare(ComparisonPeriods(current=args.current, previous=args.previous), args.filters)
        case "get_breakdown":
            return analytics.breakdown(Periods(current=args.period, previous=args.previous), args.filters,
                                       args.dimension, args.metric, args.limit)
        case "investigate_change":
            return analytics.investigate(args)
        case "get_data_context":
            return data_context(analytics)


class ToolExecutor:
    def __init__(self, engine: Engine, timeout_seconds: float, workers: int):
        self.engine = engine
        self.timeout_ms = max(1, int(timeout_seconds * 1000))
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="retail-agent")

    def close(self) -> None:
        self.pool.shutdown(wait=False, cancel_futures=True)

    async def execute(self, name: ToolName, args: BaseModel) -> BaseModel:
        return await asyncio.get_running_loop().run_in_executor(self.pool, self._read, name, args)

    def _read(self, name: ToolName, args: BaseModel) -> BaseModel:
        with self.engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection, connection.begin():
            connection.execute(text("SET TRANSACTION READ ONLY"))
            connection.execute(text("SELECT set_config('statement_timeout', :timeout, true), "
                                    "set_config('transaction_timeout', :timeout, true)"), {"timeout": f"{self.timeout_ms}ms"})
            return REGISTRY[name].result.model_validate(dispatch(Analytics(connection), name, args))
