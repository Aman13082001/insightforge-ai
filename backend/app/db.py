import certifi
import psycopg
from psycopg.conninfo import conninfo_to_dict

from app.config import Settings


def connection_parameters(settings: Settings) -> dict[str, str]:
    parameters = conninfo_to_dict(settings.connection_info())
    if (parameters.get("host", "").endswith(".neon.tech")
            and parameters.get("sslmode") == "verify-full"
            and parameters.get("sslrootcert") == "system"):
        # Use the same CA bundle across libpq builds with different default trust paths.
        parameters["sslrootcert"] = certifi.where()
    return parameters


def connection_failure(error: psycopg.Error) -> str:
    message = str(error).lower()
    if "certificate" in message or "sslrootcert" in message:
        return "tls_certificate"
    if error.sqlstate in {"28000", "28P01"} or "authentication failed" in message:
        return "authentication"
    if error.sqlstate == "42501":
        return "permission_denied"
    if error.sqlstate == "42704":
        return "unsupported_setting_or_missing_object"
    if "timeout expired" in message or "connection timed out" in message:
        return "connection_timeout"
    return "database_unavailable"


def check_database(settings: Settings) -> None:
    parameters = connection_parameters(settings)
    options = parameters.get("options", "")
    parameters["options"] = f"{options} -c statement_timeout=2000".strip()
    parameters["connect_timeout"] = str(settings.db_connect_timeout)

    with psycopg.connect(**parameters, autocommit=True) as connection:
        connection.execute("SELECT 1").fetchone()
