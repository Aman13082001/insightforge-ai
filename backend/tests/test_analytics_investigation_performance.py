import os

import pytest

from test_analytics_postgres import BASE, FEB, MAR, client, get_json, retail_db

pytestmark = pytest.mark.skipif(os.getenv("RETAIL_RUN_DB_TESTS") != "1", reason="requires opt-in PostgreSQL DDL")


@pytest.mark.parametrize("metric", ["completed_order_count", "unique_purchasing_customers", "weighted_average_discount"])
def test_grouped_investigation_preserves_standalone_reads(client, metric):
    periods = {"current": MAR, "previous": FEB}
    request = periods | {"metric": metric, "trend": {"metric": "weighted_average_discount"}}
    investigation = get_json(client.post(f"{BASE}/investigate", json=request))
    comparison = get_json(client.post(f"{BASE}/compare", json=periods))
    for key in ("current", "previous", "changes"):
        assert investigation["comparison"][key] == comparison[key]

    for dimension, grouped in investigation["breakdowns"].items():
        params = MAR | {"dimension": dimension, "metric": metric, "limit": 10,
                        "previous_start_date": FEB["start_date"], "previous_end_date": FEB["end_date"]}
        standalone = get_json(client.get(f"{BASE}/breakdown", params=params))
        assert {k: v for k, v in standalone.items() if k != "evidence"} == {k: v for k, v in grouped.items() if k != "evidence"}

    trends = get_json(client.get(f"{BASE}/trends", params=MAR | {"metric": "weighted_average_discount"}))
    assert investigation["trends"]["points"] == trends["points"]


def test_options_returns_source_coverage_and_sales_filter_choices(client):
    options = get_json(client.get(f"{BASE}/options"))
    assert options == {"first_order_date": "2024-01-01", "last_order_date": "2025-12-31",
                       "regions": ["East", "West"], "categories": ["O'Brien", "Tools"],
                       "segments": ["Consumer", "Enterprise"]}
