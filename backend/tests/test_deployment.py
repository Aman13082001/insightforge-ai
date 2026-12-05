import asyncio
from decimal import Decimal

import certifi
import httpx2
import pytest
from fastapi.testclient import TestClient
from psycopg import OperationalError
from pydantic import ValidationError

from app.agent.config import AgentSettings
from app.agent.providers import CompatibleProvider, ProviderError
from app.agent.quota import ProviderQuota
from app.config import Settings
from app.main import create_app
from app.retail.database import retail_engine
from app.textsql.execution import Executed, SqlExecutor
from app.textsql.validation import validate
from provision_neon import neon_connection

ORIGIN = "https://demo.example"
READER = "postgresql://insightforge_ai_reader@localhost/retail"


def production(**options):
    return Settings(_env_file=None, app_env="production", database_url=READER,
                    public_demo=True, cors_allowed_origins=[ORIGIN], **options)


def test_production_limits_does_not_restart_on_database_outage(monkeypatch):
    def unavailable(_):
        raise OperationalError("connection unavailable")

    monkeypatch.setattr("app.routes.health.check_database", unavailable)
    agent = AgentSettings(_env_file=None, provider="disabled", sql_enabled=False)
    with TestClient(create_app(production(demo_analytics_requests_per_minute=1), agent)) as client:
        response = client.get("/api/v1/health", headers={"Origin": ORIGIN})
        assert response.status_code == 503
        assert response.headers["Access-Control-Allow-Origin"] == ORIGIN
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        second = client.get("/api/v1/health", headers={"X-Forwarded-For": "192.0.2.2"})
        assert second.status_code == 429 and "Retry-After" in second.headers
        assert client.get("/api/v1/live").json() == {"status": "alive"}
        assert client.get("/openapi.json").status_code == 404


def test_analytics_body_limit_and_exact_https_origin():
    with pytest.raises(ValidationError, match="exact HTTPS origins"):
        Settings(_env_file=None, app_env="production", database_url=READER, cors_allowed_origins=["http://*"])
    agent = AgentSettings(_env_file=None, provider="disabled", sql_enabled=False)
    with pytest.raises(ValueError, match="must use the dedicated PostgreSQL reader"):
        create_app(Settings(_env_file=None, app_env="production", database_url="postgresql://owner@localhost/retail",
                            public_demo=True), agent)
    with TestClient(create_app(production(), agent)) as client:
        response = client.post("/api/v1/analytics/compare", content=b" " * 8193, headers={"Origin": "https://other.example"})
        assert response.status_code == 413
        assert "Access-Control-Allow-Origin" not in response.headers


def test_verified_default_uses_no_provider_and_ai_sql_is_explicit(monkeypatch):
    async def execute(self, statement, filters, **options):
        return Executed(validate(statement, row_limit=50, filters=filters, **options), [(Decimal("42.00"),)], False, 1)

    hosted = []

    async def exhausted(self, *args):
        hosted.append(True)
        raise ProviderError("Provider quota reached.", "provider_rate_limit", 429)

    monkeypatch.setattr(SqlExecutor, "run", execute)
    monkeypatch.setattr(CompatibleProvider, "select", exhausted)
    config = AgentSettings(_env_file=None, provider="groq", model="openai/gpt-oss-20b", api_key="testing",
                           default_mode="verified", database_url=READER, sql_enabled=True)
    with TestClient(create_app(production(), config)) as client:
        status = client.get("/api/v1/ai/status").json()
        assert status["verified"] and status["text_to_sql"] and status["default_mode"] == "verified"
        question = {"question": "What was total revenue in 2025?"}
        result = client.post("/api/v1/ai/chat", json=question).json()
        assert result["kind"] == "answer" and result["usage"]["provider_calls"] == 0 and not hosted
        assisted = client.post("/api/v1/ai/chat", json=question | {"query_mode": "sql"}).json()
        assert assisted["kind"] == "answer" and len(hosted) == 1
        assert assisted["sql_result"]["rows"] == result["sql_result"]["rows"]
        assert any("hosted proposal was unavailable" in item for item in assisted["limitations"])


