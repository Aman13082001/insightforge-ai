import asyncio
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from time import perf_counter

from psycopg import Error as PsycopgError
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError, TimeoutError as PoolTimeout

from app.db import connection_failure

from app.textsql.validation import CheckedQuery, QueryRejected, validate

MAX_COST = 45000
MAX_RESULT_BYTES = 65536
logger = logging.getLogger(__name__)
SESSION_LIMITS = text("""
    SELECT pg_catalog.set_config('search_path', 'pg_catalog, pg_temp', true),
           pg_catalog.set_config('statement_timeout', '2500ms', true),
           pg_catalog.set_config('transaction_timeout', '6500ms', true),
           pg_catalog.set_config('lock_timeout', '400ms', true),
           pg_catalog.set_config('work_mem', '2MB', true),
           pg_catalog.set_config('jit', 'off', true),
           pg_catalog.set_config('max_parallel_workers_per_gather', '0', true)
""")
READER_CHECK = text("""
    SELECT current_user = session_user AND current_user = :reader
           AND NOT (rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls)
           AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_auth_members WHERE member = pg_roles.oid)
           AND has_table_privilege(current_user, 'public.retail_sales', 'SELECT')
           AND NOT has_schema_privilege(current_user, 'public', 'CREATE')
           AND NOT has_column_privilege(current_user, 'public.customers', 'email', 'SELECT')
           AND NOT EXISTS (
               SELECT 1 FROM (VALUES ('public.retail_sales'), ('public.customers'), ('public.orders'),
                                     ('public.products'), ('public.order_items')) AS target(relation)
               WHERE has_table_privilege(current_user, target.relation, 'INSERT, UPDATE, DELETE, TRUNCATE, TRIGGER')
           )
    FROM pg_catalog.pg_roles WHERE rolname = current_user
""")


@dataclass(frozen=True)
class Executed:
    query: CheckedQuery
    rows: list[tuple[object, ...]]
    truncated: bool
    elapsed_ms: int


def cell(value):
    if value is None:
        return None
    if isinstance(value, Decimal) and value.is_finite():
        return format(value, "f")
    if isinstance(value, (str, int, bool)):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raise QueryRejected("sql_result_type", "The result contains values outside the supported analytical types.", correctable=True)


class SqlExecutor:
    def __init__(self, engine: Engine, worker_pool, reader: str, row_limit: int):
        self.engine, self.worker_pool, self.reader, self.row_limit = engine, worker_pool, reader, row_limit

    async def run(self, sql: str, filters: dict, windows=(), **metric_options) -> Executed:
        checked = validate(sql, row_limit=self.row_limit, filters=filters, windows=windows, **metric_options)
        return await asyncio.get_running_loop().run_in_executor(self.worker_pool, self._execute, checked)

    def _execute(self, checked: CheckedQuery) -> Executed:
        started = perf_counter()
        stage = "connect"
        try:
            with self.engine.begin() as conn:
                stage = "transaction"
                conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
                stage = "session_settings"
                conn.execute(SESSION_LIMITS)
                stage = "reader_permissions"
                if conn.execute(READER_CHECK, {"reader": self.reader}).scalar() is not True:
                    logger.warning("Analytical database rejected the dedicated reader policy")
                    raise QueryRejected("sql_reader", "Dynamic querying requires the configured restricted PostgreSQL role.")
                stage = "plan"
                plan = conn.exec_driver_sql("EXPLAIN (FORMAT JSON) " + checked.sql, checked.parameters).scalar_one()[0]["Plan"]
                if plan["Total Cost"] > MAX_COST:
                    raise QueryRejected("sql_resource", "The query plan exceeded the analytical cost limit.")
                stage = "query"
                result = conn.exec_driver_sql(checked.sql, checked.parameters)
                if tuple(result.keys()) != checked.columns:
                    raise QueryRejected("sql_projection", "The database did not return the approved column layout.")
                rows = [tuple(row) for row in result.fetchmany(checked.row_limit + 1)]
                if sum(len((cell(value) or "").encode("utf-8")) for row in rows for value in row) > MAX_RESULT_BYTES:
                    raise QueryRejected("sql_resource", "The query exceeded the result size limit.")
                stage = "commit"
        except SQLAlchemyError as error:
            original = getattr(error, "orig", None)
            code = getattr(original, "sqlstate", None)
            category = ("pool_timeout" if isinstance(error, PoolTimeout)
                        else connection_failure(original) if isinstance(original, PsycopgError) else "database_unavailable")
            sqlstate = code if isinstance(code, str) and re.fullmatch(r"[0-9A-Z]{5}", code) else "none"
            logger.warning("Analytical database failed (stage=%s category=%s SQLSTATE=%s)", stage, category, sqlstate)
            if code in {"57014", "55P03", "25P04", "53400"}:
                raise QueryRejected("sql_resource", "The query exceeded a PostgreSQL resource limit.") from None
            if code in {"42601", "42803", "42804", "42883", "42P10", "22007", "22008", "22012", "22P02"}:
                raise QueryRejected("sql_database_validation", "PostgreSQL rejected this expression. Check types, grouping and divisors.",
                                    correctable=True) from None
            raise QueryRejected("sql_database", "The restricted analytical database could not complete the query.") from None
        return Executed(checked, rows[:checked.row_limit], len(rows) > checked.row_limit, round((perf_counter() - started) * 1000))
