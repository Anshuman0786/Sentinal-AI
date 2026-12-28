"""Environment-scoped telemetry: overview, services, dependency graph, metrics, logs, traces, anomalies.

Every query is bound to an environment that `ctx.environment()` has verified
belongs to the caller's organization, and raw telemetry queries additionally
filter on `org_id`.
"""

import base64
import json
import uuid
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text

from app.audit import audit
from app.config import settings
from app.correlation.graph import EXTERNAL_PREFIX, load_graph
from app.deps import Developer, Org
from app.models import EVENT_KINDS, Anomaly, EnvironmentState, FaultLabel, Incident, OperationalEvent, Project, Service, utcnow
from app.routers.common import Page, TimeRange, iso
from app.security.redaction import redact_text

router = APIRouter(prefix="/orgs/{org_id}/envs/{env_id}", tags=["telemetry"])
Range = Annotated[TimeRange, Depends()]
BUILTIN_METRICS = {
    "service.request_rate": ("request_count::float / bucket_seconds", "req/s", "sum"),
    "service.error_rate": ("CASE WHEN request_count > 0 THEN error_count::float / request_count END", "ratio", "avg"),
    "service.latency_p50": ("p50_ms", "ms", "avg"),
    "service.latency_p95": ("p95_ms", "ms", "max"),
    "service.latency_p99": ("p99_ms", "ms", "max"),
    "service.log_error_rate": ("log_error_count::float / bucket_seconds", "logs/s", "sum"),
}


def _cursor_encode(*parts) -> str:
    return base64.urlsafe_b64encode(json.dumps([str(p) for p in parts]).encode()).decode()


def _cursor_decode(cursor: str) -> list[str]:
    try:
        return json.loads(base64.urlsafe_b64decode(cursor.encode()))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(422, "Invalid cursor") from exc


def _health(open_anomalies: list[Anomaly], last_seen: datetime | None, now: datetime) -> str:
    failures = [a for a in open_anomalies if a.kind == "failure"]
    if any(a.severity in ("high", "critical") for a in failures):
        return "failing"
    if failures:
        return "degraded"
    if last_seen is None or last_seen < now - timedelta(minutes=10):
        return "no_data"
    return "healthy"


def _service_rows(ctx, env_id: uuid.UUID, rng: TimeRange) -> list[dict]:
    now = utcnow()
    stats = {
        r.service: r
        for r in ctx.db.execute(
            text(
                "SELECT service, sum(request_count) AS requests, sum(error_count) AS errors, max(p95_ms) AS p95, "
                "       sum(p50_ms * request_count) / nullif(sum(request_count) FILTER (WHERE p50_ms IS NOT NULL), 0) AS p50, max(p99_ms) AS p99 "
                "FROM service_stats WHERE env_id = :env AND bucket >= :start AND bucket < :end GROUP BY service"
            ),
            {"env": env_id, "start": rng.start, "end": rng.end},
        )
    }
    open_by_service: dict[str, list[Anomaly]] = {}
    for a in ctx.db.scalars(select(Anomaly).where(Anomaly.env_id == env_id, Anomaly.ended_at.is_(None), Anomaly.suppressed.is_(False))):
        open_by_service.setdefault(a.service, []).append(a)
    seconds = (rng.end - rng.start).total_seconds()
    rows = []
    for svc in ctx.db.scalars(select(Service).where(Service.env_id == env_id, Service.org_id == ctx.org.id).order_by(Service.name)):
        s = stats.get(svc.name)
        requests = int(s.requests) if s else 0
        rows.append({
            "name": svc.name, "version": svc.version, "first_seen_at": iso(svc.first_seen_at), "last_seen_at": iso(svc.last_seen_at),
            "health": _health(open_by_service.get(svc.name, []), svc.last_seen_at, now),
            "open_anomalies": len([a for a in open_by_service.get(svc.name, []) if a.kind == "failure"]),
            "request_rate": round(requests / seconds, 4) if seconds else 0.0,
            "error_rate": round(int(s.errors) / requests, 4) if s and requests else None,
            "p50_ms": round(float(s.p50), 2) if s and s.p50 is not None else None,
            "p95_ms": round(float(s.p95), 2) if s and s.p95 is not None else None,
            "p99_ms": round(float(s.p99), 2) if s and s.p99 is not None else None,
            "requests": requests,
        })
    return rows


