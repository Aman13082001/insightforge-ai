from dataclasses import dataclass
from datetime import date

from sqlalchemy import Connection, text

from app.analytics.calculations import Aggregate
from app.analytics.schemas import AnalyticsOptions, ComparisonPeriods, Coverage, DateRange, Filters, Grain, Metric, QueryProvenance

GROUPS = {
    "region": ("region", "region"),
    "product": ("product_id", "sku"),
    "category": ("category", "category"),
    "segment": ("segment", "segment"),
    "day": ("order_date", "order_date"),
    "week": ("date_trunc('week', order_date::timestamp)::date",) * 2,
    "month": ("date_trunc('month', order_date::timestamp)::date",) * 2,
}
FILTER_COLUMNS = ("region", "category", "segment", "product_id")
AGGREGATES = {
    "revenue": "COALESCE(SUM(revenue), 0)",
    "total_cost": "COALESCE(SUM(cost), 0)",
    "list_value": "COALESCE(SUM(quantity * unit_price), 0)",
    "discount_units": "COALESCE(SUM(quantity * discount_rate), 0)",
    "completed_order_count": "COUNT(DISTINCT order_id)",
    "units_sold": "COALESCE(SUM(quantity), 0)",
    "unique_purchasing_customers": "COUNT(DISTINCT customer_id)",
}
DERIVED_FIELDS = {
    "gross_profit": {"revenue", "total_cost"},
    "gross_profit_margin": {"revenue", "total_cost"},
    "average_order_value": {"revenue", "completed_order_count"},
    "weighted_average_selling_price": {"revenue", "units_sold"},
    "weighted_average_discount": {"discount_units", "units_sold"},
}


def metric_fields(metric: Metric) -> set[str]:
    return DERIVED_FIELDS.get(metric, {metric})


def aggregate_sql(fields) -> str:
    return ",\n       ".join(f"{expression} AS {field}" for field, expression in AGGREGATES.items() if field in fields)


def as_aggregate(row) -> Aggregate:
    return Aggregate(**{name: row[name] for name in AGGREGATES if name in row and row[name] is not None})


@dataclass(frozen=True)
class SourceCoverage:
    first_order_date: date | None
    last_order_date: date | None

    def for_period(self, period: DateRange) -> Coverage:
        first, last = self.first_order_date, self.last_order_date
        if first is None or last is None:
            return "no_source_data"
        if period.end_date < first or period.start_date > last:
            return "outside"
        return "covered" if first <= period.start_date and period.end_date <= last else "partial"


@dataclass(frozen=True)
class Group:
    label: str | date
    aggregate: Aggregate


@dataclass(frozen=True)
class CatalogProduct:
    product_id: int
    sku: str
    available_from: date
    discontinued_on: date | None


def source_coverage(connection: Connection) -> tuple[SourceCoverage, QueryProvenance]:
    sql = "SELECT MIN(order_date) AS first_order_date, MAX(order_date) AS last_order_date FROM orders"
    bounds = SourceCoverage(*connection.execute(text(sql)).one())
    return bounds, QueryProvenance(source="orders", sql=sql, parameters={})


OPTIONS_SQL = """SELECT
        ARRAY(SELECT DISTINCT region FROM customers ORDER BY region LIMIT 200) AS regions,
        ARRAY(SELECT DISTINCT category FROM products ORDER BY category LIMIT 200) AS categories,
        ARRAY(SELECT DISTINCT segment FROM customers ORDER BY segment LIMIT 200) AS segments
    """


def analytics_options(connection: Connection, coverage: SourceCoverage) -> AnalyticsOptions:
    row = connection.execute(text(OPTIONS_SQL)).mappings().one()
    return AnalyticsOptions(first_order_date=coverage.first_order_date, last_order_date=coverage.last_order_date, **row)


def recorded_buckets(connection: Connection, period: DateRange, grain: Grain) -> tuple[set[date], QueryProvenance]:
    bucket, _ = GROUPS[grain]
    sql = f"SELECT DISTINCT {bucket} FROM orders WHERE order_date BETWEEN :start_date AND :end_date"
    parameters = period.model_dump()
    return set(connection.execute(text(sql), parameters).scalars()), QueryProvenance(
        source="orders", sql=sql, parameters=parameters,
    )


