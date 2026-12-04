from sqlalchemy import Connection

from app.analytics.calculations import METRICS, MISSING_COVERAGE, Aggregate, display, metric_change, observed
from app.analytics.decomposition import decompose
from app.analytics.queries import Group, investigation_sales, product_catalog, sales_query, source_coverage
from app.analytics.schemas import (
    BreakdownResponse, CatalogEvent, CatalogEvents, ComparisonPeriods, ComparisonResponse, Contributor, DateRange, DecompositionResponse,
    Dimension, Evidence, Filters, InvestigateRequest, InvestigationResponse, KpiResponse, Kpis, Metric, PeriodKpis,
    Periods, TrendOptions, TrendsResponse,
)
from app.analytics.trends import load_trends

DIMENSIONS = ("region", "product", "category", "segment", "month")
KPI_METHOD = (
    "Sum completed line revenue, cost and units. Gross profit is revenue minus cost. "
    "Count distinct matching orders and customers. Divide revenue by matching orders for AOV, "
    "revenue by units for selling price, gross profit by revenue for margin, and sum(quantity × discount rate) "
    "by units for weighted discount. Ratios are fractions."
)
SOURCE_LIMITATION = "Coverage is inferred from the first and last order dates. Gaps within those dates cannot be distinguished from zero activity."
DESCRIPTIVE_LIMITATION = "These results describe measured changes and do not establish causality."
COMPARISON_METHOD = "Absolute change is current minus previous. Percentage change divides by the absolute previous value and multiplies by 100."
TREND_METHOD = (
    "The expected value is the median of eligible earlier complete buckets in a fixed rolling window. "
    "The modified z-score is 0.67449 × deviation / median absolute deviation."
)
TREND_LIMITATIONS = (
    "Flags are heuristic screening signals. Scores are not p-values or prediction intervals, and no seasonality or trend adjustment is applied.",
    "A baseline bucket must span a full calendar bucket and contain a source order. An empty source bucket is treated as unknown. "
    "Order presence does not prove ingestion completeness. Zero dispersion leaves the score undefined.",
)