@router.get("/overview")
def overview(env_id: uuid.UUID, ctx: Org, rng: Range):
    env = ctx.environment(env_id)
    db, step = ctx.db, rng.step_seconds
    services = _service_rows(ctx, env.id, rng)
    series = db.execute(
        text(
            "SELECT to_timestamp(floor(extract(epoch FROM bucket) / :step) * :step) AS bts, sum(request_count) AS requests, "
            "       sum(error_count) AS errors, max(p95_ms) AS p95, max(p99_ms) AS p99, "
            "       sum(p50_ms * request_count) / nullif(sum(request_count) FILTER (WHERE p50_ms IS NOT NULL), 0) AS p50, sum(log_count) AS logs "
            "FROM service_stats WHERE env_id = :env AND bucket >= :start AND bucket < :end GROUP BY 1 ORDER BY 1"
        ),
        {"env": env.id, "start": rng.start, "end": rng.end, "step": step},
    ).all()
    incidents = db.execute(
        select(Incident.status, Incident.severity, func.count()).where(Incident.env_id == env.id, Incident.merged_into_id.is_(None)).group_by(Incident.status, Incident.severity)
    ).all()
    active = sum(n for status, _sev, n in incidents if status != "resolved")
    critical = sum(n for status, sev, n in incidents if status != "resolved" and sev == "critical")
    trend = db.execute(
        text(
            "SELECT date_trunc('day', started_at) AS day, count(*) AS total, count(*) FILTER (WHERE severity IN ('high', 'critical')) AS severe "
            "FROM incidents WHERE env_id = :env AND merged_into_id IS NULL AND started_at >= now() - interval '14 days' GROUP BY 1 ORDER BY 1"
        ),
        {"env": env.id},
    ).all()
    recent = db.scalars(select(Anomaly).where(Anomaly.env_id == env.id, Anomaly.suppressed.is_(False)).order_by(Anomaly.started_at.desc()).limit(8)).all()
    state = db.get(EnvironmentState, env.id)
    requests, errors = sum(int(r.requests) for r in series), sum(int(r.errors) for r in series)
    seconds = (rng.end - rng.start).total_seconds()
    health = {h: len([s for s in services if s["health"] == h]) for h in ("healthy", "degraded", "failing", "no_data")}
    return {
        "environment": {"id": str(env.id), "name": env.name, "kind": env.kind},
        "incidents": {"active": active, "critical": critical, "resolved": sum(n for status, _s, n in incidents if status == "resolved")},
        "services": health,
        "request_rate": round(requests / seconds, 4),
        "error_rate": round(errors / requests, 4) if requests else None,
        "latency": {
            "p50_ms": next((round(float(r.p50), 1) for r in reversed(series) if r.p50 is not None), None),
            "p95_ms": next((round(float(r.p95), 1) for r in reversed(series) if r.p95 is not None), None),
            "p99_ms": next((round(float(r.p99), 1) for r in reversed(series) if r.p99 is not None), None),
        },
        "ingestion": {
            "first_event_at": iso(state.first_event_at) if state else None,
            "last_event_at": iso(state.last_event_at) if state else None,
            "connected": bool(state and state.last_event_at and state.last_event_at > utcnow() - timedelta(minutes=5)),
            "last_processed_bucket": iso(state.last_rollup_bucket) if state else None,
        },
        "step_seconds": step,
        "series": [
            {"t": iso(r.bts), "request_rate": round(int(r.requests) / step, 4), "error_rate": round(int(r.errors) / int(r.requests), 4) if r.requests else None,
             "p50_ms": float(r.p50) if r.p50 is not None else None, "p95_ms": float(r.p95) if r.p95 is not None else None,
             "p99_ms": float(r.p99) if r.p99 is not None else None, "log_rate": round(int(r.logs) / step, 4)}
            for r in series
        ],
        "incident_trend": [{"day": r.day.date().isoformat(), "total": int(r.total), "severe": int(r.severe)} for r in trend],
        "recent_anomalies": [_anomaly_out(a) for a in recent],
    }


