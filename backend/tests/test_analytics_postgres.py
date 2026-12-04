import os
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.main import create_app
from test_retail_postgres import retail_db  # Reuse the migrated, isolated PostgreSQL schema fixture.

pytestmark = pytest.mark.skipif(os.getenv("RETAIL_RUN_DB_TESTS") != "1", reason="requires opt-in PostgreSQL DDL")
BASE = "/api/v1/analytics"
FEB = dict(start_date="2025-02-01", end_date="2025-02-28")
MAR = dict(start_date="2025-03-01", end_date="2025-03-31")


@pytest.fixture
def client(retail_db):
    engine, _ = retail_db
    with engine.begin() as connection:
        connection.execute(text("""
            INSERT INTO customers VALUES
                (1, 'One', 'one@example.test', 'East', 'Consumer', '2024-01-01'),
                (2, 'Two', 'two@example.test', 'West', 'Enterprise', '2024-01-01');
            INSERT INTO products VALUES
                (1, 'SHARED', 'Shared', 'Tools', 1.01, 0.60, '2024-01-01', NULL),
                (2, 'NEW', 'New', 'Tools', 3.00, 1.00, '2025-03-01', NULL),
                (3, 'RETIRED', 'Retired', 'Tools', 5.00, 2.00, '2024-01-01', '2025-03-01'),
                (4, 'PREVIOUS', 'Previous only', 'Tools', 8.00, 3.00, '2024-01-01', NULL),
                (5, 'CURRENT', 'Current only', 'Tools', 2.00, 3.00, '2024-01-01', NULL),
                (6, 'FREE', 'Free sale', 'O''Brien', 10.00, 5.00, '2024-01-01', NULL);
            INSERT INTO orders VALUES
                (1, 1, '2025-02-01', 'completed'), (2, 1, '2025-03-01', 'completed'),
                (3, 2, '2025-03-10', 'completed'), (4, 1, '2025-04-01', 'cancelled'),
                (5, 1, '2024-01-01', 'cancelled'), (6, 2, '2025-12-31', 'cancelled'),
                (7, 1, '2024-10-01', 'cancelled'), (8, 2, '2024-11-01', 'cancelled'),
                (9, 1, '2025-01-01', 'cancelled');
            INSERT INTO order_items VALUES
                (1, 1, 1, 3, 1.01, 0.5000, 0.60), (1, 2, 3, 1, 5.00, 0, 2.00), (1, 3, 4, 1, 8.00, 0, 3.00),
                (2, 1, 1, 4, 0.99, 0.1000, 0.45), (2, 2, 2, 2, 3.00, 0, 1.00), (2, 3, 5, 1, 2.00, 0, 3.00),
                (3, 1, 6, 2, 10.00, 1.0000, 5.00), (4, 1, 1, 1000, 50.00, 0, 10.00),
                (5, 1, 1, 1, 1.01, 0, 0.60), (6, 1, 6, 1, 10.00, 0, 5.00),
                (7, 1, 1, 1, 1.01, 0, 0.60), (8, 1, 6, 1, 10.00, 0, 5.00), (9, 1, 1, 1, 1.01, 0, 0.60);
        """))
    app = create_app()
    app.state.analytics_engine = engine
    with TestClient(app) as test_client:
        yield test_client


def get_json(response):
    assert response.status_code == 200, response.text
    return response.json()


def assert_evidence(data):
    assert data["metric_name"] and data["numerical_evidence"] and data["periods"]["current"]
    assert "applied_filters" in data and data["calculation_method"] and data["limitations"]
    assert all(query["source"] and query["sql"] for query in data["query_provenance"])


def test_kpis_filter_bindings_and_cancelled_orders(client):
    results = get_json(client.get(f"{BASE}/kpis", params=MAR))
    assert results["metrics"] == {
        "revenue": "11.56", "total_cost": "16.80", "gross_profit": "-5.24",
        "gross_profit_margin": "-0.453287", "average_order_value": "5.78", "completed_order_count": 2,
        "units_sold": 9, "unique_purchasing_customers": 2, "weighted_average_selling_price": "1.28",
        "weighted_average_discount": "0.266667",
    }
    assert_evidence(results["evidence"])
    free = get_json(client.get(f"{BASE}/kpis", params=MAR | {"category": "O'Brien"}))
    assert free["metrics"]["revenue"] == "0.00" and free["metrics"]["units_sold"] == 2
    assert free["metrics"]["gross_profit_margin"] is None and free["metrics"]["gross_profit"] == "-10.00"
    provenance = free["evidence"]["query_provenance"][0]
    assert ":category" in provenance["sql"] and provenance["parameters"]["category"] == "O'Brien"

    april = get_json(client.get(f"{BASE}/kpis", params=dict(start_date="2025-04-01", end_date="2025-04-30")))
    assert april["coverage"] == "covered" and not april["matching_sales"]
    assert april["metrics"]["revenue"] == "0.00" and april["metrics"]["completed_order_count"] == 0
    assert april["metrics"]["average_order_value"] is None


