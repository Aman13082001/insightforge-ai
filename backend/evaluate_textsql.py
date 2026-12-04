"""Evaluate Groq-generated SQL against independent PostgreSQL reference statements."""
import argparse
import json
import logging
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from time import perf_counter

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.agent.config import AgentSettings
from app.agent.evaluation import EvaluationQuota
from app.main import create_app


@dataclass(frozen=True)
class Case:
    question: str
    reference: str
    ordered: bool = False


# This expression uses base tables and computes the line formulas independently of retail_sales.
BASE = """WITH details AS (
  SELECT o.order_date AS day, o.order_id, c.customer_id, c.region, c.segment,
         p.sku, p.category, p.product_id, i.quantity AS qty, i.unit_price AS price,
         i.discount_rate AS discount, i.quantity * i.unit_cost AS cost,
         ROUND(i.quantity * i.unit_price * (1::numeric - i.discount_rate), 2) AS sales
  FROM orders o JOIN order_items i ON o.order_id = i.order_id
  JOIN customers c ON c.customer_id = o.customer_id JOIN products p ON i.product_id = p.product_id
  WHERE o.status = 'completed'
)"""
Y25 = "day >= '2025-01-01'::date AND day < '2026-01-01'::date"
Q4 = "day >= '2025-10-01'::date AND day < '2026-01-01'::date"
Q2 = "day >= '2025-04-01'::date AND day < '2025-07-01'::date"
Q3 = "day >= '2025-07-01'::date AND day < '2025-10-01'::date"

DEVELOPMENT = (
    Case("What was total revenue from weekend orders in 2025?", f"SELECT SUM(sales) FROM details WHERE {Y25} AND EXTRACT(DOW FROM day) IN (0,6)"),
    Case("How many distinct completed orders were placed on Mondays in Q4 2025?", f"SELECT COUNT(DISTINCT order_id) FROM details WHERE {Q4} AND EXTRACT(DOW FROM day)=1"),
    Case("Which region and category combination had the highest revenue in Q3 2025? Return region, category and revenue.",
         f"SELECT region,category,SUM(sales) AS revenue FROM details WHERE {Q3} GROUP BY region,category ORDER BY revenue DESC LIMIT 1"),
    Case("In 2025 how many completed orders had total revenue of at least $500?", f""", totals AS (
           SELECT SUM(sales) AS amount FROM details WHERE {Y25} GROUP BY order_id)
           SELECT COUNT(*) FROM totals WHERE amount >= 500"""),
    Case("How many repeat purchasing customers placed at least three distinct completed orders in 2025?",
         f""", frequent AS (SELECT COUNT(DISTINCT order_id) AS count FROM details WHERE {Y25} GROUP BY customer_id)
           SELECT COUNT(*) FROM frequent WHERE count >= 3"""),
    Case("Return just the distinct categories purchased in the West region during Q2 2025.", f"SELECT DISTINCT category FROM details WHERE {Q2} AND region='West'"),
    Case("What percentage of all Q4 2025 revenue came from West? Round the percentage to two decimal places.",
         f"SELECT ROUND(100*SUM(sales) FILTER (WHERE region='West')/SUM(sales),2) FROM details WHERE {Q4}"),
    Case("Return revenue and gross profit, in that order, for West order lines with discounts of at least 20% in 2025.",
         f"SELECT SUM(sales),SUM(sales-cost) FROM details WHERE {Y25} AND region='West' AND discount>=0.20"),
    Case("For February 2025 return category, gross profit and units sold for each category.",
         "SELECT category,SUM(sales-cost),SUM(qty) FROM details WHERE day BETWEEN '2025-02-01' AND '2025-02-28' GROUP BY category"),
    Case("What was the realized selling price per unit for Electronics in 2025? Round revenue divided by units to cents.",
         f"SELECT ROUND(SUM(sales)/SUM(qty),2) FROM details WHERE {Y25} AND category='Electronics'"),
    Case("Which three SKUs sold the most units in 2025? Return SKU followed by units, largest first and breaking ties by SKU ascending.",
         f"SELECT sku,SUM(qty) AS units FROM details WHERE {Y25} GROUP BY sku ORDER BY units DESC,sku LIMIT 3", True),
    Case("Show monthly revenue from the Consumer segment in 2025. Return each month as its start date, then revenue, in calendar order.",
         f"SELECT DATE_TRUNC('month',day)::date,SUM(sales) FROM details WHERE {Y25} AND segment='Consumer' GROUP BY 1 ORDER BY 1", True),
    Case("How many distinct customers had at least one completed order in January 2025 and at least one in December 2025?",
         """, both_months AS (SELECT COUNT(*) FILTER (WHERE day BETWEEN '2025-01-01' AND '2025-01-31') AS jan,
              COUNT(*) FILTER (WHERE day BETWEEN '2025-12-01' AND '2025-12-31') AS dec FROM details GROUP BY customer_id)
              SELECT COUNT(*) FROM both_months WHERE jan>0 AND dec>0"""),
    Case("For each category in Q4 2025 give the category, distinct completed order count and distinct purchasing customer count.",
         f"SELECT category,COUNT(DISTINCT order_id),COUNT(DISTINCT customer_id) FROM details WHERE {Q4} GROUP BY category"),
    Case("What was the discrete median quantity per completed order line in Q1 2025? Return the median only.",
         "SELECT PERCENTILE_DISC(0.5) WITHIN GROUP (ORDER BY qty) FROM details WHERE day BETWEEN '2025-01-01' AND '2025-03-31'"),
    Case("What was the overall gross profit margin as a percentage during 2024? Round to two decimal places.",
         "SELECT ROUND(100*SUM(sales-cost)/SUM(sales),2) FROM details WHERE day BETWEEN '2024-01-01' AND '2024-12-31'"),
)

