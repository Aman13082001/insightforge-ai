import json
import os
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app

pytestmark = pytest.mark.skipif(
    os.getenv("RETAIL_RUN_SCENARIO_TESTS") != "1", reason="requires the default Phase 2 dataset and private ground truth",
)
BASE = "/api/v1/analytics"
Y2025 = {"start_date": "2025-01-01", "end_date": "2025-12-31"}
Y2024 = {"start_date": "2024-01-01", "end_date": "2024-12-31"}
Q4_2025 = Y2025 | {"start_date": "2025-10-01"}
Q4_2024 = Y2024 | {"start_date": "2024-10-01"}
Q2_2024 = {"start_date": "2024-04-01", "end_date": "2024-06-30"}
Q3_2024 = {"start_date": "2024-07-01", "end_date": "2024-09-30"}


def test_blind_calendar_probes_find_the_five_planted_scenarios():
    with TestClient(create_app()) as client:
        def get(path, params):
            response = client.get(f"{BASE}/{path}", params=params)
            response.raise_for_status()
            return response.json()

        def breakdown(dimension, metric, current, previous, limit=25):
            return get("breakdown", current | {
                "dimension": dimension, "metric": metric, "limit": limit,
                "previous_start_date": previous["start_date"], "previous_end_date": previous["end_date"],
            })

        def investigate(current, previous, **options):
            response = client.post(f"{BASE}/investigate", json={"current": current, "previous": previous} | options)
            response.raise_for_status()
            return response.json()

        region_revenue = breakdown("region", "revenue", Q4_2025, Q4_2024)
        region_profit = breakdown("region", "gross_profit", Q4_2025, Q4_2024)
        falling_region = region_revenue["negative_contributors"][0]
        profit_losers = {row["key"]: row for row in region_profit["negative_contributors"]}
        growing_region = next(row for row in region_revenue["positive_contributors"] if row["key"] in profit_losers)
        regional_investigation = investigate(Q4_2025, Q4_2024, filters={"region": growing_region["key"]})

        category_sales = get("breakdown", Y2025 | {"dimension": "category"})
        category_spikes = []
        for group in category_sales["positive_contributors"]:
            category = group["key"]
            trend = get("trends", Y2025 | {"metric": "weighted_average_discount", "category": category})
            category_spikes.extend((Decimal(flag["numerical_evidence"]["modified_z_score"]), category, flag)
                                   for flag in trend["anomalies"] if Decimal(flag["numerical_evidence"]["deviation"]) > 0)
        score, discount_category, spike = max(category_spikes, key=lambda result: result[0])
        month = spike["periods"]["current"]
        reference = {key: value.replace("2025-", "2024-", 1) for key, value in month.items()}
        discount_investigation = investigate(month, reference, filters={"category": discount_category})

        improving = breakdown("product", "units_sold", Q3_2024, Q2_2024)["positive_contributors"]
        declining = breakdown("product", "units_sold", Q4_2024, Q3_2024)["negative_contributors"]
        demand_candidates = {row["current_label"] for row in improving} & {row["previous_label"] for row in declining}

        yearly = investigate(Y2025, Y2024, limit=100)
        lifecycle = yearly["catalog_events"]
        launches = {event["sku"] for event in lifecycle["events"] if event["kind"] == "launch" and event["in_current"]}
        retirements = {event["sku"] for event in lifecycle["events"] if event["kind"] == "discontinuation" and event["in_current"]}

    # The private file is opened only after all requests and candidate discovery.
    metadata_path = Path(__file__).resolve().parents[2] / ".retail-private" / "scenario-metadata.json"
    truth = json.loads(metadata_path.read_text(encoding="utf-8"))
    configs, targets = truth["config"]["scenarios"], truth["scenario_targets"]
    assert falling_region["key"] == configs["regional_decline"]["region"]
    assert growing_region["key"] == configs["growth_with_profit_decline"]["region"]
    assert Decimal(regional_investigation["decomposition"]["profit"]["unit_cost_effect"]) < 0
    assert discount_category == configs["discount_decline"]["category"]
    assert targets["discount_decline"]["start"] <= month["start_date"] < targets["discount_decline"]["end_exclusive"]
    assert Decimal(discount_investigation["decomposition"]["gross_profit_change"]) < 0
    assert Decimal(discount_investigation["decomposition"]["selling_price_detail"]["discount_effect"]) < 0
    true_demand_skus = set(targets["demand_fluctuation"]["skus"])
    demand_hits = len(demand_candidates & true_demand_skus)
    assert demand_hits >= len(true_demand_skus) * 3 // 4
    assert launches == set(targets["product_lifecycle"]["launches"])
    assert retirements == set(targets["product_lifecycle"]["discontinuations"])

    bridge = yearly["decomposition"]
    assert sum(map(Decimal, bridge["revenue"].values())) == Decimal(bridge["revenue_change"])
    assert sum(map(Decimal, bridge["profit"].values())) == Decimal(bridge["gross_profit_change"])
    assert sum(map(Decimal, bridge["selling_price_detail"].values())) == Decimal(bridge["profit"]["selling_price_effect"])
    print(json.dumps({
        "declining_region": falling_region["key"], "regional_revenue_change_pct": falling_region["change"]["percentage_change"],
        "growing_region": growing_region["key"], "growth_revenue_change_pct": growing_region["change"]["percentage_change"],
        "growth_profit_change_pct": profit_losers[growing_region["key"]]["change"]["percentage_change"],
        "growth_unit_cost_effect": regional_investigation["decomposition"]["profit"]["unit_cost_effect"],
        "discount_category": discount_category, "discount_spike_month": month["start_date"], "discount_z_score": str(score),
        "discount_observed": spike["numerical_evidence"]["observed"], "discount_expected": spike["numerical_evidence"]["expected"],
        "discount_effect": discount_investigation["decomposition"]["selling_price_detail"]["discount_effect"],
        "demand_hits": demand_hits, "demand_target_count": len(true_demand_skus), "demand_candidates": len(demand_candidates),
        "launches": len(launches), "retirements": len(retirements),
        "yearly_revenue_change": bridge["revenue_change"], "yearly_gp_change": bridge["gross_profit_change"],
        "yearly_revenue_residual": bridge["revenue"]["rounding_residual"],
        "yearly_profit_residual": bridge["profit"]["rounding_residual"],
        "yearly_price_residual": bridge["selling_price_detail"]["rounding_residual"],
    }, sort_keys=True))
