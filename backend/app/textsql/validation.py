import re
from dataclasses import dataclass

import sqlglot
from sqlglot import ErrorLevel, exp
from sqlglot.errors import SqlglotError

from app.textsql.catalog import COLUMNS, DIMENSIONS, KEYS, SCHEMA, VIEW

DIALECT = "postgres"
SAFE_NAME = re.compile(r"[a-z_][a-z0-9_]{0,47}\Z", re.ASCII)
SAFE_NODES = frozenset("""
select with cte from table tablealias identifier column alias star literal null boolean
where group having order ordered limit distinct paren and or not eq neq gt gte lt lte
between in is like ilike add sub mul div neg case if cast datatype
count sum avg min max round coalesce nullif abs greatest least
filter extract var timestamptrunc datetrunc window rownumber rank denserank
percentiledisc withingroup
""".split())
SAFE_CASTS = {"DATE", "DECIMAL", "INT", "BIGINT"}
DATE_PARTS = {"DAY", "DOW", "ISODOW", "WEEK", "MONTH", "QUARTER", "YEAR"}
SENSITIVE_NAMES = {"email", "name", "first_name", "last_name", "address", "phone", "password", "ctid", "xmin", "xmax"}
ARGUMENTS = {
    "select": {"expressions", "from_", "where", "with_", "group", "having", "order", "limit", "distinct"},
    "table": {"this", "db", "alias"},
    "tablealias": {"this"},
    "with": {"expressions"},
    "cte": {"this", "alias"},
    "group": {"expressions"},
    "distinct": {"expressions"},
    "limit": {"expression"},
    "window": {"this", "partition_by", "order", "over"},
    "in": {"this", "expressions"},
    "cast": {"this", "to"},
    "ordered": {"this", "desc", "nulls_first"},
}


class QueryRejected(ValueError):
    def __init__(self, code: str, message: str, *, correctable: bool = False):
        super().__init__(message)
        self.code = code
        self.correctable = correctable


@dataclass(frozen=True)
class CheckedQuery:
    sql: str
    parameters: dict[str, str | int]
    columns: tuple[str, ...]
    row_limit: int


@dataclass(frozen=True)
class Projection:
    columns: tuple[str, ...]
    internal_ids: frozenset[str]
    unique_customer: bool = False


def deny(code, message, *, correctable=False):
    raise QueryRejected(code, message, correctable=correctable)


def check_node(node, cohort_join=False):
    if node.key not in SAFE_NODES and not (cohort_join and type(node) is exp.Join):
        deny("sql_operation", "The query contains an operation outside the approved analytical SQL subset.")
    active = {key for key, value in node.args.items() if value is not None and value is not False and value != []}
    if isinstance(node, exp.Select) and "joins" in active and not cohort_join:
        deny("sql_join", "JOIN is disallowed. Compute numerator and denominator in the same SELECT using conditional aggregation.",
             correctable=True)
    extra = {"joins"} if cohort_join and type(node) is exp.Select else set()
    if node.key in ARGUMENTS and not active <= ARGUMENTS[node.key] | extra:
        deny("sql_operation", "The query uses a clause outside the approved analytical SQL subset.")
    if isinstance(node, exp.Identifier):
        name = node.name if node.quoted else node.name.lower()
        if not SAFE_NAME.fullmatch(name):
            deny("sql_identifier", "Use simple lowercase SQL names and aliases.", correctable=True)
        node.set("this", name)
    if isinstance(node, exp.DataType) and (node.this.name not in SAFE_CASTS or node.expressions):
        deny("sql_type", "Only date, numeric, integer and bigint casts are supported.")
    if isinstance(node, exp.Var) and (node.name.upper() not in DATE_PARTS or node.parent.key not in {"extract", "timestamptrunc", "datetrunc"}):
        deny("sql_operation", "Use only approved calendar units.")
    if isinstance(node, exp.Star) and not (type(node.parent) is exp.Count and node.arg_key == "this" and not active):
        deny("sql_column", "Explicitly name columns. COUNT(*) is supported.")
    if isinstance(node, exp.Literal):
        if len(node.this) > (96 if node.is_string else 32) or any(ord(char) < 32 for char in node.this):
            deny("sql_resource", "A query constant exceeded the allowed size.")
    target = node.parent if node.key == "percentiledisc" and isinstance(node.parent, exp.WithinGroup) else node
    if isinstance(node, exp.AggFunc) and not target.find(exp.Column, exp.Star):
        deny("sql_column", "Aggregates must be based on approved data columns or COUNT(*).")


