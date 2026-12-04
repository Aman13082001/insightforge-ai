import pytest
from fastapi.testclient import TestClient
from psycopg import OperationalError

from app.config import Settings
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