@pytest.mark.parametrize("legacy_reader_url", [None, "postgresql://insightforge_ai_reader@stale.invalid/retail"])
def test_public_verified_uses_the_dashboard_reader_configuration(monkeypatch, legacy_reader_url):
    settings = production(db_pool_size=3, db_max_overflow=0, db_connect_timeout=5)
    reader_settings = []

    def build_reader(config):
        reader_settings.append(config)
        return retail_engine(config)

    async def execute(self, statement, filters, **options):
        checked = validate(statement, row_limit=50, filters=filters, **options)
        assert {"2025-10-01", "2025-12-31"}.issubset(checked.parameters.values())
        return Executed(checked, [(Decimal("42.00"),)], False, 1)

    monkeypatch.setattr("app.agent.runtime.retail_engine", build_reader)
    monkeypatch.setattr(SqlExecutor, "run", execute)
    agent = AgentSettings(_env_file=None, provider="disabled", default_mode="verified",
                          sql_enabled=True, database_url=legacy_reader_url)
    app = create_app(settings, agent)
    with TestClient(app) as client:
        assert reader_settings == [settings]
        assert app.state.ai.reader is not app.state.analytics_engine
        assert client.get("/api/v1/ai/status").json()["verified"]
        response = client.post("/api/v1/ai/chat", json={"question": "What was total revenue in Q4 2025?"})
        assert response.status_code == 200
        assert response.json()["sql_result"]["rows"] == [["42.00"]]
        assert response.json()["usage"]["provider_calls"] == 0


def test_nonpublic_analyst_keeps_its_independent_reader_configuration(monkeypatch):
    configured_reader = "postgresql://insightforge_ai_reader@reader.example/retail"
    received = []

    def build_reader(settings):
        received.append(settings.connection_info())
        return retail_engine(settings)

    monkeypatch.setattr("app.agent.runtime.retail_engine", build_reader)
    main = Settings(_env_file=None, app_env="production", database_url=READER)
    agent = AgentSettings(_env_file=None, provider="disabled", sql_enabled=True, database_url=configured_reader)
    with TestClient(create_app(main, agent)) as client:
        assert received == [configured_reader]
        assert client.get("/api/v1/ai/status").json()["verified"]


def test_provider_backoff_prevents_new_upstream_requests():
    requests = []

    def upstream(request):
        requests.append(request.url.host)
        return httpx2.Response(429, headers={"Retry-After": "30"})

    async def check():
        config = AgentSettings(_env_file=None, provider="groq", model="openai/gpt-oss-20b",
                               api_key="testing", provider_quota_enabled=True)
        provider = CompatibleProvider(config, httpx2.MockTransport(upstream))
        try:
            for _ in range(2):
                with pytest.raises(ProviderError) as error:
                    await provider.select([{"role": "user", "content": "Test question"}], {}, 200)
                assert error.value.status == 429 and error.value.retry_after == 30
        finally:
            await provider.close()

    asyncio.run(check())
    assert requests == ["api.groq.com"]


def test_provider_rolling_minute_and_day_budgets(monkeypatch):
    now = 100.0
    monkeypatch.setattr("app.agent.quota.monotonic", lambda: now)
    quota = ProviderQuota(AgentSettings(_env_file=None, provider_tpm=200, provider_tpd=300))
    assert quota.reserve(160)[1] == 0
    assert quota.reserve(80)[1] == 60
    now += 60
    assert quota.reserve(120)[1] == 0
    assert quota.reserve(40)[1] == 86340
    now += 86340
    assert quota.reserve(40)[1] == 0


def test_provider_releases_unused_token_reservation_and_retains_the_request():
    async def check():
        config = AgentSettings(_env_file=None, provider="groq", model="openai/gpt-oss-20b", api_key="testing",
                               provider_quota_enabled=True)
        response = {"choices": [{"message": {"content": "{}"}}], "usage": {"prompt_tokens": 80, "completion_tokens": 5}}
        provider = CompatibleProvider(config, httpx2.MockTransport(lambda _: httpx2.Response(200, json=response)))
        try:
            await provider.select([{"role":"user","content":"A compact request"}], {}, 640)
            for _, _, _, entries in provider.quota.windows:
                assert len(entries) == 1 and entries[0].tokens == 85
        finally:
            await provider.close()

    asyncio.run(check())


def test_neon_provisioning_requires_a_direct_verified_connection():
    values = neon_connection("postgresql://owner@ep-demo.us-east-2.aws.neon.tech/retail?sslmode=require")
    assert values["sslmode"] == "verify-full" and values["sslrootcert"] == certifi.where()
    with pytest.raises(ValueError, match="direct Neon project"):
        neon_connection("postgresql://owner@ep-demo-pooler.us-east-2.aws.neon.tech/retail")
