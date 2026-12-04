from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import Connection, text

from app.retail.config import GeneratorConfig
from app.retail.finance import Financials

TABLES = ("customers", "products", "orders", "order_items")

CHECKS = {
    "duplicate_keys": """
        SELECT count(*) FROM (
            SELECT 1 FROM customers GROUP BY customer_id HAVING count(*) > 1
            UNION ALL SELECT 1 FROM customers GROUP BY email HAVING count(*) > 1
            UNION ALL SELECT 1 FROM products GROUP BY product_id HAVING count(*) > 1
            UNION ALL SELECT 1 FROM products GROUP BY sku HAVING count(*) > 1
            UNION ALL SELECT 1 FROM orders GROUP BY order_id HAVING count(*) > 1
            UNION ALL SELECT 1 FROM order_items GROUP BY order_id, line_number HAVING count(*) > 1
            UNION ALL SELECT 1 FROM order_items GROUP BY order_id, product_id HAVING count(*) > 1
        ) AS duplicate_groups
    """,
    "missing_required_values": """
        SELECT
            (SELECT count(*) FROM customers WHERE customer_id IS NULL OR joined_on IS NULL OR
                coalesce(btrim(name), '') = '' OR coalesce(btrim(email), '') = '' OR
                coalesce(btrim(region), '') = '' OR coalesce(btrim(segment), '') = '') +
            (SELECT count(*) FROM products WHERE product_id IS NULL OR available_from IS NULL OR
                list_price IS NULL OR standard_cost IS NULL OR coalesce(btrim(sku), '') = '' OR
                coalesce(btrim(name), '') = '' OR coalesce(btrim(category), '') = '') +
            (SELECT count(*) FROM orders WHERE order_id IS NULL OR customer_id IS NULL OR
                order_date IS NULL OR coalesce(btrim(status), '') = '') +
            (SELECT count(*) FROM order_items WHERE order_id IS NULL OR line_number IS NULL OR
                product_id IS NULL OR quantity IS NULL OR unit_price IS NULL OR discount_rate IS NULL OR unit_cost IS NULL)
    """,
    "invalid_prices_or_costs": """
        SELECT
            (SELECT count(*) FROM products WHERE list_price <= 0 OR standard_cost < 0 OR
                list_price = 'NaN'::numeric OR standard_cost = 'NaN'::numeric) +
            (SELECT count(*) FROM order_items WHERE unit_price <= 0 OR unit_cost < 0 OR
                unit_price = 'NaN'::numeric OR unit_cost = 'NaN'::numeric)
    """,
    "invalid_discounts": "SELECT count(*) FROM order_items WHERE discount_rate NOT BETWEEN 0 AND 1",
    "invalid_quantities_or_line_numbers": "SELECT count(*) FROM order_items WHERE quantity <= 0 OR line_number <= 0",
    "invalid_order_statuses": "SELECT count(*) FROM orders WHERE status NOT IN ('completed', 'cancelled')",
    "invalid_dates": """
        SELECT
            (SELECT count(*) FROM customers WHERE NOT isfinite(joined_on) OR joined_on >= :end_date) +
            (SELECT count(*) FROM products WHERE NOT isfinite(available_from) OR available_from >= :end_date OR
                (discontinued_on IS NOT NULL AND (NOT isfinite(discontinued_on) OR discontinued_on <= available_from))) +
            (SELECT count(*) FROM orders AS o JOIN customers AS c USING (customer_id) WHERE
                NOT isfinite(o.order_date) OR o.order_date < :start_date OR o.order_date >= :end_date OR
                o.order_date < c.joined_on) +
            (SELECT count(*) FROM order_items AS i JOIN orders AS o USING (order_id)
                JOIN products AS p USING (product_id) WHERE o.order_date < p.available_from OR
                (p.discontinued_on IS NOT NULL AND o.order_date >= p.discontinued_on))
    """,
    "orphaned_records": """
        SELECT
            (SELECT count(*) FROM orders AS o LEFT JOIN customers AS c USING (customer_id) WHERE c.customer_id IS NULL) +
            (SELECT count(*) FROM order_items AS i LEFT JOIN orders AS o USING (order_id)
                LEFT JOIN products AS p USING (product_id) WHERE o.order_id IS NULL OR p.product_id IS NULL)
    """,
    "orders_without_items": """
        SELECT count(*) FROM orders AS o WHERE NOT EXISTS (SELECT 1 FROM order_items AS i WHERE i.order_id = o.order_id)
    """,
}


@dataclass(frozen=True)
class ValidationReport:
    counts: dict[str, int]
    violations: dict[str, int]
    order_statuses: dict[str, int]
    financials: Financials

    @property
    def valid(self) -> bool:
        return not any(self.violations.values())

    def as_dict(self) -> dict:
        return {
            "valid": self.valid,
            "counts": self.counts,
            "violations": self.violations,
            "order_statuses": self.order_statuses,
            "financials": {name: str(total) for name, total in self.financials._asdict().items()},
        }


def table_counts(connection: Connection) -> dict[str, int]:
    return {table: connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() for table in TABLES}


def validate_database(connection: Connection, config: GeneratorConfig) -> ValidationReport:
    counts = table_counts(connection)
    params = {"start_date": config.start_date, "end_date": config.end_date_exclusive}
    violations = {
        name: connection.execute(text(query), params).scalar_one() for name, query in CHECKS.items()
    }
    violations["unexpected_table_counts"] = sum(
        counts[table] != getattr(config, table) for table in ("customers", "products", "orders")
    )
    order_statuses = dict(connection.execute(text("SELECT status, count(*) FROM orders GROUP BY status")).all())
    totals = connection.execute(text("SELECT sum(revenue), sum(cost), sum(gross_profit) FROM retail_sales")).one()
    financials = Financials(*(total if total is not None else Decimal("0.00") for total in totals))
    return ValidationReport(counts, violations, order_statuses, financials)
