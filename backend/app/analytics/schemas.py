from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

type Metric = Literal[
    "revenue", "total_cost", "gross_profit", "gross_profit_margin", "average_order_value",
    "completed_order_count", "units_sold", "unique_purchasing_customers",
    "weighted_average_selling_price", "weighted_average_discount",
]
type Dimension = Literal["region", "product", "category", "segment", "month"]
type Grain = Literal["day", "week", "month"]
type Number = Decimal | int | None
type FilterString = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
type ProductStatus = Literal["shared", "launched", "discontinued", "current_only", "previous_only"]
type Coverage = Literal["covered", "partial", "outside", "no_source_data", "no_bucket_orders"]


class InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DateRange(InputModel):
    start_date: date
    end_date: date

    @property
    def days(self) -> int:
        return (self.end_date - self.start_date).days + 1

    @model_validator(mode="after")
    def check_bounds(self):
        if not 1 <= self.days <= 3660:
            raise ValueError("Date ranges must be ordered and contain 1 to 3,660 inclusive days")
        return self


class Filters(InputModel):
    region: FilterString | None = None
    category: FilterString | None = None
    segment: FilterString | None = None
    product_id: int | None = Field(default=None, ge=1, le=2_147_483_647)


class Periods(InputModel):
    current: DateRange
    previous: DateRange | None = None


class KpiQuery(DateRange, Filters):
    def period(self) -> DateRange:
        return DateRange(start_date=self.start_date, end_date=self.end_date)

    def filters(self) -> Filters:
        return Filters(**self.model_dump(include=set(Filters.model_fields)))


class TrendOptions(InputModel):
    grain: Grain = "month"
    metric: Metric = "revenue"
    lookback: int = Field(default=8, ge=3, le=36)
    min_history: int = Field(default=5, ge=3, le=36)
    threshold: Decimal = Field(default=Decimal("3.5"), ge=1, le=10, allow_inf_nan=False)

    @model_validator(mode="after")
    def check_history(self):
        if self.min_history > self.lookback:
            raise ValueError("min_history must not exceed lookback")
        return self


class TrendQuery(KpiQuery, TrendOptions):
    def options(self) -> TrendOptions:
        return TrendOptions(**self.model_dump(include=set(TrendOptions.model_fields)))


class BreakdownQuery(KpiQuery):
    dimension: Dimension
    metric: Metric = "revenue"
    limit: int = Field(default=20, ge=1, le=100)
    previous_start_date: date | None = None
    previous_end_date: date | None = None

    @model_validator(mode="after")
    def check_previous(self):
        if (self.previous_start_date is None) != (self.previous_end_date is None):
            raise ValueError("Provide both previous_start_date and previous_end_date")
        self.previous_period()
        return self

    def previous_period(self) -> DateRange | None:
        if self.previous_start_date is None:
            return None
        return DateRange(start_date=self.previous_start_date, end_date=self.previous_end_date)


class ComparisonPeriods(Periods):
    previous: DateRange = Field()


class CompareRequest(ComparisonPeriods):
    filters: Filters = Field(default_factory=Filters)


class InvestigateRequest(CompareRequest):
    metric: Metric = "revenue"
    limit: int = Field(default=10, ge=1, le=100)
    trend: TrendOptions = Field(default_factory=TrendOptions)


class QueryProvenance(BaseModel):
    source: Literal["retail_sales", "orders", "products", "customers"]
    sql: str
    parameters: dict[str, date | int | str]


class AnalyticsOptions(BaseModel):
    first_order_date: date | None
    last_order_date: date | None
    regions: list[str]
    categories: list[str]
    segments: list[str]


class Evidence(BaseModel):
    metric_name: str
    numerical_evidence: dict[str, Number]
    periods: Periods
    applied_filters: Filters
    calculation_method: str
    query_provenance: list[QueryProvenance]
    limitations: list[str]


class Kpis(BaseModel):
    revenue: Decimal | None
    total_cost: Decimal | None
    gross_profit: Decimal | None
    gross_profit_margin: Decimal | None
    average_order_value: Decimal | None
    completed_order_count: int | None
    units_sold: int | None
    unique_purchasing_customers: int | None
    weighted_average_selling_price: Decimal | None
    weighted_average_discount: Decimal | None