class Analytics:
    def __init__(self, connection: Connection):
        self.connection = connection
        self.source, self.coverage_query = source_coverage(connection)

    def limitations(self, periods: Periods) -> list[str]:
        limitations = [SOURCE_LIMITATION, DESCRIPTIVE_LIMITATION]
        for label in ("current", "previous"):
            if (window := getattr(periods, label)) is not None:
                coverage = self.source.for_period(window)
                if coverage == "partial":
                    limitations.append(f"The {label} period partially overlaps order history. Only recorded sales are included.")
                if coverage in MISSING_COVERAGE:
                    limitations.append(f"The {label} period has no source coverage. Its values are undefined.")
        if periods.previous is not None:
            if periods.current.days != periods.previous.days:
                limitations.append("Period lengths differ. Totals and components are shown as recorded without daily normalization.")
            if overlap_days(periods):
                limitations.append("Periods overlap. Sales on shared dates are included in both windows.")
            if periods.current.start_date < periods.previous.start_date:
                limitations.append("The current window starts before the previous window. Comparisons follow the supplied order.")
        return limitations

    def evidence(self, metric, values, periods, filters, method, queries, extra=()) -> Evidence:
        return Evidence(
            metric_name=metric, numerical_evidence=values, periods=periods, applied_filters=filters,
            calculation_method=method, query_provenance=[*queries, self.coverage_query],
            limitations=[*self.limitations(periods), *extra],
        )

    def period_kpis(self, period: DateRange, aggregate: Aggregate) -> PeriodKpis:
        coverage = self.source.for_period(period)
        return PeriodKpis(
            period=period, days=period.days, coverage=coverage,
            matching_sales=None if coverage in MISSING_COVERAGE else aggregate.units_sold > 0,
            metrics=Kpis(**{metric: display(metric, observed(aggregate, metric, coverage)) for metric in METRICS}),
        )

    def kpis(self, period: DateRange, filters: Filters) -> KpiResponse:
        aggregates, query = sales_query(self.connection, period, filters)
        data = self.period_kpis(period, aggregates[None].aggregate)
        evidence = self.evidence(
            "retail_kpis", data.metrics.model_dump(), Periods(current=period), filters, KPI_METHOD, [query],
            ["Ratios with zero denominators are undefined. Filters apply to individual completed lines."],
        )
        return KpiResponse(**data.model_dump(), evidence=evidence)

    def compare(self, periods: ComparisonPeriods, filters: Filters, grouped=None) -> ComparisonResponse:
        current, previous = periods.current, periods.previous
        if grouped is None:
            current_groups, current_query = sales_query(self.connection, current, filters)
            previous_groups, previous_query = sales_query(self.connection, previous, filters)
            queries = [current_query, previous_query]
        else:
            previous_groups, current_groups, queries = grouped
        after, before = current_groups[None].aggregate, previous_groups[None].aggregate
        current_kpis, previous_kpis = self.period_kpis(current, after), self.period_kpis(previous, before)
        changes = {
            metric: metric_change(metric, observed(after, metric, current_kpis.coverage), observed(before, metric, previous_kpis.coverage))
            for metric in METRICS
        }
        values = {}
        for metric in METRICS:
            values[f"current_{metric}"] = getattr(current_kpis.metrics, metric)
            values[f"previous_{metric}"] = getattr(previous_kpis.metrics, metric)
            values[f"{metric}_change"] = changes[metric].absolute_change
            values[f"{metric}_percentage_change"] = changes[metric].percentage_change
        evidence = self.evidence(
            "retail_kpi_comparison", values, periods, filters, f"{KPI_METHOD} {COMPARISON_METHOD}",
            queries, ["Percentage change is undefined for a zero baseline or an undefined KPI."],
        )
        return ComparisonResponse(
            current=current_kpis, previous=previous_kpis, changes=changes, equal_period_lengths=current.days == previous.days,
            overlap_days=overlap_days(periods), evidence=evidence,
        )

    def breakdown(
        self, periods: Periods, filters: Filters, dimension: Dimension, metric: Metric, limit: int,
        grouped=None,
    ) -> BreakdownResponse:
        current, previous = periods.current, periods.previous
        if grouped is None:
            after, current_query = sales_query(self.connection, current, filters, dimension, metric)
            if previous is None:
                before, queries = {}, [current_query]
            else:
                before, previous_query = sales_query(self.connection, previous, filters, dimension, metric)
                queries = [current_query, previous_query]
        else:
            before, after, queries = grouped

        extra = ["A breakdown describes one dimension. Groups can share orders and customers, and different dimensions overlap."]
        if dimension == "month" and previous is not None:
            after, before = align_months(after, current), align_months(before, previous)
            extra.append("Calendar months are paired by their relative position in each period. Partial months use recorded values.")
        current_coverage = self.source.for_period(current)
        previous_coverage = self.source.for_period(previous) if previous else None
        positive, negative = [], []
        unchanged = undefined = 0
        empty = Group("", Aggregate())

        for key in sorted(after.keys() | before.keys()):
            new, old = after.get(key, empty), before.get(key, empty)
            now = observed(new.aggregate, metric, current_coverage)
            then = observed(old.aggregate, metric, previous_coverage) if previous else None
            difference = metric_change(metric, now, then) if previous else None
            if previous and (now is None or then is None):
                undefined += 1
                continue
            rank = now - then if previous else now
            if rank is None:
                undefined += 1
                continue
            if rank == 0:
                unchanged += 1
                continue
            contributor = Contributor(
                key=str(key), current_label=str(new.label) if new.label else None,
                previous_label=str(old.label) if old.label else None,
                current=display(metric, now), previous=display(metric, then), change=difference,
            )
            (positive if rank > 0 else negative).append((rank, contributor))

        winners = [row for _, row in sorted(positive, key=lambda item: (-item[0], item[1].key))[:limit]]
        losers = [row for _, row in sorted(negative, key=lambda item: (item[0], item[1].key))[:limit]]
        count = len(after.keys() | before.keys())
        values = {"group_count": count, "unchanged_count": unchanged, "undefined_count": undefined}
        for contributor in [*winners, *losers]:
            values[f"{contributor.key}_current"] = contributor.current
            if contributor.change:
                values[f"{contributor.key}_previous"] = contributor.previous
                values[f"{contributor.key}_change"] = contributor.change.absolute_change
        method = f"{KPI_METHOD} Rank positive and negative groups by {'signed period-to-period change' if previous else 'signed current value'}."
        if previous:
            method = f"{method} {COMPARISON_METHOD}"
        return BreakdownResponse(
            dimension=dimension, metric=metric, rank_by="absolute_change" if previous else "value",
            positive_contributors=winners, negative_contributors=losers, group_count=count, unchanged_count=unchanged,
            undefined_count=undefined, evidence=self.evidence(metric, values, periods, filters, method, queries, extra),
        )

    def trends(self, period: DateRange, filters: Filters, options: TrendOptions, current_data=None) -> TrendsResponse:
        points, queries = load_trends(self.connection, self.source, period, filters, options, current_data)
        method = f"{KPI_METHOD} {TREND_METHOD}"
        anomalies = [self.evidence(
            options.metric, {
                "observed": point.observed, "expected": point.expected, "deviation": point.deviation,
                "median_absolute_deviation": point.median_absolute_deviation, "modified_z_score": point.modified_z_score,
                "threshold": options.threshold, "baseline_count": point.baseline_count,
            }, Periods(current=point.period, previous=point.baseline_period), filters, method, queries, TREND_LIMITATIONS,
        ) for point in points if point.is_anomaly]
        evidence = self.evidence(options.metric, {
            "bucket_count": len(points), "anomaly_count": len(anomalies), "lookback": options.lookback,
            "min_history": options.min_history, "threshold": options.threshold,
        }, Periods(current=period), filters, method, queries, TREND_LIMITATIONS)
        return TrendsResponse(
            grain=options.grain, metric=options.metric, threshold=options.threshold, points=points,
            anomalies=anomalies, evidence=evidence,
        )

    def investigate(self, request: InvestigateRequest) -> InvestigationResponse:
        current, previous, filters = request.current, request.previous, request.filters
        periods = ComparisonPeriods(current=current, previous=previous)
        month_metric = request.trend.metric if request.trend.grain == "month" else None
        previous_groups, current_groups, grouped_query = investigation_sales(
            self.connection, periods, filters, request.metric, month_metric,
        )
        comparison = self.compare(periods, filters, (previous_groups["total"], current_groups["total"], [grouped_query]))
        before, after = previous_groups["product"], current_groups["product"]
        catalog, catalog_query = product_catalog(
            self.connection, filters, min(current.start_date, previous.start_date), max(current.end_date, previous.end_date),
        )
        breakdowns = {
            dimension: self.breakdown(
                periods, filters, dimension, request.metric, request.limit,
                grouped=(previous_groups[dimension], current_groups[dimension], [grouped_query]),
            ) for dimension in DIMENSIONS
        }
        result = None
        if not {comparison.current.coverage, comparison.previous.coverage} & MISSING_COVERAGE:
            result = decompose(
                {key: group.aggregate for key, group in before.items()},
                {key: group.aggregate for key, group in after.items()}, catalog, periods, request.limit,
            )
            if (result.revenue_change != comparison.changes["revenue"].absolute_change
                    or result.gross_profit_change != comparison.changes["gross_profit"].absolute_change):
                raise ArithmeticError("Product contributions do not reconcile with period KPIs")
            queries = [grouped_query, catalog_query]
            decomposition_limitations = [
                "Product detail is limited by absolute revenue or profit change. Totals include every matching product.",
                "Lifecycle classifications use catalog dates and sales presence. Timing does not attribute the reason for a sales change.",
                "The rounding residual reconciles cents after exact aggregation. Product-level rounded effects can sum differently from the aggregate effects.",
            ]
            revenue_evidence = self.evidence(
                "revenue_change", {"actual_change": result.revenue_change} | result.revenue.model_dump(), periods, filters,
                "For shared products, volume effect is (q1−q0) × p0 and price effect is (p1−p0) × q1, "
                "where effective p is completed revenue divided by units. Entry and exit products contribute their signed revenue.",
                queries, decomposition_limitations,
            )
            profit_evidence = self.evidence(
                "gross_profit_change", {"actual_change": result.gross_profit_change, "revenue_change": result.revenue_change,
                    "cost_change": result.total_cost_change, "list_price_effect": result.selling_price_detail.list_price_effect,
                    "discount_effect": result.selling_price_detail.discount_effect,
                    "selling_price_rounding_residual": result.selling_price_detail.rounding_residual} | result.profit.model_dump(),
                periods, filters, "For shared products, profit volume uses prior per-unit margin, selling price uses "
                "current quantity, and unit cost has the opposite sign of the cost change at current quantity. "
                "List price and realized discount are components of the selling-price effect. Entry and exit use signed gross profit.",
                queries, decomposition_limitations,
            )
            result = DecompositionResponse(**result.model_dump(), revenue_evidence=revenue_evidence, profit_evidence=profit_evidence)
        return InvestigationResponse(
            comparison=comparison, decomposition=result, breakdowns=breakdowns,
            trends=self.trends(current, filters, request.trend, (current_groups["month"], grouped_query) if month_metric else None),
            catalog_events=self.catalog_events(catalog, catalog_query, periods, filters, request.limit),
            limitations=[*self.limitations(periods), "Dimension rankings overlap and must be interpreted independently."],
        )

    def catalog_events(self, catalog, catalog_query, periods: ComparisonPeriods, filters, limit) -> CatalogEvents:
        events = []
        for product in catalog.values():
            for kind, day in (("launch", product.available_from), ("discontinuation", product.discontinued_on)):
                if day is None:
                    continue
                current = periods.current.start_date <= day <= periods.current.end_date
                previous = periods.previous.start_date <= day <= periods.previous.end_date
                if current or previous:
                    events.append(CatalogEvent(product_id=product.product_id, sku=product.sku, event_date=day,
                                               kind=kind, in_current=current, in_previous=previous))
        events.sort(key=lambda event: (event.event_date, event.product_id, event.kind))
        counts = {
            f"{name}_{period}": sum(event.kind == kind and getattr(event, f"in_{period}") for event in events)
            for name, kind in (("launches", "launch"), ("discontinuations", "discontinuation"))
            for period in ("current", "previous")
        }
        evidence = self.evidence(
            "catalog_lifecycle_events", counts, periods, filters,
            "Count catalog availability start and discontinuation dates inside each inclusive window.", [catalog_query],
            ["Product and category filters apply to catalog events. Region and segment apply to sales only.",
             "Detail is capped. Counts include every matching catalog event, including products without sales."],
        )
        return CatalogEvents(**counts, events=events[:limit], evidence=evidence)


def overlap_days(periods: Periods) -> int:
    current, previous = periods.current, periods.previous
    if previous is None:
        return 0
    return max(0, (min(current.end_date, previous.end_date) - max(current.start_date, previous.start_date)).days + 1)


def align_months(groups: dict, period: DateRange) -> dict[int, Group]:
    return {
        12 * (month.year - period.start_date.year) + month.month - period.start_date.month: group
        for month, group in groups.items()
    }
