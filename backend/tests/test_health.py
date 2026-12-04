import certifi
import pytest
from fastapi.testclient import TestClient
from psycopg import OperationalError

from app.config import Settings
from app.db import connection_parameters
from app.main import create_app


@pytest.fixture
def client():
    settings = Settings(_env_file=None, app_env="test", database_url="postgresql://localhost/insightforge")
    with TestClient(create_app(settings)) as test_client:
        yield test_client


def test_health_reports_ready(client, monkeypatch):
    def database_is_available(settings):
        assert settings.app_env == "test"

    monkeypatch.setattr("app.routes.health.check_database", database_is_available)

    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "healthy"}
    assert response.headers["cache-control"] == "no-store"


def test_health_reports_unavailable_without_error_details(client, monkeypatch):
    def database_is_unavailable(settings):
        raise OperationalError("Internal database error details")

    monkeypatch.setattr("app.routes.health.check_database", database_is_unavailable)

    response = client.get("/api/v1/health")

    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}
    assert response.headers["cache-control"] == "no-store"


def test_neon_reader_uses_the_bundled_ca_with_full_verification():
    settings = Settings(_env_file=None, database_url=(
        "postgresql://reader@ep-test.us-east-2.aws.neon.tech/retail"
        "?sslmode=verify-full&sslrootcert=system&channel_binding=require"
    ))
    parameters = connection_parameters(settings)
    assert parameters["sslrootcert"] == certifi.where()
    assert parameters["sslmode"] == "verify-full"
    assert parameters["channel_binding"] == "require"


@pytest.mark.parametrize(("hostname", "root"), [
    ("localhost", "system"),
    ("ep-test.us-east-2.aws.neon.tech", "custom-ca.pem"),
])
def test_database_connection_preserves_other_trust_configuration(hostname, root):
    settings = Settings(_env_file=None, database_url=(
        f"postgresql://reader@{hostname}/retail?sslmode=verify-full&sslrootcert={root}"
    ))
    assert connection_parameters(settings)["sslrootcert"] == root


def test_readiness_logs_category_without_exception_text(client, monkeypatch, caplog):
    def database_certificate_failed(settings):
        raise OperationalError("SSL error: certificate verify failed. Private connection details.")

    monkeypatch.setattr("app.routes.health.check_database", database_certificate_failed)
    assert client.get("/api/v1/health").status_code == 503
    assert "tls_certificate" in caplog.text
    assert "Private connection details" not in caplog.text
