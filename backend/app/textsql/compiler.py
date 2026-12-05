"""Compile verified intent using fixed metrics and SQL operators."""

from dataclasses import dataclass

from sqlglot import exp

from app.textsql.intent import Intent

METRICS = {
    'revenue': ('SUM(revenue)', 'usd'),
    'cost': ('SUM(cost)', 'usd'),
    'gross_profit': ('SUM(gross_profit)', 'usd'),
    'units': ('SUM(quantity)', 'count'),
    'orders': ('COUNT(DISTINCT order_id)', 'count'),
    'customers': ('COUNT(DISTINCT customer_id)', 'count'),
    'selling_price': ('SUM(revenue) / NULLIF(SUM(quantity), 0)', 'usd'),
    'order_value': ('SUM(revenue) / NULLIF(COUNT(DISTINCT order_id), 0)', 'usd'),
    'discount_rate': ('SUM(quantity * discount_rate) / NULLIF(SUM(quantity)::numeric, 0)', 'ratio'),
    'discount_pct': ('100 * SUM(quantity * discount_rate) / NULLIF(SUM(quantity)::numeric, 0)', 'percent'),
    'margin_ratio': ('SUM(gross_profit) / NULLIF(SUM(revenue), 0)', 'ratio'),
    'margin_pct': ('100 * SUM(gross_profit) / NULLIF(SUM(revenue), 0)', 'percent'),
    'median_quantity': ('PERCENTILE_DISC(0.5) WITHIN GROUP (ORDER BY quantity)', 'number'),
}
DIMENSION_SQL = {'month': ("DATE_TRUNC('month', order_date)::date", 'month_start'),
                 **{name: (name, name) for name in ('category', 'region', 'segment', 'sku')}}
OP = {'at least': '>=', 'at most': '<=', 'over': '>', 'under': '<', 'exactly': '='}


@dataclass(frozen=True)
class Compiled:
    sql: str
    columns: tuple[str, ...]
    units: tuple[str | None, ...]
    method: str
    cohort_join: bool = False


def literal(value):
    if isinstance(value, str):
        return exp.Literal.string(value).sql(dialect='postgres')
    return str(value)


def date_predicate(period):
    return f"order_date BETWEEN DATE '{period.start_date.isoformat()}' AND DATE '{period.end_date.isoformat()}'"


def where(intent, period=None):
    conditions = [f'{key} = {literal(value)}' for key, value in intent.filters.items()]
    if period:
        conditions.append(date_predicate(period))
    if intent.weekdays:
        conditions.append('EXTRACT(ISODOW FROM order_date) IN (' + ', '.join(map(str, intent.weekdays)) + ')')
    conditions.extend(f'{key} {OP[op]} {value}' for key, op, value in intent.predicates)
    return ' WHERE ' + ' AND '.join(conditions) if conditions else ''


def precision(sql, digits):
    return f'ROUND(CAST({sql} AS NUMERIC), {digits})' if digits is not None else sql