def names_in(select, available, table_alias, outputs):
    for column in select.find_all(exp.Column):
        if column.find_ancestor(exp.Select) is not select:
            continue
        if column.args.get("db") or column.args.get("catalog") or column.table not in {"", table_alias}:
            deny("sql_column", "Use columns from the approved relation in the current SELECT.")
        if column.name not in available:
            clause = column.find_ancestor(exp.Order, exp.Group)
            if (column.table or column.name not in outputs or clause is None
                    or all(clause is not top for top in (select.args.get("order"), select.args.get("group")))):
                deny("sql_column", "Use only the approved columns for this relation.", correctable=column.name not in SENSITIVE_NAMES)


def check_select(select, ctes, filters, windows, *, outer=False, cohort_join=False):
    source = select.args.get("from_")
    table = source.this if source else None
    if type(table) is not exp.Table or type(table.this) is not exp.Identifier:
        deny("sql_relation", "Each SELECT must read one approved view or an earlier CTE.")
    is_view = table.name == VIEW and table.db in {"", SCHEMA}
    if is_view:
        table.set("db", exp.to_identifier(SCHEMA))
        available, internal_ids = COLUMNS, KEYS
    elif not table.db and table.name in ctes:
        scope = ctes[table.name]
        available, internal_ids = scope.columns, scope.internal_ids
    else:
        deny("sql_relation", "The query references a relation outside the retail allowlist.")

    if joins := select.args.get("joins"):
        join = joins[0]
        right = join.this
        active = {key for key, value in join.args.items() if value}
        using = join.args.get("using") or []
        if (not outer or not cohort_join or len(joins) != 1 or is_view or active != {"this", "using"}
                or type(right) is not exp.Table or right.db or right.alias or table.alias or right.name not in ctes
                or right.name == table.name or len(using) != 1 or type(using[0]) is not exp.Identifier
                or using[0].name != "customer_id"):
            deny("sql_join", "Only the compiler's one-to-one customer cohort join is supported.")
        left_scope, right_scope = ctes[table.name], ctes[right.name]
        if (not left_scope.unique_customer or not right_scope.unique_customer
                or set(left_scope.columns) & set(right_scope.columns) != {"customer_id"}):
            deny("sql_join", "The cohort join requires two independently grouped, unique customer cohorts.")
        available = (*left_scope.columns, *right_scope.columns)
        internal_ids = left_scope.internal_ids | right_scope.internal_ids

    if outer:
        used = {projection.alias_or_name for projection in select.expressions if projection.alias_or_name}
        for index, projection in enumerate(select.expressions, start=1):
            if not projection.alias_or_name and (name := f"metric_{index}") not in used:
                projection.replace(exp.alias_(projection.copy(), name))
    columns = tuple(projection.alias_or_name for projection in select.expressions)
    if not 1 <= len(columns) <= 12 or len(set(columns)) != len(columns) or not all(SAFE_NAME.fullmatch(name) for name in columns):
        deny("sql_projection", "Give every result column a distinct, simple alias (up to 12 columns).", correctable=True)
    projected_ids = set()
    for projection in select.expressions:
        if not projection.find(exp.Column, exp.AggFunc):
            deny("sql_projection", "Select analytical values derived from approved data columns.")
        raw = [column for column in projection.find_all(exp.Column)
               if column.name in internal_ids and not column.find_ancestor(exp.Count)]
        if raw:
            base = projection.this if isinstance(projection, exp.Alias) else projection
            if not outer and len(raw) == 1 and base is raw[0]:
                projected_ids.add(projection.alias_or_name)
            else:
                deny("sql_identifier_projection", "The final SELECT cannot expose internal IDs or calculate values from them outside COUNT.")
    names_in(select, available, table.alias_or_name, columns)
    if is_view:
        aggregate = any(not isinstance(agg.parent, exp.Window) for projection in select.expressions for agg in projection.find_all(exp.AggFunc))
        distinct_dimensions = select.args.get("distinct") and all(
            column.name in DIMENSIONS for projection in select.expressions for column in projection.find_all(exp.Column)
        )
        if not aggregate and not distinct_dimensions:
            deny("sql_projection", "Use aggregates or distinct approved dimensions when reading sales.", correctable=True)
    clamp = select.args.get("limit")
    if clamp and (not isinstance(clamp.expression, exp.Literal) or not clamp.expression.is_int or int(clamp.expression.this) <= 0):
        deny("sql_resource", "Use a positive integer LIMIT.", correctable=True)
    if is_view:
        for key, value in filters.items():
            select.where(exp.column(key, table=table.alias_or_name).eq(exp.convert(value)), copy=False)
        if windows:
            periods = [exp.Between(this=exp.column("order_date", table=table.alias_or_name),
                                   low=exp.cast(exp.Literal.string(period.start_date.isoformat()), "DATE"),
                                   high=exp.cast(exp.Literal.string(period.end_date.isoformat()), "DATE")) for period in windows]
            select.where(exp.or_(*periods), copy=False)
    groups = select.args.get("group")
    raw_customer = any(type(item) is exp.Column and item.name == "customer_id" for item in select.expressions)
    unique_customer = bool(is_view and raw_customer and groups and len(groups.expressions) == 1
                           and type(groups.expressions[0]) is exp.Column and groups.expressions[0].name == "customer_id")
    return Projection(columns, frozenset(projected_ids), unique_customer)


