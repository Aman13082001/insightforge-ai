import os
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from psycopg import sql
from sqlalchemy import event, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.schema import CreateSchema, DropSchema

from app.retail.config import GeneratorConfig
from app.retail.database import retail_engine
from app.retail.finance import Financials
from app.retail.generator import Dataset
from app.retail.pipeline import SeedConflict, seed_database
from app.retail.validation import table_counts, validate_database

pytestmark = pytest.mark.skipif(os.getenv("RETAIL_RUN_DB_TESTS") != "1", reason="requires opt-in PostgreSQL DDL")


@pytest.fixture
def retail_db():
    schema = f"retail_test_{uuid4().hex}"
    admin = retail_engine()
    engine = retail_engine()
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))

    @event.listens_for(engine, "connect", insert=True)
    def set_search_path(connection, _record):
        connection.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
        connection.commit()

    try:
        with admin.begin() as connection:
            connection.execute(CreateSchema(schema))
        with engine.connect() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        yield engine, config
    finally:
        engine.dispose()
        try:
            with admin.begin() as connection:
                connection.execute(DropSchema(schema, cascade=True, if_exists=True))
        finally:
            admin.dispose()


@pytest.fixture
def small_config():
    return GeneratorConfig(seed=300, customers=35, products=25, orders=240)


def test_schema_keys_checks_and_completed_sales(retail_db):
    engine, _ = retail_db
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO customers VALUES (1, 'Test Customer', 'test@example.test', 'East', 'Consumer', '2024-01-01')"))
        connection.execute(text("INSERT INTO products VALUES (1, 'SKU-1', 'Speaker', 'Electronics', 1.01, 0.60, '2024-01-01', NULL)"))
        connection.execute(text("INSERT INTO orders VALUES (1, 1, '2024-01-02', 'completed'), (2, 1, '2024-01-02', 'cancelled')"))
        connection.execute(text("INSERT INTO order_items VALUES (1, 1, 1, 1, 1.01, 0.5000, 0.60), (2, 1, 1, 99, 1.01, 0, 0.60)"))

        cases = (
            ("INSERT INTO orders VALUES (1, 1, '2024-01-02', 'completed')", "23505"),
            ("INSERT INTO order_items VALUES (1, 2, 1, 1, 1, 0, 1)", "23505"),
            ("INSERT INTO orders VALUES (3, 999, '2024-01-02', 'completed')", "23503"),
            ("UPDATE order_items SET product_id = 999 WHERE order_id = 1", "23503"),
            ("UPDATE order_items SET discount_rate = 1.0001 WHERE order_id = 1", "23514"),
            ("UPDATE order_items SET quantity = 0 WHERE order_id = 1", "23514"),
            ("UPDATE order_items SET unit_price = 'NaN' WHERE order_id = 1", "23514"),
            ("UPDATE products SET discontinued_on = '2023-01-01' WHERE product_id = 1", "23514"),
            ("UPDATE customers SET email = NULL WHERE customer_id = 1", "23502"),
        )
        for statement, sqlstate in cases:
            with pytest.raises(IntegrityError) as error, connection.begin_nested():
                connection.execute(text(statement))
            assert error.value.orig.sqlstate == sqlstate

        rows = connection.execute(text("SELECT order_id, revenue, cost, gross_profit FROM retail_sales")).all()
        assert rows == [(1, Decimal("0.51"), Decimal("0.60"), Decimal("-0.09"))]


def test_seed_rerun_conflicts_and_missing_metadata_recovery(retail_db, small_config, tmp_path):
    engine, _ = retail_db
    metadata = tmp_path / "scenario-metadata.json"
    outcome, first_report, original = seed_database(engine, small_config, metadata)
    assert outcome == "loaded"
    assert first_report.valid
    assert metadata.read_bytes() == original

    metadata.unlink()
    outcome, same_report, _ = seed_database(engine, small_config, metadata)
    assert outcome == "already_loaded"
    assert first_report == same_report
    assert metadata.read_bytes() == original

    other_config = small_config.model_copy(update={"seed": small_config.seed + 1})
    with pytest.raises(SeedConflict, match="metadata already exists"):
        seed_database(engine, other_config, metadata)
    other_metadata = tmp_path / "other-scenario.json"
    with pytest.raises(SeedConflict, match="Existing retail data differs"):
        seed_database(engine, other_config, other_metadata)
    assert not other_metadata.exists()

    with engine.begin() as connection:
        connection.execute(text("UPDATE customers SET name = 'Edited Customer' WHERE customer_id = 1"))
    with pytest.raises(SeedConflict, match="Existing retail data differs"):
        seed_database(engine, small_config, metadata)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT name FROM customers WHERE customer_id = 1")).scalar_one() == "Edited Customer"
    assert metadata.read_bytes() == original


def test_validation_finds_cross_table_date_problem(retail_db, small_config):
    engine, _ = retail_db
    seed_database(engine, small_config, None)
    with engine.begin() as connection:
        connection.execute(text("UPDATE orders SET order_date = '1900-01-01' WHERE order_id = 1"))
        report = validate_database(connection, small_config)
        assert not report.valid
        assert report.violations["invalid_dates"] > 0
        assert report.violations["orphaned_records"] == 0


def test_failed_verification_rolls_back_all_rows_and_metadata(retail_db, small_config, tmp_path, monkeypatch):
    engine, _ = retail_db
    metadata = tmp_path / "scenario-metadata.json"
    monkeypatch.setattr(Dataset, "financial_totals", lambda self: Financials(*(Decimal("0.00"),) * 3))
    with pytest.raises(ValueError, match="did not pass validation"):
        seed_database(engine, small_config, metadata)
    with engine.connect() as connection:
        assert all(count == 0 for count in table_counts(connection).values())
    assert not metadata.exists()
    assert list(tmp_path.iterdir()) == []


def test_migration_downgrade_and_upgrade_in_isolation(retail_db):
    engine, config = retail_db
    with engine.connect() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "base")
        assert "customers" not in inspect(connection).get_table_names()
        assert "retail_sales" not in inspect(connection).get_view_names()
        connection.rollback()
        command.upgrade(config, "head")
        assert "retail_sales" in inspect(connection).get_view_names()
