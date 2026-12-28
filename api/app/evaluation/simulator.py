"""Synthetic telemetry generator for tests and offline evaluation.

Simulates a small request chain (checkout -> payment -> db-service, plus
checkout -> inventory -> db-service) and writes spans, logs and metrics through
the same normalization and storage code as real ingestion. Fault scenarios have
known root causes, which gives labelled data for measuring detection and
root-cause ranking.

Results obtained with this generator describe behaviour on *simulated* traffic.
They are reported as such in BENCHMARKS.md and are not a substitute for
evaluation on production telemetry.
"""

import random
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import ExportMetricsServiceRequest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from sqlalchemy.orm import Session

from app.telemetry import factory, normalize, storage

SERVICES = ("checkout", "payment", "inventory", "db-service")


@dataclass(frozen=True)
class Fault:
    """A failure with a known origin."""

    name: str
    root_service: str
    category: str
    description: str


FAULTS = {
    "db_pool_exhaustion": Fault("db_pool_exhaustion", "db-service", "database", "db-service rejects queries: connection pool exhausted"),
    "bad_deployment": Fault("bad_deployment", "payment", "deployment", "payment release v1.4.0 raises KeyError on every request"),
    "db_latency": Fault("db_latency", "db-service", "database", "db-service queries take ~1.5s longer"),
    "payment_latency": Fault("payment_latency", "payment", "resource", "payment spends ~1.2s longer per request (CPU saturation)"),
    "inventory_errors": Fault("inventory_errors", "inventory", "unknown", "inventory returns HTTP 500 for 60% of requests"),
    "db_unavailable": Fault("db_unavailable", "db-service", "network", "db-service is down: callers get connection refused, no spans from db-service"),
    "checkout_errors": Fault("checkout_errors", "checkout", "unknown", "checkout fails before calling dependencies"),
    "memory_pressure": Fault("memory_pressure", "inventory", "resource", "inventory memory climbs and requests slow down"),
    "queue_backlog": Fault("queue_backlog", "payment", "resource", "payment work queue backs up; latency rises"),
    "traffic_spike": Fault("traffic_spike", "", "none", "5x traffic with no failures (should not open an incident)"),
}


def _ns(ts: datetime) -> int:
    return int(ts.timestamp() * 1e9)