def compile_intent(intent: Intent) -> Compiled:
    selected = [DIMENSION_SQL[key] for key in intent.groups]
    dimensions = tuple(alias for _, alias in selected)
    scope = where(intent, intent.periods[0] if intent.periods else None)
    source = ' FROM public.retail_sales' + scope
    projections = [f'{expression} AS {alias}' for expression, alias in selected]
    grouping = ' GROUP BY ' + ', '.join(dimensions) if dimensions else ''
    if intent.kind == 'overlap':
        ctes = []
        for suffix, period in zip(('a', 'b'), intent.periods, strict=True):
            counts = f', SUM(revenue) AS sales_{suffix}, COUNT(DISTINCT order_id) AS orders_{suffix}' if intent.metrics == ('order_value',) else ', COUNT(*) AS lines'
            # Use distinct auxiliary names across inputs so the join cannot resolve an ambiguous column.
            counts = counts.replace(' AS lines', f' AS lines_{suffix}')
            ctes.append(f'cohort_{suffix} AS (SELECT customer_id{counts} FROM public.retail_sales{where(intent, period)} GROUP BY customer_id)')
        metric = intent.metrics[0]
        expression = '(SUM(sales_a) + SUM(sales_b)) / NULLIF(SUM(orders_a) + SUM(orders_b), 0)' if metric == 'order_value' else 'COUNT(*)'
        sql = ('WITH ' + ', '.join(ctes) + f' SELECT {precision(expression, intent.decimals)} AS {metric}'
               + ' FROM cohort_a JOIN cohort_b USING (customer_id)')
        return Compiled(sql, (metric,), (METRICS[metric][1],),
                        'Aggregate each date window to one row per customer, then join the cohorts by customer ID.', True)
    if intent.kind == 'halves':
        counts = [f'COUNT(DISTINCT order_id) FILTER (WHERE {date_predicate(period)}) AS {alias}'
                  for period, alias in zip(intent.periods, ('first_half_orders', 'second_half_orders'), strict=True)]
        return Compiled('SELECT ' + ', '.join(counts) + ' FROM public.retail_sales' + where(intent),
                        ('first_half_orders', 'second_half_orders'), ('count', 'count'), 'Count distinct orders inside each calendar half.')
    if intent.kind in {'customer_cohort', 'order_cohort'}:
        field, operator, value = intent.threshold
        key = 'customer_id' if intent.kind == 'customer_cohort' else 'order_id'
        qualifying = {'orders': 'COUNT(DISTINCT order_id)', 'products': 'COUNT(DISTINCT product_id)', 'revenue': 'SUM(revenue)'}[field]
        metric = intent.metrics[0]
        columns = qualifying + ' AS qualifying_value'
        if metric == 'order_value':
            columns += ', SUM(revenue) AS cohort_revenue, COUNT(DISTINCT order_id) AS cohort_orders'
            expression = precision('SUM(cohort_revenue) / NULLIF(SUM(cohort_orders), 0)', intent.decimals)
        else:
            expression = 'COUNT(*)'
        sql = (f'WITH qualified AS (SELECT {columns}{source} GROUP BY {key} '
               f'HAVING {qualifying} {OP[operator]} {value}) SELECT {expression} AS {metric} FROM qualified')
        return Compiled(sql, (metric,), (METRICS[metric][1],), 'Apply the threshold at the entity grain before calculating the result.')
    if intent.kind == 'share':
        if intent.subset:
            key, value = intent.subset
            ratio = f'100 * SUM(CASE WHEN {key} = {literal(value)} THEN revenue ELSE 0 END) / NULLIF(SUM(revenue), 0)'
            sql = f'SELECT {precision(ratio, intent.decimals)} AS revenue_pct{source}'
        else:
            ratio = '100 * group_revenue / NULLIF(SUM(group_revenue) OVER (), 0)'
            names = ', '.join(dimensions)
            sql = (f'WITH grouped AS (SELECT {", ".join(projections)}, SUM(revenue) AS group_revenue{source}{grouping}) '
                   f'SELECT {names}, {precision(ratio, intent.decimals)} AS revenue_pct FROM grouped ORDER BY {names}')
        return Compiled(sql, (*dimensions, 'revenue_pct'), (*(None for _ in dimensions), 'percent'),
                        'Divide the subset or group revenue by the entire matching revenue before rounding.')
    if intent.kind == 'distinct':
        return Compiled('SELECT DISTINCT ' + ', '.join(projections) + source + ' ORDER BY ' + ', '.join(dimensions),
                        dimensions, (None,) * len(dimensions), 'List distinct approved dimension values in scope.')
    projections.extend(f'{precision(METRICS[metric][0], intent.decimals if METRICS[metric][1] != "count" else None)} AS {metric}'
                       for metric in intent.metrics)
    order = ''
    if dimensions:
        direction = 'DESC' if intent.descending else 'ASC'
        order = ' ORDER BY ' + (f'{METRICS[intent.rank_by][0]} {direction} NULLS LAST, ' if intent.rank_by else '') + ', '.join(dimensions)
        if intent.rank_by and 'sku' in intent.groups:
            grouping += ', product_id'
    cap = f' LIMIT {intent.top}' if intent.top else ''
    return Compiled('SELECT ' + ', '.join(projections) + source + grouping + order + cap,
                    (*dimensions, *intent.metrics), (*(None for _ in dimensions), *(METRICS[name][1] for name in intent.metrics)),
                    'Apply the selected filters, then calculate the catalog metrics at the requested grouping grain.')
