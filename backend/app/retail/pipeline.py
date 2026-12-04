import hashlib
import json
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal

from psycopg import sql
from sqlalchemy import Connection, Engine, text

from app.retail.config import GeneratorConfig
from app.retail.generator import Customer, Dataset, Order, OrderItem, Product, generate_dataset
from app.retail.validation import TABLES, ValidationReport, table_counts, validate_database

ROW_TYPES = dict(zip(TABLES, (Customer, Product, Order, OrderItem), strict=True))
PRIMARY_KEY_ORDER = dict(zip(TABLES, ("customer_id", "product_id", "order_id", "order_id, line_number"), strict=True))


class SeedConflict(ValueError):
    """An existing dataset or sidecar is different from the requested seed."""


def fingerprint(table_rows: Iterable[tuple[str, Iterable]]) -> str:
    digest = hashlib.sha256()
    for table, rows in table_rows:
        digest.update(f"{table}\n".encode())
        for row in rows:
            serialized = json.dumps(tuple(row), default=str, ensure_ascii=False, separators=(",", ":"))
            digest.update(serialized.encode("utf-8") + b"\n")
    return digest.hexdigest()


def dataset_rows(dataset: Dataset) -> Iterator[tuple[str, list]]:
    for table in TABLES:
        yield table, getattr(dataset, table)


def database_rows(connection: Connection) -> Iterator[tuple[str, Iterable]]:
    for table, row_type in ROW_TYPES.items():
        columns = ", ".join(row_type._fields)
        query = text(f"SELECT {columns} FROM {table} ORDER BY {PRIMARY_KEY_ORDER[table]}")
        with connection.execute(query.execution_options(yield_per=5000)) as result:
            yield table, result


def copy_into_database(connection: Connection, dataset: Dataset) -> None:
    driver = connection.connection.driver_connection
    with driver.cursor() as cursor:
        for table, rows in dataset_rows(dataset):
            columns = sql.SQL(", ").join(map(sql.Identifier, ROW_TYPES[table]._fields))
            statement = sql.SQL("COPY {} ({}) FROM STDIN").format(sql.Identifier(table), columns)
            with cursor.copy(statement) as copy:
                for row in rows:
                    copy.write_row(row)


@contextmanager
def stage_metadata(path: Path | None, content: bytes) -> Iterator[None]:
    if path is None:
        yield
        return
    if path.exists():
        if path.read_bytes() != content:
            raise SeedConflict(f"Scenario metadata already exists with different contents at {path}")
        yield
        return

    path.parent.mkdir(parents=True, exist_ok=True)
    # Publish the staged file only after the database transaction commits.
    with NamedTemporaryFile(dir=path.parent, prefix=".scenario-", delete=False) as staged:
        pending = Path(staged.name)
        try:
            staged.write(content)
            staged.close()
            yield
            try:
                path.hardlink_to(pending)
            except FileExistsError:
                if path.read_bytes() != content:
                    raise SeedConflict(f"Scenario metadata already exists with different contents at {path}") from None
        finally:
            staged.close()
            pending.unlink(missing_ok=True)


def seed_database(
    engine: Engine, config: GeneratorConfig, metadata_path: Path | None,
) -> tuple[Literal["loaded", "already_loaded"], ValidationReport, bytes]:
    dataset = generate_dataset(config)
    expected_counts = {table: len(rows) for table, rows in dataset_rows(dataset)}
    expected_totals = dataset.financial_totals()
    signature = fingerprint(dataset_rows(dataset))
    metadata = {
        "generator_version": 1,
        "sha256": signature,
        "record_counts": expected_counts,
        "config": config.model_dump(mode="json"),
        "scenario_targets": dataset.scenario_targets,
    }
    content = (json.dumps(metadata, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")

    with stage_metadata(metadata_path, content), engine.begin() as connection:
        connection.execute(text("LOCK TABLE customers, products, orders, order_items IN SHARE ROW EXCLUSIVE MODE"))
        current_counts = table_counts(connection)
        if any(current_counts.values()):
            if current_counts != expected_counts or fingerprint(database_rows(connection)) != signature:
                raise SeedConflict(
                    "Existing retail data differs from this seed. No rows were changed. "
                    "Use an empty database for a different configuration."
                )
            outcome = "already_loaded"
        else:
            copy_into_database(connection, dataset)
            if fingerprint(database_rows(connection)) != signature:
                raise ValueError("Loaded rows do not match the generated dataset. The transaction was rolled back.")
            outcome = "loaded"

        report = validate_database(connection, config)
        if not report.valid or report.counts != expected_counts or report.financials != expected_totals:
            raise ValueError(f"Loaded data did not pass validation: {report.as_dict()}")

    return outcome, report, content