@router.get("/services")
def list_services(env_id: uuid.UUID, ctx: Org, rng: Range):
    return {"items": _service_rows(ctx, ctx.environment(env_id).id, rng)}


@router.get("/services/{name}")
def service_detail(env_id: uuid.UUID, name: str, ctx: Org, rng: Range):
    env = ctx.environment(env_id)
    summary = next((s for s in _service_rows(ctx, env.id, rng) if s["name"] == name), None)
    if summary is None:
        raise HTTPException(404, "Service not found")
    step = rng.step_seconds
    series = ctx.db.execute(
        text(
            "SELECT to_timestamp(floor(extract(epoch FROM bucket) / :step) * :step) AS bts, sum(request_count) AS requests, sum(error_count) AS errors, "
            "       max(p95_ms) AS p95, max(p99_ms) AS p99, avg(p50_ms) AS p50, sum(log_error_count) AS log_errors "
            "FROM service_stats WHERE env_id = :env AND service = :svc AND bucket >= :start AND bucket < :end GROUP BY 1 ORDER BY 1"
        ),
        {"env": env.id, "svc": name, "start": rng.start, "end": rng.end, "step": step},
    ).all()
    graph = load_graph(ctx.db, env.id, rng.start, rng.end)
    anomalies = ctx.db.scalars(select(Anomaly).where(Anomaly.env_id == env.id, Anomaly.service == name).order_by(Anomaly.started_at.desc()).limit(20)).all()
    return {
        **summary,
        "upstream": sorted(graph.callers.get(name, ())),
        "downstream": sorted(graph.callees.get(name, ())),
        "step_seconds": step,
        "series": [
            {"t": iso(r.bts), "request_rate": round(int(r.requests) / step, 4), "error_rate": round(int(r.errors) / int(r.requests), 4) if r.requests else None,
             "p50_ms": float(r.p50) if r.p50 is not None else None, "p95_ms": float(r.p95) if r.p95 is not None else None,
             "p99_ms": float(r.p99) if r.p99 is not None else None, "log_error_rate": round(int(r.log_errors) / step, 4)}
            for r in series
        ],
        "anomalies": [_anomaly_out(a) for a in anomalies],
    }


@router.get("/graph")
def dependency_graph(env_id: uuid.UUID, ctx: Org, rng: Range):
    """Observed service dependencies. `observed: false` marks dependencies inferred from client spans only."""
    env = ctx.environment(env_id)
    services = {s["name"]: s for s in _service_rows(ctx, env.id, rng)}
    graph = load_graph(ctx.db, env.id, rng.start, rng.end)
    seconds = (rng.end - rng.start).total_seconds()
    nodes = []
    for name in sorted(set(services) | graph.nodes):
        info = services.get(name)
        external = name.startswith(EXTERNAL_PREFIX)
        nodes.append({
            "id": name, "label": name[len(EXTERNAL_PREFIX):] if external else name, "observed": info is not None,
            "health": info["health"] if info else "unknown", "request_rate": info["request_rate"] if info else None,
            "error_rate": info["error_rate"] if info else None, "p95_ms": info["p95_ms"] if info else None,
        })
    edges = [
        {"source": e.caller, "target": e.callee, "observed": e.observed and e.callee in services, "calls": e.calls,
         "call_rate": round(e.calls / seconds, 4), "error_rate": round(e.error_rate, 4), "avg_ms": round(e.avg_ms, 2)}
        for e in sorted(graph.edges, key=lambda e: (e.caller, e.callee))
    ]
    return {"nodes": nodes, "edges": edges}


