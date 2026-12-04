import argparse
import json
import logging
from time import perf_counter

from fastapi.testclient import TestClient

from app.agent.config import AgentSettings
from app.agent.evaluation import EvaluationQuota, assess, references
from app.main import create_app

QUESTIONS = (
    "What was total revenue in Q4 2025?",
    "Compare Q4 2025 against Q4 2024.",
    "Why did revenue decline in West in Q4 2025 versus Q4 2024?",
    "Why did profit decrease despite increasing revenue in Q4 2025 versus Q4 2024?",
    "Which products contributed most to revenue growth in 2025 versus 2024?",
    "Which categories experienced unusual discounting in 2025?",
    "Rank customer segments by gross profit change in 2025 versus 2024.",
    "Show monthly revenue trends in 2025.",
    "How many purchasing customers were there in Q2 2025?",
    "Why did profit fall?",
)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run representative Phase 5 questions through the chat endpoint.")
    parser.add_argument("--provider", required=True, choices=["mock", "groq", "gemini", "openai"])
    parser.add_argument("--model")
    parser.add_argument("--limit", type=int, default=len(QUESTIONS), choices=range(1, len(QUESTIONS) + 1))
    parser.add_argument("--start", type=int, default=1, choices=range(1, len(QUESTIONS) + 1))
    parser.add_argument("--timeout", type=float, default=80)
    parser.add_argument("--score", action="store_true", help="Check answers against direct read-only analytics queries.")
    parser.add_argument("--groq-tpm", type=int, default=7500, choices=range(1, 8001), metavar="TOKENS",
                        help="Pace Groq calls against this tokens-per-minute ceiling.")
    args = parser.parse_args()
    if args.start > args.limit:
        parser.error("--start must not exceed --limit")
    changes = {"provider": args.provider, "timeout_seconds": args.timeout,
               "provider_timeout_seconds": min(80, args.timeout), "requests_per_minute": 30}
    if args.model:
        changes["model"] = args.model
    config = AgentSettings(**changes)
    app = create_app(agent_settings=config)
    runtime = app.state.ai
    quota = None
    if not runtime.agent:
        raise SystemExit("The requested provider is disabled or misconfigured.")
    if args.provider == "groq":
        quota = EvaluationQuota(args.groq_tpm)
        runtime.cloud.client.event_hooks["request"].append(quota.before_request)
        runtime.cloud.client.event_hooks["response"].append(quota.after_response)
    with TestClient(app) as client:
        logging.getLogger("httpx2").setLevel(logging.WARNING)
        truth = references(runtime.reader or app.state.analytics_engine) if args.score else None
        for index, question in enumerate(QUESTIONS[args.start - 1:args.limit], start=args.start):
            if quota:
                client.portal.call(quota.room_for, min(4400, args.groq_tpm))
                quota.http_statuses.clear()
                quota.wait_seconds = 0
            start = perf_counter()
            response = client.post("/api/v1/ai/chat", json={"question": question, "stream": True})
            if response.status_code == 200:
                events = [json.loads(line) for line in response.text.splitlines()]
                final = events[-1].get("answer", events[-1])
                tools = [event["tool"]["name"] for event in events if event["type"] == "tool" and event["tool"]["state"] == "completed"]
            else:
                final, tools = {"code": f"http_{response.status_code}"}, []
            row = {"index": index, "question": question, "provider": args.provider,
                   "model": config.model if quota else None, "outcome": final.get("kind", final.get("code", "error")),
                   "latency_ms": round((perf_counter() - start) * 1000), "tools": tools,
                   "usage": final.get("usage"), "summary": final.get("executive_summary"),
                   "evidence_ids": [record["id"] for record in final.get("evidence", [])]}
            if quota:
                row.update(provider_http=quota.http_statuses, quota_wait_ms=round(quota.wait_seconds * 1000))
            if truth:
                row.update(assess(index, final, truth, tools))
            print(json.dumps(row, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    main()
