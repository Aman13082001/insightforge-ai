from datetime import date
from decimal import Decimal
from fractions import Fraction

import pytest

from app.analytics.calculations import Aggregate, Observation, metric_change, rounded, trend_point
from app.analytics.decomposition import decompose
from app.analytics.queries import CatalogProduct
from app.analytics.schemas import ComparisonPeriods, DateRange, TrendOptions


def period(start, end):
    return DateRange(start_date=start, end_date=end)


PERIODS = ComparisonPeriods(current=period("2025-03-01", "2025-03-31"),
                            previous=period("2025-02-01", "2025-02-28"))


def sales(revenue, cost, units, list_value=None):
    return Aggregate(revenue=Decimal(revenue), total_cost=Decimal(cost), units_sold=units,
                     list_value=Decimal(list_value if list_value is not None else revenue))


def test_exact_reconciliation_reports_rounding_residual_and_nested_discount():
    product = CatalogProduct(1, "A", date(2024, 1, 1), None)
    before, after = sales("0.01", "0.02", 2, "0.02"), sales("0.02", "0.03", 3, "0.06")
    result = decompose({1: before}, {1: after}, {1: product}, PERIODS, 10)
    assert result.revenue_change == Decimal("0.01")
    assert result.revenue.volume_effect == result.revenue.price_effect == Decimal("0.01")
    assert result.revenue.rounding_residual == Decimal("-0.01")
    assert sum(result.revenue.model_dump().values()) == result.revenue_change
    assert sum(result.profit.model_dump().values()) == result.gross_profit_change == Decimal("0.00")
    assert sum(result.selling_price_detail.model_dump().values()) == result.profit.selling_price_effect
    assert result.selling_price_detail.discount_effect == Decimal("-0.03")
    assert rounded(Fraction(-1, 200)) == Decimal("-0.01")


def test_lifecycle_status_uses_catalog_and_treats_zero_revenue_units_as_shared():
    catalog = {
        1: CatalogProduct(1, "NEW", date(2025, 3, 1), None),
        2: CatalogProduct(2, "RETIRED", date(2024, 1, 1), date(2025, 3, 20)),
        3: CatalogProduct(3, "CURRENT", date(2024, 1, 1), None),
        4: CatalogProduct(4, "PREVIOUS", date(2024, 1, 1), None),
        5: CatalogProduct(5, "FREE", date(2024, 1, 1), None),
    }
    before = {2: sales("5", "3", 1), 4: sales("6", "2", 1), 5: sales("0", "1", 2, "2")}
    after = {1: sales("8", "4", 1), 3: sales("2", "1", 1), 5: sales("0", "1", 3, "3")}
    result = decompose(before, after, catalog, PERIODS, 10)
    assert {row.sku: row.status for row in result.products} == {
        "NEW": "launched", "RETIRED": "discontinued", "CURRENT": "current_only",
        "PREVIOUS": "previous_only", "FREE": "shared",
    }
    assert result.revenue.new_product_effect == Decimal("8")
    assert result.revenue.discontinued_product_effect == Decimal("-5")
    assert result.revenue.current_only_effect == Decimal("2")
    assert result.revenue.previous_only_effect == Decimal("-6")
    assert sum(result.revenue.model_dump().values()) == result.revenue_change == Decimal("-1")
    assert sum(result.profit.model_dump().values()) == result.gross_profit_change


def test_empty_kpis_and_percentage_denominators():
    aggregate = Aggregate(revenue=Decimal("0.00"), total_cost=Decimal("4.00"), units_sold=2,
                          completed_order_count=1, discount_units=Decimal("2.00"))
    assert aggregate.value("gross_profit_margin") is None
    assert aggregate.value("average_order_value") == 0
    assert aggregate.value("weighted_average_discount") == 1
    assert metric_change("revenue", Fraction(4), Fraction(0)).percentage_status == "zero_baseline"
    assert metric_change("revenue", Fraction(4), None).absolute_change is None
    assert metric_change("gross_profit", Fraction(-2), Fraction(-4)).percentage_change == Decimal("50.0000")


@pytest.mark.parametrize("end", ["2024-12-31", "2025-02-30", "2040-01-01"])
def test_invalid_date_ranges(end):
    with pytest.raises(ValueError):
        period("2025-01-01", end)


def observation(day, value, complete=True):
    when = date(2025, 1, day)
    return Observation(period(when, when), "covered", complete, Fraction(value))


def test_robust_baseline_uses_only_prior_complete_buckets():
    history = [observation(i, value) for i, value in enumerate([100, 102, 99, 101, 100], start=1)]
    history.append(observation(6, 1000, complete=False))
    options = TrendOptions(lookback=6, min_history=5)
    point = trend_point(observation(7, 160), history, options)
    assert point.is_anomaly and point.baseline_count == 5
    assert point.expected == Decimal("100.00") and point.deviation == Decimal("60.00")
    assert point.baseline_period.end_date == date(2025, 1, 5)
    assert point.modified_z_score == Decimal("40.4694")


def test_zero_dispersion_and_insufficient_history_are_explicit():
    options = TrendOptions(min_history=3)
    history = [observation(i, 10) for i in range(1, 4)]
    outlier = observation(4, 50)
    flat = trend_point(outlier, history, options)
    assert flat.status == "zero_dispersion" and flat.modified_z_score is None and not flat.is_anomaly
    assert flat.expected == Decimal("10.00") and flat.deviation == Decimal("40.00")
    assert trend_point(outlier, history[:2], options).status == "insufficient_history"