# ----------------------------------------------------------------- metrics
@router.get("/metrics/names")
def metric_names(env_id: uuid.UUID, ctx: Org):
    env = ctx.environment(env_id)
    rows = ctx.db.execute(
        text("SELECT name, kind, unit, array_agg(DISTINCT service) AS services, count(*) AS series FROM metric_series WHERE env_id = :env AND org_id = :org GROUP BY name, kind, unit ORDER BY name LIMIT 1000"),
        {"env": env.id, "org": ctx.org.id},
    ).all()
    builtin = [{"name": n, "kind": "builtin", "unit": unit, "services": [], "series": 0} for n, (_e, unit, _a) in BUILTIN_METRICS.items()]
    return {"items": builtin + [{"name": r.name, "kind": r.kind, "unit": r.unit, "services": r.services, "series": int(r.series)} for r in rows]}


@router.get("/metrics/query")
def metric_query(env_id: uuid.UUID, ctx: Org, rng: Range, name: str = Query(max_length=255), service: str | None = Query(default=None, max_length=128)):
    """One series per service for a metric, bucketed to at most ~120 points."""
    env = ctx.environment(env_id)
    step = rng.step_seconds
    params = {"env": env.id, "org": ctx.org.id, "start": rng.start, "end": rng.end, "step": step, "svc": service, "name": name}
    bucket = "to_timestamp(floor(extract(epoch FROM {c}) / :step) * :step)"
    if name in BUILTIN_METRICS:
        expr, unit, agg = BUILTIN_METRICS[name]
        outer = "avg" if agg != "max" else "max"
        rows = ctx.db.execute(
            text(
                f"SELECT service, {bucket.format(c='bucket')} AS bts, {outer}({expr}) AS v FROM service_stats "
                "WHERE env_id = :env AND org_id = :org AND bucket >= :start AND bucket < :end AND (CAST(:svc AS text) IS NULL OR service = :svc) GROUP BY 1, 2 ORDER BY 2"
            ),
            params,
        ).all()
    else:
        unit = ctx.db.execute(text("SELECT unit FROM metric_series WHERE env_id = :env AND org_id = :org AND name = :name LIMIT 1"), params).scalar()
        if unit is None:
            raise HTTPException(404, "Metric not found")
        rows = ctx.db.execute(
            text(
                f"SELECT s.service, {bucket.format(c='r.bucket')} AS bts, "
                "       CASE WHEN bool_or(s.kind = 'sum' AND s.monotonic) THEN sum(r.value) ELSE avg(r.value) END AS v "
                "FROM metric_rollups r JOIN metric_series s ON s.id = r.series_id "
                "WHERE r.env_id = :env AND s.org_id = :org AND s.name = :name AND r.bucket >= :start AND r.bucket < :end "
                "AND (CAST(:svc AS text) IS NULL OR s.service = :svc) GROUP BY 1, 2 ORDER BY 2"
            ),
            params,
        ).all()
    series: dict[str, list] = {}
    for r in rows:
        if r.v is not None:
            series.setdefault(r.service, []).append({"t": iso(r.bts), "v": round(float(r.v), 6)})
    return {"name": name, "unit": unit, "step_seconds": step, "series": [{"service": k, "points": v} for k, v in sorted(series.items())]}


