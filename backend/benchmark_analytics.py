import argparse
import json
import math
from statistics import median
from time import perf_counter
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def run_case(base_url, method, path, params, payload, iterations):
    base_path = f"{base_url.rstrip('/')}/api/v1/analytics/{path}"
    url = f"{base_path}?{urlencode(params)}" if params else base_path
    body = json.dumps(payload).encode("utf-8") if payload else None
    headers = {"Content-Type": "application/json"} if body else {}
    timings = []
    for attempt in range(iterations + 1):
        request = Request(url, data=body, method=method, headers=headers)
        start = perf_counter()
        with urlopen(request, timeout=40) as response:
            size = len(response.read())
        elapsed_ms = (perf_counter() - start) * 1000
        if attempt:
            timings.append(elapsed_ms)
    ordered = sorted(timings)
    return {
        "endpoint": f"{method} /{path}", "requests": iterations, "response_bytes": size,
        "p50_ms": round(median(ordered), 2), "p95_ms": round(ordered[math.ceil(.95 * iterations) - 1], 2),
        "min_ms": round(ordered[0], 2), "max_ms": round(ordered[-1], 2),
    }


def main():
    parser = argparse.ArgumentParser(description="Measure local end-to-end analytics HTTP latency.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--iterations", type=int, default=12)
    parser.add_argument("--endpoint", choices=("kpis", "trends", "breakdown", "compare", "investigate"))
    parser.add_argument("--current-start", default="2025-01-01")
    parser.add_argument("--current-end", default="2025-12-31")
    parser.add_argument("--previous-start", default="2024-01-01")
    parser.add_argument("--previous-end", default="2024-12-31")
    args = parser.parse_args()
    if not 1 <= args.iterations <= 1000:
        parser.error("iterations must be between 1 and 1000")

    current = {"start_date": args.current_start, "end_date": args.current_end}
    previous = {"start_date": args.previous_start, "end_date": args.previous_end}
    compare = {"current": current, "previous": previous}
    cases = (
        ("GET", "kpis", current, None),
        ("GET", "trends", current | {"grain": "month"}, None),
        ("GET", "breakdown", current | {"dimension": "region", "previous_start_date": args.previous_start,
                                      "previous_end_date": args.previous_end}, None),
        ("POST", "compare", None, compare),
        ("POST", "investigate", None, compare),
    )
    for method, path, params, payload in cases:
        if args.endpoint is None or args.endpoint == path:
            print(json.dumps(run_case(args.base_url, method, path, params, payload, args.iterations)), flush=True)


if __name__ == "__main__":
    main()
