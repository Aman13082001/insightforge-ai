from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from statistics import median

from app.analytics.schemas import (
    Coverage, DateRange, Kpis, Metric, MetricChange, Number, TrendOptions, TrendPoint,
)

METRICS = tuple(Kpis.model_fields)
COUNTS = {"completed_order_count", "units_sold", "unique_purchasing_customers"}
RATIOS = {"gross_profit_margin", "weighted_average_discount"}
MISSING_COVERAGE = {"outside", "no_source_data", "no_bucket_orders"}
ZERO = Decimal("0.00")


def rounded(value: Fraction, places: int = 2) -> Decimal:
    """Round a rational number half away from zero without a precision context."""
    whole, remainder = divmod(abs(value.numerator) * 10**places, value.denominator)
    if 2 * remainder >= value.denominator:
        whole += 1
    return Decimal(f"{-whole if value < 0 else whole}e-{places}")


def ratio(numerator: Decimal | int, denominator: Decimal | int) -> Fraction | None:
    return Fraction(numerator) / Fraction(denominator) if denominator != 0 else None


@dataclass(frozen=True)
class Aggregate:
    revenue: Decimal = ZERO
    total_cost: Decimal = ZERO
    list_value: Decimal = ZERO
    discount_units: Decimal = ZERO
    completed_order_count: int = 0
    units_sold: int = 0
    unique_purchasing_customers: int = 0

    @property
    def gross_profit(self) -> Decimal:
        return self.revenue - self.total_cost

    def value(self, metric: Metric) -> Fraction | None:
        match metric:
            case "gross_profit_margin":
                return ratio(self.gross_profit, self.revenue)
            case "average_order_value":
                return ratio(self.revenue, self.completed_order_count)
            case "weighted_average_selling_price":
                return ratio(self.revenue, self.units_sold)
            case "weighted_average_discount":
                return ratio(self.discount_units, self.units_sold)
            case _:
                return Fraction(getattr(self, metric))


def display(metric: Metric, value: Fraction | None) -> Number:
    if value is None:
        return None
    if metric in COUNTS:
        return int(value)
    return rounded(value, 6 if metric in RATIOS else 2)


def observed(aggregate: Aggregate, metric: Metric, coverage: Coverage) -> Fraction | None:
    return None if coverage in MISSING_COVERAGE else aggregate.value(metric)


def metric_change(metric: Metric, current: Fraction | None, previous: Fraction | None) -> MetricChange:
    if current is None or previous is None:
        return MetricChange(absolute_change=None, percentage_change=None, percentage_status="missing_or_undefined")
    delta = current - previous
    return MetricChange(
        absolute_change=display(metric, delta),
        percentage_change=rounded(delta * 100 / abs(previous), 4) if previous else None,
        percentage_status="calculated" if previous else "zero_baseline",
    )


@dataclass(frozen=True)
class Observation:
    period: DateRange
    coverage: Coverage
    complete_bucket: bool
    value: Fraction | None

    @property
    def eligible(self) -> bool:
        return self.complete_bucket and self.coverage == "covered" and self.value is not None


def trend_point(
    observation: Observation, history: list[Observation], options: TrendOptions,
) -> TrendPoint:
    fields = {
        "period": observation.period, "coverage": observation.coverage,
        "observed": display(options.metric, observation.value),
    }
    if not observation.complete_bucket or observation.coverage != "covered":
        return TrendPoint(**fields, status="partial_or_missing")
    if observation.value is None:
        return TrendPoint(**fields, status="undefined_metric")

    baseline = [item for item in history[-options.lookback:] if item.eligible]
    fields["baseline_count"] = len(baseline)
    if baseline:
        fields["baseline_period"] = DateRange(
            start_date=baseline[0].period.start_date, end_date=baseline[-1].period.end_date,
        )
    if len(baseline) < options.min_history:
        return TrendPoint(**fields, status="insufficient_history")

    expected = median(item.value for item in baseline)
    deviation = observation.value - expected
    mad = median(abs(item.value - expected) for item in baseline)
    places = 6 if options.metric in RATIOS else 2
    fields.update(expected=rounded(expected, places), deviation=rounded(deviation, places),
                  median_absolute_deviation=rounded(mad, places))
    if mad == 0:
        return TrendPoint(**fields, status="zero_dispersion")

    score = Fraction("0.67449") * deviation / mad
    return TrendPoint(
        **fields, modified_z_score=rounded(score, 4), status="evaluated",
        is_anomaly=abs(score) >= Fraction(options.threshold),
    )