def sales_query(
    connection: Connection, period: DateRange, filters: Filters, group: str | None = None, metric: Metric | None = None,
) -> tuple[dict[str | int | date | None, Group], QueryProvenance]:
    params = period.model_dump() | filters.model_dump(exclude_none=True)
    where = ["order_date BETWEEN :start_date AND :end_date"]
    where.extend(f"{column} = :{column}" for column in FILTER_COLUMNS if column in params)
    aggregates = aggregate_sql(metric_fields(metric) if metric is not None else AGGREGATES)
    if group is None:
        sql = f"SELECT {aggregates}\nFROM retail_sales\nWHERE " + " AND ".join(where)
    else:
        key, label = GROUPS[group]
        sql = (
            f"SELECT {key} AS group_key, {label} AS group_label, {aggregates}\n"
            f"FROM retail_sales\nWHERE {' AND '.join(where)}\nGROUP BY 1, 2 ORDER BY 1, 2"
        )
    groups = {}
    for row in connection.execute(text(sql), params).mappings():
        key = row.get("group_key")
        group_label = row.get("group_label", "All sales")
        groups[key] = Group(group_label, as_aggregate(row))
    return groups, QueryProvenance(source="retail_sales", sql=sql, parameters=params)


def investigation_sales(connection: Connection, periods: ComparisonPeriods, filters: Filters,
                        metric: Metric, monthly_metric: Metric | None):
    params = {f"{label}_{key}": value for label in ("previous", "current")
              for key, value in getattr(periods, label).model_dump().items()}
    params.update(filters.model_dump(exclude_none=True))
    conditions = [f"s.{column} = :{column}" for column in FILTER_COLUMNS if column in params]
    where = "WHERE " + " AND ".join(conditions) if conditions else ""
    dimensions = ("region", "product_id", "category", "segment", "month")
    grouping_sets = ", ".join(f"(period_id, {column})" for column in dimensions)
    groups = {"product_id": "product", **{dim: dim for dim in dimensions if dim != "product_id"}}
    group_name = " ".join(f"WHEN GROUPING({column}) = 0 THEN '{name}'" for column, name in groups.items())
    fields = {"revenue", "total_cost", "list_value", "units_sold"} | metric_fields(metric)
    if monthly_metric is not None:
        fields |= metric_fields(monthly_metric)
    totals_projection = aggregate_sql(AGGREGATES)
    grouped_projection = aggregate_sql(fields)
    grouped_columns = ", ".join(field if field in fields else f"NULL::numeric AS {field}" for field in AGGREGATES)
    sql = f"""WITH periods(period_id, first_date, last_date) AS (
    VALUES (0, CAST(:previous_start_date AS date), CAST(:previous_end_date AS date)),
           (1, CAST(:current_start_date AS date), CAST(:current_end_date AS date))
), sales AS MATERIALIZED (
    SELECT p.period_id, s.region, s.category, s.segment, s.product_id, s.sku,
           date_trunc('month', s.order_date::timestamp)::date AS month,
           s.revenue, s.cost, s.quantity, s.unit_price, s.discount_rate, s.order_id, s.customer_id
    FROM retail_sales AS s JOIN periods AS p ON s.order_date BETWEEN p.first_date AND p.last_date
    {where}
), grouped AS (
    SELECT period_id, CASE {group_name} END AS dimension,
           region, product_id, MAX(sku) AS sku, category, segment, month,
           {grouped_projection}
    FROM sales GROUP BY GROUPING SETS ({grouping_sets})
)
SELECT period_id, 'total' AS dimension, NULL::text AS region, NULL::integer AS product_id, NULL::text AS sku,
       NULL::text AS category, NULL::text AS segment, NULL::date AS month,
       {totals_projection}
FROM sales GROUP BY period_id
UNION ALL
SELECT period_id, dimension, region, product_id, sku, category, segment, month, {grouped_columns}
FROM grouped"""
    results = [{"total": {None: Group("All sales", Aggregate())}, **{name: {} for name in groups.values()}}
               for _ in range(2)]
    # Bound the larger sort allowance to the transaction that performs the grouped scan.
    connection.execute(text("SET LOCAL work_mem = '16MB'"))
    for row in connection.execute(text(sql), params).mappings():
        dimension = row["dimension"]
        key = row["product_id"] if dimension == "product" else row.get(dimension)
        label = row["sku"] if dimension == "product" else key
        results[row["period_id"]][dimension][key] = Group(label or "All sales", as_aggregate(row))
    return results[0], results[1], QueryProvenance(source="retail_sales", sql=sql, parameters=params)


def product_catalog(
    connection: Connection, filters: Filters, first: date, last: date,
) -> tuple[dict[int, CatalogProduct], QueryProvenance]:
    params = {"first_date": first, "last_date": last}
    for column in ("category", "product_id"):
        if (value := getattr(filters, column)) is not None:
            params[column] = value
    where = ["available_from <= :last_date", "(discontinued_on IS NULL OR discontinued_on >= :first_date)"]
    where.extend(f"{column} = :{column}" for column in ("category", "product_id") if column in params)
    sql = (
        "SELECT product_id, sku, available_from, discontinued_on FROM products\n"
        f"WHERE {' AND '.join(where)}\nORDER BY product_id"
    )
    catalog = {row.product_id: CatalogProduct(*row) for row in connection.execute(text(sql), params)}
    return catalog, QueryProvenance(source="products", sql=sql, parameters=params)