# -------------------------------------------------------------------- logs
@router.get("/logs")
def search_logs(
    env_id: uuid.UUID, ctx: Org, rng: Range,
    service: str | None = Query(default=None, max_length=128),
    min_severity: int = Query(default=0, ge=0, le=24),
    q: str | None = Query(default=None, max_length=200, description="Full-text search over the log body"),
    trace_id: str | None = Query(default=None, pattern="^[0-9a-f]{32}$"),
    limit: int = Query(default=100, ge=1, le=500),
    cursor: str | None = None,
):
    env = ctx.environment(env_id)
    where = ["env_id = :env", "org_id = :org", "ts >= :start", "ts < :end", "severity_number >= :sev"]
    params: dict = {"env": env.id, "org": ctx.org.id, "start": rng.start, "end": rng.end, "sev": min_severity, "limit": limit + 1}
    if service:
        where.append("service = :svc")
        params["svc"] = service
    if trace_id:
        where.append("trace_id = :trace")
        params["trace"] = trace_id
    if q and q.strip():
        where.append("to_tsvector('simple', body) @@ websearch_to_tsquery('simple', :q)")
        params["q"] = q.strip()
    if cursor:
        ts, log_id = _cursor_decode(cursor)
        where.append("(ts, log_id) < (CAST(:cts AS timestamptz), CAST(:cid AS uuid))")
        params.update(cts=ts, cid=log_id)
    rows = ctx.db.execute(
        text(f"SELECT log_id, ts, service, severity, severity_number, body, trace_id, span_id, attributes FROM logs WHERE {' AND '.join(where)} ORDER BY ts DESC, log_id DESC LIMIT :limit"),
        params,
    ).all()
    page = rows[:limit]
    return {
        "items": [
            {"id": str(r.log_id), "ts": iso(r.ts), "service": r.service, "severity": r.severity, "severity_number": r.severity_number,
             "body": r.body, "trace_id": r.trace_id, "span_id": r.span_id, "attributes": r.attributes}
            for r in page
        ],
        "next_cursor": _cursor_encode(page[-1].ts.isoformat(), page[-1].log_id) if len(rows) > limit else None,
    }


# ------------------------------------------------------------------ traces
@router.get("/traces")
def list_traces(
    env_id: uuid.UUID, ctx: Org, rng: Range,
    service: str | None = Query(default=None, max_length=128),
    errors_only: bool = False,
    min_duration_ms: float = Query(default=0, ge=0),
    sort: str = Query(default="recent", pattern="^(recent|slowest)$"),
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = None,
):
    """Entry spans (requests) with whether anything in their trace failed."""
    env = ctx.environment(env_id)
    where = ["s.env_id = :env", "s.org_id = :org", "s.start_time >= :start", "s.start_time < :end", "s.duration_ms >= :min_ms",
             "(s.parent_span_id IS NULL OR s.kind = 2)"]
    params: dict = {"env": env.id, "org": ctx.org.id, "start": rng.start, "end": rng.end, "min_ms": min_duration_ms, "limit": limit + 1}
    if service:
        where.append("s.service = :svc")
        params["svc"] = service
    else:
        where.append("s.parent_span_id IS NULL")
    if errors_only:
        where.append("EXISTS (SELECT 1 FROM spans e WHERE e.env_id = s.env_id AND e.trace_id = s.trace_id AND e.is_error)")
    if cursor and sort == "recent":
        ts, span_id = _cursor_decode(cursor)
        where.append("(s.start_time, s.span_id) < (CAST(:cts AS timestamptz), :cid)")
        params.update(cts=ts, cid=span_id)
    order = "s.start_time DESC, s.span_id DESC" if sort == "recent" else "s.duration_ms DESC"
    rows = ctx.db.execute(
        text(
            "SELECT s.trace_id, s.span_id, s.service, s.name, s.start_time, s.duration_ms, s.http_status, s.is_error, t.span_count, t.services, t.has_error "
            f"FROM spans s, LATERAL (SELECT count(*) AS span_count, count(DISTINCT x.service) AS services, bool_or(x.is_error) AS has_error "
            f"                       FROM spans x WHERE x.env_id = s.env_id AND x.trace_id = s.trace_id) t "
            f"WHERE {' AND '.join(where)} ORDER BY {order} LIMIT :limit"
        ),
        params,
    ).all()
    page = rows[:limit]
    return {
        "items": [
            {"trace_id": r.trace_id, "root_service": r.service, "root_name": r.name, "start_time": iso(r.start_time), "duration_ms": round(r.duration_ms, 2),
             "http_status": r.http_status, "has_error": bool(r.has_error), "span_count": int(r.span_count), "service_count": int(r.services)}
            for r in page
        ],
        "next_cursor": _cursor_encode(page[-1].start_time.isoformat(), page[-1].span_id) if sort == "recent" and len(rows) > limit else None,
    }