class PeriodKpis(BaseModel):
    period: DateRange
    days: int
    coverage: Coverage
    matching_sales: bool | None
    metrics: Kpis


class KpiResponse(PeriodKpis):
    evidence: Evidence


class MetricChange(BaseModel):
    absolute_change: Number
    percentage_change: Decimal | None
    percentage_status: Literal["calculated", "zero_baseline", "missing_or_undefined"]


class ComparisonResponse(BaseModel):
    current: PeriodKpis
    previous: PeriodKpis
    changes: dict[Metric, MetricChange]
    equal_period_lengths: bool
    overlap_days: int
    evidence: Evidence


class Contributor(BaseModel):
    key: str
    current_label: str | None
    previous_label: str | None
    current: Number
    previous: Number = None
    change: MetricChange | None = None


class BreakdownResponse(BaseModel):
    dimension: Dimension
    metric: Metric
    rank_by: Literal["value", "absolute_change"]
    positive_contributors: list[Contributor]
    negative_contributors: list[Contributor]
    group_count: int
    unchanged_count: int
    undefined_count: int
    evidence: Evidence


class TrendPoint(BaseModel):
    period: DateRange
    coverage: Coverage
    observed: Number
    expected: Decimal | None = None
    deviation: Decimal | None = None
    median_absolute_deviation: Decimal | None = None
    modified_z_score: Decimal | None = None
    baseline_period: DateRange | None = None
    baseline_count: int = 0
    status: Literal["evaluated", "insufficient_history", "zero_dispersion", "partial_or_missing", "undefined_metric"]
    is_anomaly: bool = False


class TrendsResponse(BaseModel):
    grain: Grain
    metric: Metric
    threshold: Decimal
    points: list[TrendPoint]
    anomalies: list[Evidence]
    evidence: Evidence


class RevenueComponents(BaseModel):
    volume_effect: Decimal
    price_effect: Decimal
    new_product_effect: Decimal
    discontinued_product_effect: Decimal
    current_only_effect: Decimal
    previous_only_effect: Decimal
    rounding_residual: Decimal


class ProfitComponents(BaseModel):
    volume_effect: Decimal
    selling_price_effect: Decimal
    unit_cost_effect: Decimal
    new_product_effect: Decimal
    discontinued_product_effect: Decimal
    current_only_effect: Decimal
    previous_only_effect: Decimal
    rounding_residual: Decimal


class SellingPriceDetail(BaseModel):
    list_price_effect: Decimal
    discount_effect: Decimal
    rounding_residual: Decimal


class ProductContribution(BaseModel):
    product_id: int
    sku: str
    status: ProductStatus
    available_from: date
    discontinued_on: date | None
    current_quantity: int
    previous_quantity: int
    current_effective_price: Decimal | None
    previous_effective_price: Decimal | None
    revenue_change: Decimal
    gross_profit_change: Decimal
    revenue: RevenueComponents
    profit: ProfitComponents
    selling_price_detail: SellingPriceDetail


class Decomposition(BaseModel):
    revenue_change: Decimal
    total_cost_change: Decimal
    gross_profit_change: Decimal
    revenue: RevenueComponents
    profit: ProfitComponents
    selling_price_detail: SellingPriceDetail
    product_count: int
    products: list[ProductContribution]


class DecompositionResponse(Decomposition):
    revenue_evidence: Evidence
    profit_evidence: Evidence


class CatalogEvent(BaseModel):
    product_id: int
    sku: str
    event_date: date
    kind: Literal["launch", "discontinuation"]
    in_current: bool
    in_previous: bool


class CatalogEvents(BaseModel):
    launches_current: int
    launches_previous: int
    discontinuations_current: int
    discontinuations_previous: int
    events: list[CatalogEvent]
    evidence: Evidence


class InvestigationResponse(BaseModel):
    comparison: ComparisonResponse
    decomposition: DecompositionResponse | None
    breakdowns: dict[Dimension, BreakdownResponse]
    trends: TrendsResponse
    catalog_events: CatalogEvents
    limitations: list[str]