def validate(sql: str, *, row_limit=50, filters=None, windows=(), order_weighted=False, calendar_dates=False,
             cohort_join=False) -> CheckedQuery:
    if not sql or len(sql.encode("utf-8")) > 6000:
        deny("sql_resource", "The query exceeded the SQL size limit.", correctable=True)
    try:
        statements = sqlglot.parse(sql, read=DIALECT, error_level=ErrorLevel.RAISE)
        if len(statements) != 1 or type(statements[0]) is not exp.Select:
            deny("sql_statement", "Only one read-only SELECT statement is supported.")
        tree = statements[0]
        nodes = list(tree.walk())
        if len(nodes) > 260 or len(list(tree.find_all(exp.CTE))) > 3:
            deny("sql_resource", "The query exceeded the analytical complexity limit.")
        for node in nodes:
            check_node(node, cohort_join)
        if order_weighted and any(average.find(exp.Div) or any(
                re.search(r"(?:^|_)(?:avg|average|ratio|per_order)(?:_|$)", column.name)
                for column in average.find_all(exp.Column)) for average in tree.find_all(exp.Avg)):
            deny("sql_metric_weighting", "For order-weighted revenue, divide the sum of revenue by the sum of order counts.",
                 correctable=True)
        ctes = {}
        filters = filters or {}
        if set(filters) - {"region", "category", "segment", "product_id"}:
            deny("sql_column", "Unsupported typed filter.")
        for cte in tree.ctes:
            name = cte.alias
            if name == VIEW or name in ctes or type(cte.this) is not exp.Select or cte.this.ctes:
                deny("sql_relation", "Use distinct nonrecursive CTEs with one SELECT each.")
            ctes[name] = check_select(cte.this, ctes, filters, windows)
        columns = check_select(tree, ctes, filters, windows, outer=True, cohort_join=cohort_join).columns
        if calendar_dates:
            for projection in tree.expressions:
                if isinstance(projection, exp.Alias) and isinstance(projection.this, (exp.TimestampTrunc, exp.DateTrunc)):
                    projection.set("this", exp.cast(projection.this.copy(), "DATE"))
        if len(list(tree.find_all(exp.Select))) != 1 + len(ctes):
            deny("sql_operation", "Use only top-level nonrecursive CTEs and a final SELECT.")
        if not any(col.find(exp.AggFunc) for select in tree.find_all(exp.Select) for col in select.expressions) and any(
                not select.args.get("distinct") for select in tree.find_all(exp.Select)):
            deny("sql_projection", "Use aggregates or distinct categorical results.", correctable=True)
        limit = tree.args.get("limit")
        tree.limit(min(int(limit.expression.this), row_limit + 1) if limit else row_limit + 1, copy=False)
        bindings = {}
        for literal in list(tree.find_all(exp.Literal)):
            if literal.is_string or (literal.is_int and isinstance(literal.parent, exp.EQ)):
                key = f"p{len(bindings) + 1}"
                bindings[key] = literal.this if literal.is_string else int(literal.this)
                literal.replace(exp.Placeholder(this=key))
        rendered = tree.sql(dialect=DIALECT, comments=False, unsupported_level=ErrorLevel.RAISE)
        return CheckedQuery(sql=rendered, parameters=bindings, columns=columns, row_limit=row_limit)
    except (SqlglotError, RecursionError, AttributeError, OverflowError) as error:
        raise QueryRejected("sql_syntax", "Use a supported PostgreSQL SELECT with explicit aliases.", correctable=True) from None
