from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.retail.config import GeneratorConfig, Scenarios
from app.retail.finance import Financials, line_financials
from app.retail.generator import generate_dataset, monthly_order_counts
from app.retail.pipeline import dataset_rows, fingerprint


def test_example_matches_builtin_configuration():
    example = Path(__file__).resolve().parents[2] / "retail.example.json"
    assert GeneratorConfig.model_validate_json(example.read_text(encoding="utf-8")) == GeneratorConfig()


def test_seed_reproduces_rows_financials_and_truth():
    config = GeneratorConfig(seed=101, customers=100, products=40, orders=1300)
    first = generate_dataset(config)
    second = generate_dataset(config)
    different = generate_dataset(config.model_copy(update={"seed": 102}))

    assert first == second
    assert first.financial_totals() == second.financial_totals()
    assert fingerprint(dataset_rows(first)) == fingerprint(dataset_rows(second))
    assert fingerprint(dataset_rows(first)) != fingerprint(dataset_rows(different))
    assert len(first.orders) == config.orders
    assert {order.order_date.year for order in first.orders} == {2024, 2025}
    assert len(first.scenario_targets) == 5


def test_calendar_and_catalog_lifecycle():
    config = GeneratorConfig(customers=40, products=40, orders=1000)
    dataset = generate_dataset(config)
    counts = monthly_order_counts(config)
    assert len(counts) == 24
    assert counts[11] > counts[1]
    assert sum(counts) == config.orders
    assert len(dataset.scenario_targets["product_lifecycle"]["launches"]) == 4
    assert len(dataset.scenario_targets["product_lifecycle"]["discontinuations"]) == 3

    products = {product.product_id: product for product in dataset.products}
    orders = {order.order_id: order for order in dataset.orders}
    for item in dataset.order_items:
        product, order = products[item.product_id], orders[item.order_id]
        assert product.available_from <= order.order_date
        assert product.discontinued_on is None or order.order_date < product.discontinued_on


def test_scenarios_can_be_disabled_for_shorter_history():
    scenarios = {name: {"enabled": False} for name in Scenarios.model_fields}
    config = GeneratorConfig.model_validate({
        "customers": 20, "products": 10, "orders": 120, "start_date": "2025-02-01", "months": 2,
        "scenarios": scenarios,
    })
    dataset = generate_dataset(config)
    assert dataset.scenario_targets == {}
    assert config.end_date_exclusive == date(2025, 4, 1)
    assert all(config.start_date <= order.order_date < config.end_date_exclusive for order in dataset.orders)
    assert all(product.discontinued_on is None for product in dataset.products)


def test_invalid_scenario_window_fails_before_generation():
    with pytest.raises(ValueError, match="ends after the configured history"):
        GeneratorConfig(months=12)


def test_exact_line_amounts_round_revenue_once_and_keep_negative_profit():
    assert line_financials(1, Decimal("1.01"), Decimal("0.5000"), Decimal("0.60")) == Financials(
        Decimal("0.51"), Decimal("0.60"), Decimal("-0.09"),
    )
    assert line_financials(3, Decimal("0.99"), Decimal("0.1250"), Decimal("0.31")) == Financials(
        Decimal("2.60"), Decimal("0.93"), Decimal("1.67"),
    )
