"""Apply migrations, seed the synthetic demonstration, and verify the Neon reader."""

import json
import os
from getpass import getpass
from pathlib import Path

import certifi
from alembic import command
from alembic.config import Config
from psycopg import Error, sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.config import Settings
from app.retail.config import GeneratorConfig
from app.retail.database import retail_engine
from app.retail.pipeline import seed_database
from app.textsql.execution import READER_CHECK
from configure_agent_reader import provision

READER = "insightforge_ai_reader"


def neon_connection(value: str) -> dict[str, str]:
    parameters = conninfo_to_dict(value)
    host = parameters.get("host", "")
    if not host.endswith(".neon.tech") or "-pooler" in host.split(".")[0] or "," in host or "hostaddr" in parameters:
        raise ValueError("Use the direct Neon project endpoint with connection pooling disabled.")
    return parameters | {"sslmode": "verify-full", "sslrootcert": certifi.where(), "connect_timeout": "10"}


def bootstrap(owner: dict[str, str], password: str, role: str = READER) -> dict:
    engine = retail_engine(Settings(database_url=make_conninfo(**owner), _env_file=None))
    try:
        with engine.connect() as connection:
            version = int(connection.execute(text("SHOW server_version_num")).scalar_one())
            if version < 170000:
                raise ValueError("PostgreSQL 17 or newer is required for the existing query limits.")
            connection.rollback()
            migration = Config(str(Path(__file__).with_name("alembic.ini")))
            migration.attributes["connection"] = connection
            command.upgrade(migration, "head")

        with engine.begin() as connection:
            native = connection.connection.driver_connection
            if not native.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone():
                provision(native, role, password)
                for option in ("statement_timeout = '9s'", "idle_in_transaction_session_timeout = '10s'"):
                    native.execute(sql.SQL("ALTER ROLE {} SET " + option).format(sql.Identifier(role)))

        reader_url = make_conninfo(**(owner | {"user": role, "password": password}))
        reader = retail_engine(Settings(database_url=reader_url, _env_file=None))
        try:
            with reader.begin() as connection:
                if (connection.execute(READER_CHECK, {"reader": role}).scalar() is not True
                        or connection.execute(text("SHOW default_transaction_read_only")).scalar_one() != "on"):
                    raise ValueError("The dedicated reader did not pass the privilege checks.")
        finally:
            reader.dispose()

        outcome, report, _ = seed_database(engine, GeneratorConfig(), None)
        with engine.begin() as connection:
            size = connection.execute(text("SELECT pg_database_size(current_database())")).scalar_one()
        return {"outcome": outcome, "validation": report.as_dict(), "database_bytes": size, "reader": role}
    finally:
        engine.dispose()


def main() -> None:
    try:
        owner = neon_connection(os.environ.get("NEON_ADMIN_DATABASE_URL") or getpass("Direct Neon owner URL: "))
        password = os.environ.get("AI_READER_PASSWORD") or getpass("Dedicated reader password (reuse on reruns): ")
        if len(password) < 20:
            raise ValueError("Use a reader password with at least 20 characters.")
        print(json.dumps(bootstrap(owner, password), indent=2, default=str))
    except ValueError as error:
        raise SystemExit(str(error)) from None
    except (Error, SQLAlchemyError):
        raise SystemExit("Neon provisioning failed. Check the direct URL, TLS, owner permissions and reader password.") from None


if __name__ == "__main__":
    main()