@router.get("/traces/{trace_id}")
def get_trace(env_id: uuid.UUID, ctx: Org, trace_id: str):
    env = ctx.environment(env_id)
    if len(trace_id) != 32:
        raise HTTPException(404, "Trace not found")
    spans = ctx.db.execute(
        text(
            "SELECT span_id, parent_span_id, service, name, kind, start_time, end_time, duration_ms, status, status_message, http_status, is_error, attributes, events "
            "FROM spans WHERE env_id = :env AND org_id = :org AND trace_id = :trace ORDER BY start_time LIMIT 1000"
        ),
        {"env": env.id, "org": ctx.org.id, "trace": trace_id},
    ).all()
    if not spans:
        raise HTTPException(404, "Trace not found")
    logs = ctx.db.execute(
        text("SELECT log_id, ts, service, severity, body, span_id FROM logs WHERE env_id = :env AND org_id = :org AND trace_id = :trace ORDER BY ts LIMIT 200"),
        {"env": env.id, "org": ctx.org.id, "trace": trace_id},
    ).all()
    start = min(s.start_time for s in spans)
    return {
        "trace_id": trace_id, "start_time": iso(start), "duration_ms": round((max(s.end_time for s in spans) - start).total_seconds() * 1000, 2),
        "services": sorted({s.service for s in spans}),
        "spans": [
            {"span_id": s.span_id, "parent_span_id": s.parent_span_id, "service": s.service, "name": s.name, "kind": s.kind,
             "start_time": iso(s.start_time), "offset_ms": round((s.start_time - start).total_seconds() * 1000, 3), "duration_ms": round(s.duration_ms, 3),
             "is_error": s.is_error, "status_message": s.status_message, "http_status": s.http_status, "attributes": s.attributes, "events": s.events or []}
            for s in spans
        ],
        "logs": [{"id": str(r.log_id), "ts": iso(r.ts), "service": r.service, "severity": r.severity, "body": r.body, "span_id": r.span_id} for r in logs],
    }


@router.get("/live")
def live_tail(env_id: uuid.UUID, ctx: Org, since: datetime | None = None, limit: int = Query(default=60, ge=1, le=200)):
    """Most recent telemetry for the live view. Poll with `since` set to the previous response's `now`."""
    env = ctx.environment(env_id)
    now = utcnow()
    since = max(since or now - timedelta(seconds=60), now - timedelta(minutes=15))
    params = {"env": env.id, "org": ctx.org.id, "since": since, "limit": limit}
    logs = ctx.db.execute(text("SELECT log_id, ts, service, severity, body, trace_id FROM logs WHERE env_id = :env AND org_id = :org AND ts > :since ORDER BY ts DESC LIMIT :limit"), params).all()
    spans = ctx.db.execute(
        text("SELECT trace_id, span_id, start_time, service, name, duration_ms, is_error, http_status FROM spans WHERE env_id = :env AND org_id = :org AND start_time > :since AND kind IN (2, 5) ORDER BY start_time DESC LIMIT :limit"),
        params,
    ).all()
    counts = ctx.db.execute(
        text(
            "SELECT (SELECT count(*) FROM spans WHERE env_id = :env AND start_time > :since) AS spans, "
            "       (SELECT count(*) FROM logs WHERE env_id = :env AND ts > :since) AS logs, "
            "       (SELECT count(*) FROM metric_points WHERE env_id = :env AND ts > :since) AS points"
        ),
        params,
    ).one()
    return {
        "now": iso(now), "since": iso(since), "counts": {"spans": int(counts.spans), "logs": int(counts.logs), "metric_points": int(counts.points)},
        "logs": [{"id": str(r.log_id), "ts": iso(r.ts), "service": r.service, "severity": r.severity, "body": r.body[:500], "trace_id": r.trace_id} for r in logs],
        "spans": [{"trace_id": r.trace_id, "span_id": r.span_id, "ts": iso(r.start_time), "service": r.service, "name": r.name, "duration_ms": round(r.duration_ms, 2), "is_error": r.is_error, "http_status": r.http_status} for r in spans],
    }


