"""Verify the public static site, API, PostgreSQL results, and one Groq call."""

import argparse
import json
from decimal import Decimal
from time import monotonic, sleep
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


def origin(value: str, suffix: str) -> str:
    parts = urlsplit(value.rstrip("/"))
    if (parts.scheme != "https" or not parts.hostname or not parts.hostname.endswith(suffix)
            or parts.netloc != parts.hostname or parts.path or parts.query or parts.fragment):
        raise ValueError(f"Provide the HTTPS origin on {suffix}.")
    return f"https://{parts.hostname}"


def request(url, *, allowed_origin=None, payload=None, timeout=12):
    headers = {"Accept": "application/json"}
    if allowed_origin:
        headers["Origin"] = allowed_origin
    if payload is not None:
        headers["Content-Type"] = "application/json"
    body = json.dumps(payload).encode() if payload is not None else None
    with urlopen(Request(url, data=body, headers=headers), timeout=timeout) as response:
        content = response.read(2_000_001)
        if response.url != url or len(content) > 2_000_000:
            raise ValueError("A deployment endpoint redirected or exceeded the response limit.")
        if allowed_origin and response.headers["Access-Control-Allow-Origin"] != allowed_origin:
            raise ValueError("The API did not allow the exact Vercel production origin.")
        return content


def verify(frontend: str, backend: str) -> dict:
    for path in ("/", "/analyst", "/investigation"):
        if b"InsightForge AI" not in request(frontend + path):
            raise ValueError(f"The Vercel SPA route {path} did not return the application.")
    api = backend + "/api/v1"
    deadline = monotonic() + 90
    while True:
        try:
            if json.loads(request(api + "/live", allowed_origin=frontend)) == {"status": "alive"}:
                break
        except (OSError, URLError, json.JSONDecodeError):
            pass
        if monotonic() >= deadline:
            raise ValueError("Render did not become ready within the smoke-test window.")
        sleep(5)
    if json.loads(request(api + "/health", allowed_origin=frontend)) != {"status": "healthy"}:
        raise ValueError("The API could not verify its Neon connection.")

    snapshot = json.loads(request(api + "/analytics/kpis?start_date=2025-01-01&end_date=2025-12-31", allowed_origin=frontend))
    revenue = Decimal(snapshot["metrics"]["revenue"])
    if revenue <= 0:
        raise ValueError("The expected synthetic retail dataset is empty.")
    status = json.loads(request(api + "/ai/status", allowed_origin=frontend))
    if status["default_mode"] != "verified" or not status["verified"] or status["provider"] != "groq" or not status["text_to_sql"]:
        raise ValueError("Verified analysis and Groq SQL are not both configured.")
    question = {"question": "What was total revenue in 2025?"}
    verified = json.loads(request(api + "/ai/chat", allowed_origin=frontend, payload=question, timeout=45))
    assisted = json.loads(request(api + "/ai/chat", allowed_origin=frontend, payload=question | {"query_mode": "sql"}, timeout=45))
    for answer in (verified, assisted):
        if answer["kind"] != "answer" or Decimal(answer["sql_result"]["rows"][0][0]) != revenue:
            raise ValueError("The analyst result did not reconcile with the dashboard KPI.")
    if verified["usage"]["provider_calls"] != 0 or assisted["usage"]["usage_source"] != "reported":
        raise ValueError("The model-free default or real hosted call did not verify.")
    return {"frontend_routes": 3, "render": "alive", "neon": "healthy", "cors": "verified",
            "verified_provider_calls": 0, "groq_provider_calls": assisted["usage"]["provider_calls"],
            "groq_reported_tokens": assisted["usage"]["input_tokens"] + assisted["usage"]["output_tokens"]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("frontend", help="Public Vercel origin")
    parser.add_argument("backend", help="Public Render origin")
    args = parser.parse_args()
    try:
        print(json.dumps(verify(origin(args.frontend, ".vercel.app"), origin(args.backend, ".onrender.com")), indent=2))
    except (ValueError, OSError, URLError, KeyError, TypeError) as error:
        parser.exit(1, f"Deployment verification stopped: {error}\n")


if __name__ == "__main__":
    main()
