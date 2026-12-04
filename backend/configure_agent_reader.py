import argparse
import os
import re
from getpass import getpass

import psycopg
from psycopg import sql

from app.config import Settings


def provision(connection: psycopg.Connection, role: str, password: str) -> None:
    name = sql.Identifier(role)
    if connection.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone():
        raise ValueError("That PostgreSQL role already exists. Choose a new role name.")
    connection.execute("SET LOCAL password_encryption = 'scram-sha-256'")
    connection.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT PASSWORD {}")
                       .format(name, sql.Literal(password)))
    connection.execute(sql.SQL("ALTER ROLE {} SET default_transaction_read_only = on").format(name))
    connection.execute(sql.SQL("ALTER ROLE {} SET search_path TO pg_catalog, public").format(name))
    connection.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(connection.info.dbname), name))
    for grant in (
        "GRANT USAGE ON SCHEMA public TO {}",
        "GRANT SELECT ON public.retail_sales TO {}",
        "GRANT SELECT (order_date) ON public.orders TO {}",
        "GRANT SELECT (region, segment) ON public.customers TO {}",
        "GRANT SELECT (product_id, sku, category, available_from, discontinued_on) ON public.products TO {}",
    ):
        connection.execute(sql.SQL(grant).format(name))


def main() -> None:
    parser = argparse.ArgumentParser(description="Provision a separate PostgreSQL login for the analytics agent.")
    parser.add_argument("--role", default="insightforge_ai_reader")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,62}", args.role):
        parser.error("Enter a lowercase PostgreSQL role name")
    password = os.getenv("AI_READER_PASSWORD") or getpass("Agent reader password: ")
    if not password:
        parser.error("Provide a password")
    try:
        with psycopg.connect(Settings().connection_info()) as connection:
            provision(connection, args.role, password)
    except ValueError as error:
        raise SystemExit(str(error)) from None
    except psycopg.Error:
        raise SystemExit("Could not provision the reader. Verify the migrated schema and database role privileges.") from None
    print(f"Created the PostgreSQL reader {args.role}. Configure AI_DATABASE_URL with its connection details.")


if __name__ == "__main__":
    main()