class Simulator:
    def __init__(self, db: Session, org_id, project_id, env_id, *, seed: int = 7, requests_per_bucket: int = 40, bucket_seconds: int = 60) -> None:
        self.db = db
        self.scope = normalize.Scope(str(org_id), str(project_id), str(env_id), max_series=5000)
        self.rng = random.Random(seed)
        self.requests_per_bucket = requests_per_bucket
        self.bucket_seconds = bucket_seconds
        self.order = 0

    # ------------------------------------------------------------ building
    def _call(self, traces, logs, service: str, trace_id: bytes, parent: bytes | None, start: datetime, fault: str | None, ratio: float) -> tuple[float, bool]:
        """Emit the server span (and children) for one service. Returns (duration ms, failed)."""
        rng, self_ms, failed, children_ms = self.rng, self.rng.uniform(4, 12), False, 0.0
        span_id = factory.new_span_id()
        hit = fault is not None and rng.random() < ratio
        message = ""

        if service == "db-service":
            self_ms = rng.uniform(12, 40)
            if hit and fault == "db_pool_exhaustion":
                failed, self_ms = True, rng.uniform(1, 4)
                message = f"PoolExhaustedError: Timeout waiting for DB connection (active=10/10, order_id=ord-{self.order})"
            elif hit and fault == "db_latency":
                self_ms += rng.uniform(1300, 1700)
        elif service == "payment":
            if hit and fault == "bad_deployment":
                failed = True
                message = f"DeploymentRegressionError in v1.4.0: KeyError 'currency_rate' for order_id=ord-{self.order}"
            elif hit and fault in ("payment_latency", "queue_backlog"):
                self_ms += rng.uniform(1000, 1400)
        elif service == "inventory":
            if hit and fault == "inventory_errors":
                failed = True
                message = f"StockLookupError: shard {rng.randint(1, 4)} returned malformed row for sku-{rng.randint(100, 999)}"
            elif hit and fault == "memory_pressure":
                self_ms += rng.uniform(700, 1100)
        elif service == "checkout":
            if hit and fault == "checkout_errors":
                failed = True
                message = f"CartValidationError: cart cart-{rng.randint(1000, 9999)} has inconsistent totals"

        if not failed:
            for callee in {"checkout": ("payment", "inventory"), "payment": ("db-service",), "inventory": ("db-service",)}.get(service, ()):
                client_id = factory.new_span_id()
                child_start = start + timedelta(milliseconds=self_ms / 2 + children_ms)
                if callee == "db-service" and fault == "db_unavailable" and rng.random() < ratio:
                    # The callee never answers: only the caller's client span exists.
                    child_ms, child_failed = rng.uniform(2, 6), True
                    message = f"ConnectError: connection refused calling db-service for order_id=ord-{self.order}"
                else:
                    child_ms, child_failed = self._call(traces, logs, callee, trace_id, client_id, child_start, fault, ratio)
                    if child_failed:
                        message = f"Upstream {callee} failure for order_id=ord-{self.order}: HTTP {503 if callee == 'db-service' else 500}"
                factory.add_span(traces, service, f"POST {callee}", trace_id=trace_id, span_id=client_id, parent_span_id=span_id, start_ns=_ns(child_start),
                                 duration_ms=child_ms + 1, kind=3, error=child_failed, http_status=503 if child_failed else 200, attributes={"server.address": callee})
                children_ms += child_ms + 1
                if child_failed:
                    failed = True
                    break

        duration = self_ms + children_ms
        status = (503 if service == "db-service" else 500 if message and "Upstream" not in message and "Connect" not in message else 502) if failed else 200
        factory.add_span(traces, service, {"checkout": "POST /checkout", "payment": "POST /pay", "inventory": "POST /reserve", "db-service": "POST /query"}[service],
                         trace_id=trace_id, span_id=span_id, parent_span_id=parent, start_ns=_ns(start), duration_ms=duration, kind=2, error=failed,
                         http_status=status, status_message=message if failed else "", version="1.4.0" if service == "payment" and fault == "bad_deployment" else "1.3.0")
        if failed:
            factory.add_log(logs, service, message, severity_number=17, ts_ns=_ns(start + timedelta(milliseconds=duration)), trace_id=trace_id, span_id=span_id)
        elif rng.random() < 0.05:
            factory.add_log(logs, service, f"handled request for order_id=ord-{self.order} in {duration:.0f} ms", ts_ns=_ns(start), trace_id=trace_id, span_id=span_id)
        return duration, failed

    def emit_bucket(self, bucket: datetime, *, fault: str | None = None, ratio: float = 1.0, traffic: float = 1.0, received: datetime | None = None) -> None:
        """Generate and store one bucket of telemetry starting at `bucket`."""
        traces, logs, metrics = ExportTraceServiceRequest(), ExportLogsServiceRequest(), ExportMetricsServiceRequest()
        count = max(1, int(self.requests_per_bucket * traffic * self.rng.uniform(0.9, 1.1)))
        for i in range(count):
            self.order += 1
            start = bucket + timedelta(seconds=self.bucket_seconds * (i + self.rng.random()) / count * 0.98)
            self._call(traces, logs, "checkout", factory.new_trace_id(), None, start, fault, ratio)
        for offset in range(0, self.bucket_seconds, 15):
            ts = _ns(bucket + timedelta(seconds=offset + 1))
            pool = 10 if fault == "db_pool_exhaustion" else self.rng.uniform(2, 5) * min(traffic, 1.8)
            factory.add_gauge(metrics, "db-service", "db_pool_active_connections", pool, ts_ns=ts)
            factory.add_gauge(metrics, "inventory", "process_memory_usage_mb", self.rng.uniform(880, 960) if fault == "memory_pressure" else self.rng.uniform(250, 290), ts_ns=ts)
            factory.add_gauge(metrics, "payment", "work_queue_depth", self.rng.uniform(180, 260) if fault == "queue_backlog" else self.rng.uniform(0, 6), ts_ns=ts)
            factory.add_gauge(metrics, "payment", "process_cpu_utilization", self.rng.uniform(0.93, 0.99) if fault == "payment_latency" else self.rng.uniform(0.15, 0.3) * min(traffic, 2.5), ts_ns=ts)
        received = received or datetime.now(UTC)
        batch = normalize.Batch()
        normalize.normalize_traces(traces, self.scope, received, batch)
        normalize.normalize_logs(logs, self.scope, received, batch)
        normalize.normalize_metrics(metrics, self.scope, received, batch)
        storage.persist(self.db, batch)

    def deployment(self, at: datetime, service: str, version: str) -> None:
        batch = normalize.Batch()
        normalize.normalize_event(
            {"kind": "deployment", "service": service, "version": version, "description": f"Deploy {service} {version}",
             "occurred_at": at.isoformat(), "idempotency_key": f"sim-{service}-{version}-{uuid.uuid4().hex[:6]}"},
            self.scope, datetime.now(UTC), batch,
        )
        storage.persist(self.db, batch)

    def run(self, start: datetime, *, baseline_buckets: int, fault: str | None, fault_buckets: int, recovery_buckets: int = 0, ratio: float = 1.0) -> tuple[datetime, datetime]:
        """Emit baseline, fault and recovery phases. Returns (fault start, fault end)."""
        step = timedelta(seconds=self.bucket_seconds)
        fault_start = start + step * baseline_buckets
        fault_end = fault_start + step * fault_buckets
        if fault == "bad_deployment":
            self.deployment(fault_start - timedelta(seconds=20), "payment", "1.4.0")
        for i in range(baseline_buckets + fault_buckets + recovery_buckets):
            bucket = start + step * i
            in_fault = fault_start <= bucket < fault_end
            if fault == "traffic_spike":
                self.emit_bucket(bucket, traffic=5.0 if in_fault else 1.0)
            else:
                self.emit_bucket(bucket, fault=fault if in_fault else None, ratio=ratio)
        self.db.commit()
        return fault_start, fault_end
