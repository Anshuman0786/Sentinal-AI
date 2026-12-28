"""Load test of the live ingestion path and query API.

    python -m app.evaluation.loadtest --rate 1000 --duration 60 --out ../eval/results

Against a running stack it: provisions a throwaway account, project and key
through the public API; sends OTLP traces, logs and metrics to the gateway at a
target event rate; waits for the telemetry writer to store everything; then
times the main dashboard queries. It reports what it measured, including
container CPU/memory during the run and table growth. Needs DATABASE_URL to
count stored rows.
"""

import argparse
import asyncio
import json
import math
import platform
import secrets
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import ExportMetricsServiceRequest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from sqlalchemy import text

from app.db import engine
from app.telemetry import factory

PROTO = {"Content-Type": "application/x-protobuf"}
SERVICES = ("gateway", "orders", "billing", "ledger")


def pct(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, max(0, math.ceil(q * len(ordered)) - 1))], 2) if ordered else 0.0


def build_batch(traces_per_request: int) -> tuple[bytes, bytes, bytes, int]:
    """One request of each signal. Returns (traces, logs, metrics, item count)."""
    traces, logs, metrics = ExportTraceServiceRequest(), ExportLogsServiceRequest(), ExportMetricsServiceRequest()
    items = 0
    for _ in range(traces_per_request):
        trace_id, parent = factory.new_trace_id(), None
        for depth, service in enumerate(SERVICES):
            _, span_id = factory.add_span(traces, service, f"POST /{service}", trace_id=trace_id, parent_span_id=parent, duration_ms=40 - depth * 8, http_status=200,
                                          attributes={"http.route": f"/{service}", "tenant.tier": "standard"})
            parent = span_id
            items += 1
        factory.add_log(logs, "orders", f"order ord-{secrets.randbelow(10**6)} accepted in {secrets.randbelow(90) + 10} ms", trace_id=trace_id)
        items += 1
    for service in SERVICES:
        factory.add_gauge(metrics, service, "process_cpu_utilization", 0.2 + secrets.randbelow(20) / 100)
        factory.add_gauge(metrics, service, "work_queue_depth", secrets.randbelow(5))
        items += 2
    return traces.SerializeToString(), logs.SerializeToString(), metrics.SerializeToString(), items


async def provision(api: str) -> dict:
    async with httpx.AsyncClient(base_url=api + "/api/v1", timeout=20) as client:
        email = f"loadtest-{secrets.token_hex(4)}@loadtest.example.com"
        session = (await client.post("/auth/register", json={"email": email, "password": secrets.token_urlsafe(18), "full_name": "Load test", "organization_name": f"loadtest-{secrets.token_hex(3)}", "issue_token": True})).raise_for_status().json()
        headers = {"Authorization": f"Bearer {session['token']}"}
        org = session["memberships"][0]["org_id"]
        project = (await client.post(f"/orgs/{org}/projects", json={"name": "loadtest"}, headers=headers)).raise_for_status().json()
        env = project["environments"][0]["id"]
        key = (await client.post(f"/orgs/{org}/projects/{project['id']}/keys", json={"name": "loadtest", "env_id": env}, headers=headers)).raise_for_status().json()["key"]
        return {"org": org, "project": project["id"], "env": env, "key": key, "headers": headers}


def count_rows(env_id: str) -> dict[str, int]:
    with engine.connect() as conn:
        return {t: conn.execute(text(f"SELECT count(*) FROM {t} WHERE env_id = :e"), {"e": env_id}).scalar() for t in ("spans", "logs", "metric_points")}


def table_bytes() -> int:
    with engine.connect() as conn:
        return int(conn.execute(text(
            "SELECT coalesce(sum(pg_total_relation_size(c.oid)), 0) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind = 'r' AND c.relname ~ '^(spans|logs|metric_points)_(p[0-9]{8}|default)$'"
        )).scalar())


def docker_stats() -> list[dict]:
    try:
        out = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{json .}}"], capture_output=True, text=True, timeout=20, check=False).stdout  # noqa: S603, S607
        rows = [json.loads(line) for line in out.splitlines() if line.strip()]
        return [{"container": r["Name"], "cpu": r["CPUPerc"], "memory": r["MemUsage"]} for r in rows if r["Name"].startswith("sentinelai-")]
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return []