HOLDOUT = (
    Case("In 2025, what was the unit-weighted discount percentage on weekend order lines? Round the percentage to four decimals.",
         f"SELECT ROUND(100*SUM(discount*qty)/SUM(qty),4) FROM details WHERE {Y25} AND EXTRACT(DOW FROM day) IN (0,6)"),
    Case("Which customer segment and region combination had the highest gross profit in 2025? Return segment, region, then gross profit.",
         f"SELECT segment,region,SUM(sales-cost) AS profit FROM details WHERE {Y25} GROUP BY segment,region ORDER BY profit DESC LIMIT 1"),
    Case("How many Q2 2025 completed orders contained exactly one distinct product?",
         f""", single_product AS (SELECT COUNT(DISTINCT product_id) AS products FROM details WHERE {Q2} GROUP BY order_id)
           SELECT COUNT(*) FROM single_product WHERE products=1"""),
    Case("For 2025 West sales, report category and each category's share of total West revenue as a percentage rounded to two decimal places.",
         f""", by_category AS (SELECT category,SUM(sales) AS sales FROM details WHERE {Y25} AND region='West' GROUP BY category)
           SELECT category,ROUND(100*sales/SUM(sales) OVER (),2) FROM by_category"""),
    Case("What was total cost for completed 2025 order lines with quantity of at least 4 and unit price of at least $100?",
         f"SELECT SUM(cost) FROM details WHERE {Y25} AND qty>=4 AND price>=100"),
    Case("Return the top five month and region combinations by total revenue in 2025. Return the month start date, region and revenue, ordered by descending revenue.",
         f"SELECT DATE_TRUNC('month',day)::date,region,SUM(sales) AS revenue FROM details WHERE {Y25} GROUP BY 1,2 ORDER BY revenue DESC LIMIT 5", True),
    Case("In 2025, what was average revenue per order among customers who placed at least two distinct orders that year? Round to cents.",
         f""", eligible AS (SELECT COUNT(DISTINCT order_id) AS orders,SUM(sales) AS sales FROM details WHERE {Y25}
           GROUP BY customer_id HAVING COUNT(DISTINCT order_id)>=2) SELECT ROUND(SUM(sales)/SUM(orders),2) FROM eligible"""),
    Case("Return completed orders in the first half and second half of 2025 as two separate counts in one row, first half first.",
         f"SELECT COUNT(DISTINCT order_id) FILTER (WHERE day<'2025-07-01'),COUNT(DISTINCT order_id) FILTER (WHERE day>='2025-07-01') FROM details WHERE {Y25}"),
)


def normalize(cell):
    if cell is None:
        return None
    value = str(cell)
    try:
        return Decimal(value)
    except InvalidOperation:
        return value


def scored_rows(rows):
    return [tuple(normalize(value) for value in row) for row in rows]


