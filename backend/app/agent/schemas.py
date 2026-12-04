from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.agent.config import ProviderName
from app.analytics.schemas import DateRange, Filters, Number, Periods, QueryProvenance, TrendsResponse

type Units = Literal["usd", "ratio", "percent", "count", "number"]
type ToolName = Literal["get_kpis", "get_trends", "compare_periods", "get_breakdown", "investigate_change",
                        "detect_anomalies", "get_data_context"]
type Decision = Literal["answer", "clarification", "unsupported"]
type Clarification = Literal["period", "comparison_period", "metric"]
type Followup = Literal["periods", "mix", "discount", "cost", "validate"]
type SafeText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class AgentInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class ChatMessage(AgentInput):
    role: Literal["user", "assistant"]
    content: SafeText


class ChatContext(AgentInput):
    current: DateRange | None = None
    previous: DateRange | None = None
    filters: Filters = Field(default_factory=Filters)


class ChatRequest(AgentInput):
    question: SafeText
    history: list[ChatMessage] = Field(default_factory=list, max_length=10)
    context: ChatContext = Field(default_factory=ChatContext)
    stream: bool = False
    query_mode: Literal["auto", "sql", "verified", "assisted"] = "auto"


class EvidenceRecord(BaseModel):
    id: str
    metric_name: str
    numerical_evidence: dict[str, Number]
    periods: Periods | None
    applied_filters: Filters
    calculation_method: str
    query_provenance: list[QueryProvenance]
    limitations: list[str]


class ClaimReference(AgentInput):
    evidence_id: str = Field(pattern=r"^E[1-9]\d{0,2}$")
    key: str = Field(min_length=1, max_length=180)
    value: str = Field(pattern=r"^[+-]?\d{1,32}(\.\d{1,24})?$", max_length=60)


class AnswerPlan(AgentInput):
    kind: Decision
    clarification: Clarification | None = None
    claims: list[ClaimReference] = Field(default_factory=list, max_length=8)
    followups: list[Followup] = Field(default_factory=list, max_length=3)


class VerifiedClaim(BaseModel):
    evidence_id: str
    key: str
    label: str
    value: Decimal
    unit: Units


class ChartPoint(BaseModel):
    label: str
    value: Decimal | None
    expected: Decimal | None = None


class ChartSpec(BaseModel):
    evidence_id: str
    title: str
    kind: Literal["line", "bar"]
    unit: Units
    points: list[ChartPoint]


class RankedContribution(BaseModel):
    evidence_id: str
    dimension: str
    label: str
    value: Decimal
    unit: Units


class ToolProgress(BaseModel):
    name: ToolName | Literal["unrecognized_tool", "query_retail_sql"]
    state: Literal["started", "completed", "rejected", "failed"]
    evidence_ids: list[str] = Field(default_factory=list)
    elapsed_ms: int | None = None
    message: str | None = None


class RunUsage(BaseModel):
    provider_calls: int = 0
    tool_attempts: int = 0
    tool_calls: int = 0
    rejected_plans: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    budget_tokens: int = 0
    usage_source: Literal["not_applicable", "reported", "estimated"] = "not_applicable"


class SqlColumn(BaseModel):
    name: str
    unit: Units | None = None


class SqlResult(BaseModel):
    evidence_id: str
    columns: list[SqlColumn]
    rows: list[list[str | None]]
    truncated: bool
    execution_ms: int


class SemanticVerification(BaseModel):
    method: Literal["independent_contract"] = "independent_contract"
    proposal: Literal["matched", "corrected", "unavailable"]
    metrics: list[str]
    dimensions: list[str]
    filters: dict[str, str | int]
    observations: list[str]
    hypotheses: list[str] = Field(default_factory=list)


class ChatAnswer(BaseModel):
    kind: Decision | Literal["abstained"]
    provider: ProviderName
    executive_summary: str
    metrics: list[VerifiedClaim] = Field(default_factory=list)
    evidence: list[EvidenceRecord] = Field(default_factory=list)
    ranked_contributions: list[RankedContribution] = Field(default_factory=list)
    charts: list[ChartSpec] = Field(default_factory=list)
    suggested_followups: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    tools: list[ToolProgress] = Field(default_factory=list)
    usage: RunUsage
    elapsed_ms: int
    sql_result: SqlResult | None = None
    semantic_verification: SemanticVerification | None = None


class AgentStatus(BaseModel):
    provider: ProviderName
    state: Literal["disabled", "misconfigured", "ready", "configured"]
    database_access: Literal["dedicated_reader", "read_only_transaction", "unavailable"]
    synthetic_data: bool = True
    text_to_sql: bool = False
    verified: bool = False
    default_mode: Literal["auto", "verified"] = "auto"


class DataContext(BaseModel):
    first_order_date: date | None
    last_order_date: date | None
    regions: list[str]
    categories: list[str]
    segments: list[str]
    evidence: EvidenceRecord


class AnomalyScreen(BaseModel):
    results: list[TrendsResponse]
    category_count: int | None = None
