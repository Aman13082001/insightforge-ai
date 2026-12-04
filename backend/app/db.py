import psycopg
from psycopg.conninfo import conninfo_to_dict

from app.config import Settings


def check_database(settings: Settings) -> None:
    parameters = conninfo_to_dict(settings.connection_info())
    options = parameters.get("options", "")
    parameters["options"] = f"{options} -c statement_timeout=2000".strip()
    parameters["connect_timeout"] = str(settings.db_connect_timeout)

    with psycopg.connect(**parameters, autocommit=True) as connection:
        connection.execute("SELECT 1").fetchone()