def metrics_match(answer, result):
    evidence = next((record for record in answer.get("evidence", []) if record["id"] == result["evidence_id"]), None)
    if not evidence or not evidence.get("query_provenance") or not answer.get("limitations"):
        return False
    if answer.get("semantic_verification"):
        for index, row in enumerate(result["rows"], start=1):
            for value, column in zip(row, result["columns"], strict=True):
                if value is not None and column["unit"] is not None:
                    proven = evidence["numerical_evidence"].get(f"row_{index}_{column['name']}")
                    if proven is None or normalize(proven) != normalize(value):
                        return False
    for metric in answer.get("metrics", []):
        numeric = evidence["numerical_evidence"].get(metric["key"])
        if metric["evidence_id"] != evidence["id"] or numeric is None or normalize(numeric) != normalize(metric["value"]):
            return False
    for chart in answer.get("charts", []):
        if chart["evidence_id"] != evidence["id"] or any(
                not any(point["label"] in row and point["value"] in row for row in result["rows"]) for point in chart["points"]):
            return False
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("development", "holdout", "all", "fresh", "phase7"), default="all")
    parser.add_argument("--start", type=int, default=1)
    parser.add_argument("--limit", type=int, default=24)
    parser.add_argument("--indices", nargs="+", type=int, help="Replay selected question numbers after evaluation.")
    args = parser.parse_args()
    config = AgentSettings(provider="groq", sql_enabled=True, timeout_seconds=90, provider_timeout_seconds=80, requests_per_minute=30)
    app = create_app(agent_settings=config)
    runtime = app.state.ai
    if not runtime.status.text_to_sql:
        parser.error("Configure Groq and its dedicated PostgreSQL reader before evaluating.")
    quota = EvaluationQuota(7500)
    runtime.cloud.client.event_hooks["request"].append(quota.before_request)
    runtime.cloud.client.event_hooks["response"].append(quota.after_response)
    chosen = [('development', case) for case in DEVELOPMENT] + [('holdout', case) for case in HOLDOUT]
    if args.split in {"fresh", "phase7"}:
        from textsql_holdout import HOLDOUT as FRESH
        if args.split == "fresh":
            chosen = []
        chosen.extend(('fresh', case) for case in FRESH)
    cases = [(index, split, case) for index, (split, case) in enumerate(chosen, start=1)
             if args.start <= index <= args.limit and (not args.indices or index in args.indices)]
    with TestClient(app) as client:
        logging.getLogger("httpx2").setLevel(logging.WARNING)
        with app.state.analytics_engine.begin() as connection:
            connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
            expected = {index: scored_rows(connection.execute(text(BASE + "\n" + case.reference)).all())
                        for index, split, case in cases if args.split in {"all", "phase7", split}}
        for index, split, case in cases:
            if index not in expected:
                continue
            client.portal.call(quota.room_for, 2850)
            quota.http_statuses.clear()
            quota.wait_seconds = 0
            started = perf_counter()
            response = client.post("/api/v1/ai/chat", json={"question": case.question, "query_mode": "sql"})
            elapsed = round((perf_counter() - started) * 1000)
            raw = response.json()
            reply = raw if response.is_success else raw.get("detail", {})
            if not isinstance(reply, dict):
                reply = {"code": f"http_{response.status_code}"}
            result = reply.get("sql_result")
            actual = scored_rows(result["rows"]) if result else []
            same = actual == expected[index] if case.ordered else Counter(actual) == Counter(expected[index])
            sql_match = bool(result and same and not result["truncated"])
            row = {"index": index, "split": split, "question": case.question, "model": config.model,
                   "status": reply.get("kind", reply.get("code")), "http_status": response.status_code,
                   "provider_http": quota.http_statuses, "latency_ms": elapsed,
                   "quota_wait_ms": round(quota.wait_seconds * 1000), "usage": reply.get("usage"),
                   "executed": bool(result), "expected_rows": expected[index], "execution_match": sql_match,
                   "answer_correct": bool(sql_match and metrics_match(reply, result)),
                   "unsupported_claims": bool(result and (not sql_match or not metrics_match(reply, result))),
                   "semantic_verification": reply.get('semantic_verification')}
            if result:
                row.update(result_rows=actual, execution_ms=result["execution_ms"], chart_count=len(reply["charts"]),
                           sql=reply["evidence"][0]["query_provenance"][0]["sql"])
            print(json.dumps(row, ensure_ascii=True, default=str), flush=True)


if __name__ == "__main__":
    main()