# --------------------------------------------------------------- anomalies
def _anomaly_out(a: Anomaly) -> dict:
    return {
        "id": str(a.id), "service": a.service, "signal": a.signal, "kind": a.kind, "detector": a.detector, "model_version": a.model_version,
        "severity": a.severity, "score": round(a.score, 4), "value": a.value, "baseline": a.baseline, "deviation": a.deviation,
        "started_at": iso(a.started_at), "last_seen_at": iso(a.last_seen_at), "ended_at": iso(a.ended_at), "status": "open" if a.ended_at is None else "closed",
        "incident_id": str(a.incident_id) if a.incident_id else None, "suppressed": a.suppressed, "details": a.details,
    }


class AnomalyPage(Page):
    items: list[dict]


@router.get("/anomalies", response_model=AnomalyPage)
def list_anomalies(
    env_id: uuid.UUID, ctx: Org,
    status: str | None = Query(default=None, pattern="^(open|closed)$"),
    kind: str | None = Query(default=None, max_length=24),
    service: str | None = Query(default=None, max_length=128),
    detector: str | None = Query(default=None, max_length=32),
    limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0),
):
    env = ctx.environment(env_id)
    where = [Anomaly.env_id == env.id, Anomaly.org_id == ctx.org.id]
    if status:
        where.append(Anomaly.ended_at.is_(None) if status == "open" else Anomaly.ended_at.is_not(None))
    for column, value in ((Anomaly.kind, kind), (Anomaly.service, service), (Anomaly.detector, detector)):
        if value:
            where.append(column == value)
    total = ctx.db.scalar(select(func.count()).select_from(Anomaly).where(*where))
    rows = ctx.db.scalars(select(Anomaly).where(*where).order_by(Anomaly.started_at.desc()).limit(limit).offset(offset)).all()
    return AnomalyPage(total=total, limit=limit, offset=offset, items=[_anomaly_out(a) for a in rows])


class FalsePositiveIn(BaseModel):
    mute_hours: int = Field(default=24, ge=0, le=24 * 30)
    note: str = Field(default="", max_length=500)


@router.post("/anomalies/{anomaly_id}/false-positive")
def mark_false_positive(env_id: uuid.UUID, anomaly_id: uuid.UUID, body: FalsePositiveIn, ctx: Developer, request: Request):
    """Close an anomaly as a false positive and mute the same signal for a while."""
    env = ctx.environment(env_id)
    anomaly = ctx.get(Anomaly, anomaly_id, "Anomaly")
    if anomaly.env_id != env.id:
        raise HTTPException(404, "Anomaly not found")
    now = utcnow()
    anomaly.suppressed, anomaly.ended_at = True, anomaly.ended_at or now
    anomaly.details = {**anomaly.details, "muted_until": (now + timedelta(hours=body.mute_hours)).isoformat(), "false_positive_note": body.note, "marked_by": str(ctx.user.id)}
    if anomaly.incident_id:
        incident = ctx.db.get(Incident, anomaly.incident_id)
        incident.analysis_version += 1  # re-rank without this signal
        incident.updated_at = now
        from app.correlation.engine import add_event

        add_event(ctx.db, incident, "anomaly_dismissed", f"{ctx.user.full_name} marked {anomaly.service} {anomaly.signal} as a false positive", actor_id=ctx.user.id)
    audit(ctx.db, "anomaly.false_positive", request=request, user_id=ctx.user.id, org_id=ctx.org.id, target_type="anomaly", target_id=anomaly.id)
    ctx.db.commit()
    return _anomaly_out(anomaly)


# ----------------------------------------------------------------- events
class EventIn(BaseModel):
    kind: str = Field(pattern="^(" + "|".join(EVENT_KINDS) + ")$")
    service: str | None = Field(default=None, max_length=128)
    version: str | None = Field(default=None, max_length=64)
    description: str = Field(default="", max_length=2000)
    occurred_at: datetime | None = None


