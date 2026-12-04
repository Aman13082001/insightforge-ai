import asyncio
import json
import os
from decimal import Decimal

import httpx2
import pytest
from fastapi.testclient import TestClient

from app.agent.config import AgentSettings
from app.agent.providers import CompatibleProvider
from app.agent.runner import Agent
from app.agent.schemas import ChatRequest
from app.main import create_app
from test_analytics_postgres import client as seed_database, retail_db

pytestmark = pytest.mark.skipif(os.getenv("RETAIL_RUN_DB_TESTS") != "1", reason="requires opt-in PostgreSQL DDL")


@pytest.fixture
def agent_client(seed_database, retail_db):
    app = create_app(agent_settings=AgentSettings(provider="mock", _env_file=None))
    app.state.ai.executor.engine = retail_db[0]
    with TestClient(app) as client:
        yield client


def test_mock_investigation_calls_three_tools_then_verifies_postgres_facts(agent_client):
    response = agent_client.post("/api/v1/ai/chat", json={
        "question": "Why did revenue decline from 2025-03-01 to 2025-03-31 versus 2025-02-01 to 2025-02-28?", "stream": True,
    })
    events = [json.loads(line) for line in response.text.splitlines()]
    assert response.status_code == 200 and events[-1]["type"] == "answer"
    answer = events[-1]["answer"]
    assert answer["provider"] == "mock" and answer["kind"] == "answer"
    assert [row["name"] for row in answer["tools"] if row["state"] == "completed"] == [
        "get_data_context", "compare_periods", "investigate_change",
    ]
    facts = {record["id"]: record["numerical_evidence"] for record in answer["evidence"]}
    assert any(metric["value"] == "-2.96" for metric in answer["metrics"])
    assert all(Decimal(metric["value"]) == Decimal(str(facts[metric["evidence_id"]][metric["key"]])) for metric in answer["metrics"])
    assert all(record["query_provenance"] for record in answer["evidence"])
    assert answer["usage"]["input_tokens"] is None


def test_mock_asks_for_dates_then_uses_explicit_conversation_context(agent_client):
    first = agent_client.post("/api/v1/ai/chat", json={"question": "Why did gross profit fall?"}).json()
    assert first["kind"] == "clarification" and "date range" in first["executive_summary"]
    followup = agent_client.post("/api/v1/ai/chat", json={
        "question": "What was revenue in that period?", "history": [{"role": "user", "content": "Revenue in 2025-03-01 to 2025-03-31"}],
    }).json()
    assert followup["kind"] == "answer" and followup["metrics"][0]["value"] == "11.56"


def test_mock_trend_chart_cites_observed_values(agent_client):
    answer = agent_client.post("/api/v1/ai/chat", json={"question": "Show monthly revenue trends in 2025"}).json()
    assert answer["kind"] == "answer"
    chart = answer["charts"][0]
    assert chart["kind"] == "line"
    record = next(item for item in answer["evidence"] if item["id"] == chart["evidence_id"])
    assert [point["value"] for point in chart["points"] if point["label"] == "2025-03-01"] == ["11.56"]
    assert record["numerical_evidence"]["2025-03-01_observed"] == "11.56"


def test_groq_selects_grounded_grouped_evidence_without_resending_tools(agent_client):
    requests = []

    def remote(request):
        body = json.loads(request.content)
        requests.append(body)
        if len(requests) == 1:
            assert [tool["function"]["name"] for tool in body["tools"]] == ["detect_anomalies"]
            properties = body["tools"][0]["function"]["parameters"]["properties"]
            assert "group_by" in properties and "threshold" not in properties
            arguments = json.dumps({"period": {"start_date": "2025-01-01", "end_date": "2025-12-31"},
                                    "metric": "weighted_average_discount", "group_by": "category"})
            message = {"tool_calls": [{"id": "test_grouped", "function": {"name": "detect_anomalies", "arguments": arguments}}]}
        else:
            assert "tools" not in body and body["response_format"] == {"type": "json_object"}
            evidence = json.loads(body["messages"][1]["content"])["evidence"]
            assert {row["filters"]["category"] for row in evidence} == {"O'Brien", "Tools"}
            refs = [key for row in evidence for key, fact in row["facts"].items() if fact[0] == "anomaly_count"]
            assert len(refs) == 2
            message = {"content": json.dumps({"kind": "answer", "clarification": None, "facts": refs[:1], "followups": []})}
        return httpx2.Response(200, json={"choices": [{"message": message}], "usage": {"prompt_tokens": 100, "completion_tokens": 10}})

    async def run():
        config = AgentSettings(provider="groq", model="openai/gpt-oss-20b", api_key="simulated-key", _env_file=None)
        provider = CompatibleProvider(config, transport=httpx2.MockTransport(remote))
        try:
            agent = Agent(config, provider, agent_client.app.state.ai.executor)
            return await agent.run(ChatRequest(question="Which categories had unusual discounting in 2025?"))
        finally:
            await provider.close()

    answer = asyncio.run(run())
    assert len(requests) == 2 and len(answer.metrics) == 2
    assert all(claim.key == "anomaly_count" for claim in answer.metrics)
    assert all(any("2 of 2 catalog categories" in note for note in row.limitations) for row in answer.evidence)


def test_groq_chart_only_request_uses_verified_tool_chart_in_one_provider_turn(agent_client):
    calls = []

    def remote(request):
        calls.append(json.loads(request.content))
        arguments = json.dumps({"period": {"start_date": "2025-01-01", "end_date": "2025-12-31"}})
        message = {"tool_calls": [{"id": "test_chart", "function": {"name": "get_trends", "arguments": arguments}}]}
        return httpx2.Response(200, json={"choices": [{"message": message}], "usage": {"prompt_tokens": 100, "completion_tokens": 10}})

    async def run():
        config = AgentSettings(provider="groq", model="openai/gpt-oss-20b", api_key="simulated-key", _env_file=None)
        provider = CompatibleProvider(config, transport=httpx2.MockTransport(remote))
        try:
            return await Agent(config, provider, agent_client.app.state.ai.executor).run(
                ChatRequest(question="Show monthly revenue trends in 2025."),
            )
        finally:
            await provider.close()

    answer = asyncio.run(run())
    assert len(calls) == 1 and answer.kind == "answer" and answer.usage.provider_calls == 1
    assert [tool["function"]["name"] for tool in calls[0]["tools"]] == ["get_trends"]
    assert len(answer.charts[0].points) == 12 and answer.charts[0].evidence_id == answer.metrics[0].evidence_id