def test_comparison_missing_partial_overlap_unequal_and_invalid(client):
    result = get_json(client.post(f"{BASE}/compare", json={"current": MAR, "previous": FEB}))
    assert not result["equal_period_lengths"] and result["overlap_days"] == 0
    assert result["current"]["days"] == 31 and result["previous"]["days"] == 28
    assert result["changes"]["revenue"]["absolute_change"] == "-2.96"
    assert any("lengths differ" in item for item in result["evidence"]["limitations"])
    missing = dict(start_date="2023-01-01", end_date="2023-12-31")
    comparison = get_json(client.post(f"{BASE}/compare", json={"current": MAR, "previous": missing}))
    assert comparison["previous"]["coverage"] == "outside"
    assert comparison["previous"]["metrics"]["revenue"] is None
    assert comparison["changes"]["revenue"]["percentage_status"] == "missing_or_undefined"
    partial = missing | {"end_date": "2025-03-01"}
    comparison = get_json(client.post(f"{BASE}/compare", json={"current": MAR, "previous": partial}))
    assert comparison["previous"]["coverage"] == "partial" and comparison["overlap_days"] == 1
    free = get_json(client.post(f"{BASE}/compare", json={"current": MAR, "previous": FEB,
                                                         "filters": {"product_id": 2}}))
    assert free["changes"]["revenue"] == {"absolute_change": "6.00", "percentage_change": None,
                                           "percentage_status": "zero_baseline"}
    assert client.post(f"{BASE}/compare", json={"current": MAR}).status_code == 422
    assert client.post(f"{BASE}/compare", json={"current": MAR, "previous": dict(start_date="2025-03-03", end_date="2025-03-01")}).status_code == 422
    assert client.get(f"{BASE}/breakdown", params=MAR | {"dimension": "customer_id"}).status_code == 422
    assert client.get(f"{BASE}/breakdown", params=MAR | {"dimension": "region", "previous_start_date": "2025-02-01"}).status_code == 422


def test_investigation_reconciles_against_kpis_and_reports_lifecycle_and_ranking(client):
    result = get_json(client.post(f"{BASE}/investigate", json={"current": MAR, "previous": FEB, "limit": 20}))
    bridge = result["decomposition"]
    assert Decimal(bridge["revenue_change"]) == Decimal("-2.96")
    assert Decimal(bridge["gross_profit_change"]) == Decimal("-12.96")
    for name, change in (("revenue", "revenue_change"), ("profit", "gross_profit_change")):
        assert sum(map(Decimal, bridge[name].values())) == Decimal(bridge[change])
        assert_evidence(bridge[f"{name}_evidence"])
    assert sum(map(Decimal, bridge["selling_price_detail"].values())) == Decimal(bridge["profit"]["selling_price_effect"])
    assert {row["sku"]: row["status"] for row in bridge["products"]} == {
        "SHARED": "shared", "NEW": "launched", "RETIRED": "discontinued", "PREVIOUS": "previous_only",
        "CURRENT": "current_only", "FREE": "current_only",
    }
    assert result["catalog_events"]["launches_current"] == result["catalog_events"]["discontinuations_current"] == 1
    for dimension in ("region", "product", "category", "segment", "month"):
        assert_evidence(result["breakdowns"][dimension]["evidence"])
    month = result["breakdowns"]["month"]["negative_contributors"][0]
    assert month["previous_label"] == "2025-02-01" and month["current_label"] == "2025-03-01"


def test_trends_boundaries_and_future_prefix_invariance(client):
    beginning = dict(start_date="2024-02-10", end_date="2025-03-31", grain="month", min_history=3)
    earlier = get_json(client.get(f"{BASE}/trends", params=beginning))
    later = get_json(client.get(f"{BASE}/trends", params=beginning | {"end_date": "2025-12-31"}))
    assert earlier["points"] == later["points"][:len(earlier["points"])]
    assert earlier["points"][0]["status"] == "partial_or_missing"
    assert earlier["points"][0]["coverage"] == "no_bucket_orders" and earlier["points"][0]["observed"] is None
    assert earlier["points"][-1]["status"] in {"evaluated", "zero_dispersion"}
    assert earlier["points"][-1]["baseline_period"]["end_date"] < "2025-03-01"
    assert_evidence(earlier["evidence"])
    assert client.get(f"{BASE}/trends", params=beginning | {"grain": "day"}).status_code == 422