async def run_load(ingest: str, key: str, rate: int, duration: int, traces_per_request: int) -> dict:
    payload = build_batch(traces_per_request)
    items_per_round = payload[3]
    interval = items_per_round / rate
    latencies: list[float] = []
    statuses: dict[int, int] = {}
    sent_items = 0
    headers = {"x-sentinel-key": key, **PROTO}

    async with httpx.AsyncClient(base_url=ingest, timeout=15, limits=httpx.Limits(max_connections=64)) as client:
        async def send_round() -> None:
            nonlocal sent_items
            # Fresh ids every round so nothing is deduplicated away.
            traces, logs, metrics, _ = build_batch(traces_per_request)
            for path, body in (("/v1/traces", traces), ("/v1/logs", logs), ("/v1/metrics", metrics)):
                started = time.perf_counter()
                try:
                    status = (await client.post(path, content=body, headers=headers)).status_code
                except httpx.HTTPError:
                    status = 0
                latencies.append((time.perf_counter() - started) * 1000)
                statuses[status] = statuses.get(status, 0) + 1
                if status != 200:
                    return
            sent_items += items_per_round

        started = time.perf_counter()
        tasks: set[asyncio.Task] = set()
        rounds = 0
        while (elapsed := time.perf_counter() - started) < duration:
            due = int(elapsed / interval) + 1
            while rounds < due:
                task = asyncio.create_task(send_round())
                tasks.add(task)
                task.add_done_callback(tasks.discard)
                rounds += 1
            await asyncio.sleep(min(interval, 0.005))
        if tasks:
            await asyncio.gather(*tasks)
        wall = time.perf_counter() - started
    return {
        "target_events_per_s": rate, "duration_s": round(wall, 1), "accepted_events": sent_items, "accepted_events_per_s": round(sent_items / wall, 1),
        "requests": sum(statuses.values()), "status_counts": {str(k): v for k, v in sorted(statuses.items())},
        "gateway_latency_ms": {"p50": pct(latencies, 0.5), "p95": pct(latencies, 0.95), "p99": pct(latencies, 0.99)},
        "items_per_request_round": items_per_round,
    }


async def time_api(api: str, ws: dict, repeats: int) -> dict:
    env, org = f"/orgs/{ws['org']}/envs/{ws['env']}", f"/orgs/{ws['org']}"
    endpoints = {
        "overview": f"{env}/overview?minutes=15", "services": f"{env}/services?minutes=15", "graph": f"{env}/graph?minutes=15",
        "logs_search": f"{env}/logs?minutes=15&q=accepted&limit=100", "traces_list": f"{env}/traces?minutes=15&limit=50",
        "metric_query": f"{env}/metrics/query?name=service.latency_p95&minutes=15", "incidents": f"{org}/incidents",
    }
    out = {}
    async with httpx.AsyncClient(base_url=api + "/api/v1", timeout=30, headers=ws["headers"]) as client:
        for name, path in endpoints.items():
            timings = []
            for _ in range(repeats):
                started = time.perf_counter()
                (await client.get(path)).raise_for_status()
                timings.append((time.perf_counter() - started) * 1000)
            out[name] = {"p50_ms": pct(timings, 0.5), "p95_ms": pct(timings, 0.95)}
    return out


async def main_async(args) -> dict:
    ws = await provision(args.api)
    bytes_before = table_bytes()
    load_task = asyncio.create_task(run_load(args.ingest, ws["key"], args.rate, args.duration, args.traces_per_request))
    await asyncio.sleep(args.duration / 2)
    stats = await asyncio.to_thread(docker_stats)
    load = await load_task
    send_finished = time.perf_counter()

    expected = load["accepted_events"]
    stored, drained_after = {}, None
    while time.perf_counter() - send_finished < args.drain_timeout:
        stored = await asyncio.to_thread(count_rows, ws["env"])
        if sum(stored.values()) >= expected:
            drained_after = round(time.perf_counter() - send_finished, 1)
            break
        await asyncio.sleep(1)
    total_stored = sum(stored.values())
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "hardware": {"machine": platform.machine(), "system": platform.platform(), "cpus": __import__("os").cpu_count()},
        "workload": {"services": len(SERVICES), "spans_per_trace": len(SERVICES), "traces_per_request": args.traces_per_request,
                     "note": "Synthetic OTLP traffic from one client process on the same machine as the stack; one gateway, one writer, one pipeline worker."},
        "ingest": load,
        "storage": {
            "rows_stored": stored, "rows_stored_total": total_stored, "rows_expected": expected, "all_stored": total_stored >= expected,
            "seconds_to_drain_after_last_send": drained_after,
            "end_to_end_events_per_s": round(total_stored / (load["duration_s"] + (drained_after or args.drain_timeout)), 1),
            "table_growth_bytes": table_bytes() - bytes_before,
            "bytes_per_event": round((table_bytes() - bytes_before) / total_stored, 1) if total_stored else None,
        },
        "containers_mid_run": stats,
        "api_latency": await time_api(args.api, ws, args.api_repeats),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--api", default="http://localhost:8000")
    parser.add_argument("--ingest", default="http://localhost:4318")
    parser.add_argument("--rate", type=int, default=1000, help="target telemetry events per second (spans + logs + metric points)")
    parser.add_argument("--duration", type=int, default=60)
    parser.add_argument("--traces-per-request", type=int, default=8)
    parser.add_argument("--drain-timeout", type=int, default=120)
    parser.add_argument("--api-repeats", type=int, default=40)
    parser.add_argument("--out", default="../eval/results")
    args = parser.parse_args()
    result = asyncio.run(main_async(args))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"loadtest-{args.rate}eps-{datetime.now(UTC):%Y%m%dT%H%M%SZ}.json"
    path.write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))
    print(f"\nwrote {path}")


if __name__ == "__main__":
    main()