def _event_out(e: OperationalEvent) -> dict:
    return {"id": str(e.id), "kind": e.kind, "service": e.service, "version": e.version, "description": e.description,
            "source": e.source, "occurred_at": iso(e.occurred_at), "attributes": e.attributes}


@router.get("/events")
def list_events(env_id: uuid.UUID, ctx: Org, rng: Range, limit: int = Query(default=100, ge=1, le=500)):
    env = ctx.environment(env_id)
    rows = ctx.db.scalars(
        select(OperationalEvent).where(OperationalEvent.env_id == env.id, OperationalEvent.org_id == ctx.org.id,
                                       OperationalEvent.occurred_at >= rng.start, OperationalEvent.occurred_at < rng.end)
        .order_by(OperationalEvent.occurred_at.desc()).limit(limit)
    ).all()
    return {"items": [_event_out(e) for e in rows]}


@router.post("/events", status_code=201)
def record_event(env_id: uuid.UUID, body: EventIn, ctx: Developer, request: Request):
    """Record a deployment or operational change by hand (CI systems use POST /v1/events on the ingest endpoint)."""
    env = ctx.environment(env_id)
    event = OperationalEvent(
        org_id=ctx.org.id, project_id=env.project_id, env_id=env.id, kind=body.kind, service=body.service, version=body.version,
        description=redact_text(body.description), attributes={"recorded_by": str(ctx.user.id)}, source="dashboard",
        dedupe_key=f"manual:{uuid.uuid4().hex}", occurred_at=body.occurred_at or utcnow(),
    )
    ctx.db.add(event)
    audit(ctx.db, "event.recorded", request=request, user_id=ctx.user.id, org_id=ctx.org.id, target_type="operational_event", target_id=event.id)
    ctx.db.commit()
    return _event_out(event)


@router.get("/bucket")
def bucket_info(env_id: uuid.UUID, ctx: Org):
    ctx.environment(env_id)
    return _bucket_info()


def _bucket_info():
    """Aggregation resolution used by the pipeline (drives chart granularity and detection latency)."""
    return {"bucket_seconds": settings.agg_bucket_seconds, "persistence_buckets": settings.anomaly_persistence_buckets}


# ------------------------------------------------------------ fault labels
class FaultLabelIn(BaseModel):
    scenario: str = Field(min_length=1, max_length=64)
    root_service: str = Field(min_length=1, max_length=128)
    category: str = Field(pattern="^(database|deployment|network|resource|dependency|unknown)$")
    started_at: datetime
    ended_at: datetime | None = None
    note: str = Field(default="", max_length=1000)


@router.post("/fault-labels", status_code=201)
def record_fault_label(env_id: uuid.UUID, body: FaultLabelIn, ctx: Developer):
    """Ground truth for an injected fault. Accepted only for demo projects on deployments that allow fault injection.

    SentinelAI never injects faults itself; this only records what the local demo
    fault runner did, so detection and ranking can be scored afterwards.
    """
    env = ctx.environment(env_id)
    project = ctx.db.get(Project, env.project_id)
    if not settings.allow_fault_injection or not project.is_demo:
        raise HTTPException(403, "Fault labels are only accepted for demo projects when ALLOW_FAULT_INJECTION is enabled")
    label = FaultLabel(org_id=ctx.org.id, env_id=env.id, **body.model_dump())
    ctx.db.add(label)
    ctx.db.commit()
    return {"id": str(label.id)}


@router.get("/fault-labels")
def list_fault_labels(env_id: uuid.UUID, ctx: Org):
    env = ctx.environment(env_id)
    rows = ctx.db.scalars(select(FaultLabel).where(FaultLabel.env_id == env.id, FaultLabel.org_id == ctx.org.id).order_by(FaultLabel.started_at)).all()
    return {"items": [
        {"id": str(r.id), "scenario": r.scenario, "root_service": r.root_service, "category": r.category, "started_at": iso(r.started_at), "ended_at": iso(r.ended_at), "note": r.note}
        for r in rows
    ]}
