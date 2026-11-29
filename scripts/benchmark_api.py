"""Run a small, read-only latency check against a locally running API."""

import argparse
import math
import os
import statistics
import time
from collections import Counter
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener
from uuid import UUID


MAX_ITERATIONS = 25
REQUEST_TIMEOUT_SECONDS = 15
ENDPOINTS = (
    "openapi",
    "classes-managed",
    "classes-enrolled",
    "class-tasks",
    "class-analytics",
    "tutor-session",
)


def _uuid(value: str | None, name: str) -> str:
    if value is None:
        raise ValueError(f"--{name.replace('_', '-')} is required for this endpoint")
    try:
        return str(UUID(value))
    except ValueError as error:
        raise ValueError(f"--{name.replace('_', '-')} must be a UUID") from error


def endpoint_path(
    endpoint: str, *, class_id: str | None = None, task_id: str | None = None
) -> str:
    if endpoint == "openapi":
        return "/openapi.json"
    if endpoint == "classes-managed":
        return "/classes/managed"
    if endpoint == "classes-enrolled":
        return "/classes/enrolled"
    if endpoint == "class-tasks":
        return f"/classes/{_uuid(class_id, 'class_id')}/tasks"
    if endpoint == "class-analytics":
        class_uuid = _uuid(class_id, "class_id")
        # Supplying a period filter keeps this read-only benchmark from asking
        # the analytics GET handler to generate a new OpenAI recommendation.
        query = urlencode(
            {
                "start_at": "1970-01-01T00:00:00Z",
                "end_at": "2100-01-01T00:00:00Z",
            }
        )
        return f"/classes/{class_uuid}/analytics?{query}"
    if endpoint == "tutor-session":
        return f"/tasks/{_uuid(task_id, 'task_id')}/tutor-session"
    raise ValueError(f"Unsupported endpoint: {endpoint}")


def percentile(samples: list[float], fraction: float) -> float:
    if not samples:
        raise ValueError("At least one sample is required")
    if not 0 < fraction <= 1:
        raise ValueError("fraction must be greater than 0 and at most 1")
    ordered = sorted(samples)
    return ordered[math.ceil(fraction * len(ordered)) - 1]


def _get_once(opener: object, url: str, token: str | None) -> tuple[int, float, int]:
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = Request(url, headers=headers, method="GET")
    started = time.perf_counter()
    try:
        response = opener.open(request, timeout=REQUEST_TIMEOUT_SECONDS)  # type: ignore[attr-defined]
    except HTTPError as error:
        body_size = len(error.read())
        status_code = error.code
    else:
        with response:
            body_size = len(response.read())
            status_code = response.status
    elapsed_ms = (time.perf_counter() - started) * 1000
    return status_code, elapsed_ms, body_size


def _port(value: str) -> int:
    port = int(value)
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("port must be between 1 and 65535")
    return port


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Measure sequential read-only API latency on 127.0.0.1. "
            "The script never accepts a remote host or sends write requests."
        )
    )
    parser.add_argument("--endpoint", required=True, choices=ENDPOINTS)
    parser.add_argument("--class-id")
    parser.add_argument("--task-id")
    parser.add_argument("--port", type=_port, default=5000)
    parser.add_argument("--iterations", type=int, default=10)
    args = parser.parse_args(argv)
    if not 1 <= args.iterations <= MAX_ITERATIONS:
        parser.error(f"--iterations must be between 1 and {MAX_ITERATIONS}")

    try:
        path = endpoint_path(
            args.endpoint, class_id=args.class_id, task_id=args.task_id
        )
    except ValueError as error:
        parser.error(str(error))

    token = None
    if args.endpoint != "openapi":
        token = os.environ.get("BENCHMARK_BEARER_TOKEN")
        if not token:
            parser.error(
                "set BENCHMARK_BEARER_TOKEN to a short-lived local test token"
            )

    url = f"http://127.0.0.1:{args.port}{path}"
    opener = build_opener(ProxyHandler({}))
    try:
        warmup_status, _, _ = _get_once(opener, url, token)
        results = [_get_once(opener, url, token) for _ in range(args.iterations)]
    except (OSError, URLError) as error:
        reason = getattr(error, "reason", str(error))
        print(
            f"Could not reach the local API at 127.0.0.1:{args.port}: {reason}"
        )
        return 2

    latencies = [result[1] for result in results]
    status_counts = Counter(result[0] for result in results)
    average_bytes = statistics.mean(result[2] for result in results)
    print(
        f"endpoint={args.endpoint} iterations={args.iterations} "
        f"warmup_status={warmup_status} statuses={dict(sorted(status_counts.items()))}"
    )
    print(
        "latency_ms "
        f"mean={statistics.mean(latencies):.2f} "
        f"p50={percentile(latencies, 0.50):.2f} "
        f"p95={percentile(latencies, 0.95):.2f} "
        f"min={min(latencies):.2f} max={max(latencies):.2f} "
        f"mean_response_bytes={average_bytes:.0f}"
    )
    return 0 if all(200 <= result[0] < 300 for result in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())