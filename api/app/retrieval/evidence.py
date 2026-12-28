"""Evidence collection for an incident.

Evidence rows are concrete, tenant-scoped facts pulled from stored telemetry:
metric deviations, error log patterns, failing traces, operational changes,
similar past incidents and runbooks. Each gets a short key (E1, E2, ...) that
investigation reports must cite. Nothing here is generated text about what
"probably" happened - only what was recorded.
"""

from datetime import datetime, timedelta

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.correlation.engine import describe
from app.models import Evidence, Feedback, Incident, OperationalEvent, RootCauseCandidate
from app.retrieval.search import hybrid_search, index_documents

MAX_EVIDENCE = 36


def _fmt(ts: datetime | None) -> str:
    return ts.strftime("%H:%M:%S UTC") if ts else ""


def similar_incidents(db: Session, incident: Incident, query: str, limit: int = 3):
    return [
        hit for hit in hybrid_search(
            db, incident.org_id, query, kinds=["incident"], project_id=incident.project_id,
            exclude_ref=str(incident.id), limit=limit,
        ) if hit.score >= 0.3
    ]


def history_prior(db: Session, incident: Incident) -> dict[str, float]:
    """Services confirmed (by engineer feedback) as the root cause of similar past incidents."""
    prior: dict[str, float] = {}
    for hit in similar_incidents(db, incident, incident_query(incident), limit=5):
        confirmed = hit.meta.get("confirmed_root_cause")
        if confirmed:
            prior[confirmed] = max(prior.get(confirmed, 0.0), min(1.0, hit.score))
    return prior


def incident_query(incident: Incident) -> str:
    parts = [incident.title, " ".join(incident.affected_services)]
    for a in incident.anomalies[:12]:
        parts.append(f"{a.service} {a.signal.split(':')[0]} {a.details.get('template', '')}")
    return " ".join(parts)[:1500]


def collect(db: Session, incident: Incident, candidates: list[RootCauseCandidate], now: datetime) -> list[Evidence]:
    """Rebuild the evidence set for the incident's current state."""
    for old in list(incident.evidence):
        db.delete(old)
    db.flush()
    start = incident.started_at - timedelta(minutes=2)
    end = min(now, incident.last_activity_at + timedelta(minutes=2))
    params = {"env": incident.env_id, "start": start, "end": end}
    focus = [c.service for c in candidates[:3]]
    services = list(dict.fromkeys(focus + list(incident.affected_services)))
    items: list[dict] = []

    def rel(service: str | None, base: float) -> float:
        return round(base + (0.3 if service == (focus[0] if focus else None) else 0.15 if service in focus else 0.0), 3)

    # 1. Metric deviations (the anomalies themselves)
    for a in sorted(incident.anomalies, key=lambda a: (a.started_at, -a.score)):
        if a.suppressed or a.kind != "failure":
            continue
        items.append({
            "kind": "metric", "service": a.service, "ts": a.started_at,
            "summary": f"{a.service}: {describe(a)} from {_fmt(a.started_at)}" + (f" until {_fmt(a.ended_at)}" if a.ended_at else " (ongoing)"),
            "snippet": f"signal={a.signal} detector={a.detector} value={a.value} baseline={a.baseline} deviation={a.deviation} severity={a.severity}",
            "ref": {"anomaly_id": str(a.id), "signal": a.signal, "detector": a.detector, "model_version": a.model_version},
            "relevance": rel(a.service, 0.5 + 0.2 * a.score),
        })

    # 2. Error log patterns, most frequent first
    for r in db.execute(
        text(
            "SELECT service, signature_hash, count(*) AS n, min(ts) AS first_ts, min(body) AS sample, "
            "       (array_agg(trace_id) FILTER (WHERE trace_id IS NOT NULL))[1] AS trace_id "
            "FROM logs WHERE env_id = :env AND ts >= :start AND ts < :end AND severity_number >= 17 AND service = ANY(:services) "
            "GROUP BY service, signature_hash ORDER BY n DESC LIMIT 10"
        ),
        {**params, "services": services},
    ):
        items.append({
            "kind": "log", "service": r.service, "ts": r.first_ts,
            "summary": f"{r.service} logged this error {r.n} time{'s' if r.n != 1 else ''}, first at {_fmt(r.first_ts)}",
            "snippet": r.sample[:1200],
            "ref": {"signature_hash": r.signature_hash, "count": int(r.n), "trace_id": r.trace_id},
            "relevance": rel(r.service, 0.45 + min(0.2, r.n / 200)),
        })

    # 3. Failing traces: the deepest error span of a few example traces
    for r in db.execute(
        text(
            "SELECT DISTINCT ON (s.service, s.name) s.trace_id, s.service, s.name, s.start_time, s.duration_ms, s.http_status, "
            "       s.status_message, s.events, "
            "       (SELECT string_agg(DISTINCT p.service, ' -> ') FROM spans p WHERE p.env_id = s.env_id AND p.trace_id = s.trace_id) AS path "
            "FROM spans s WHERE s.env_id = :env AND s.is_error AND s.start_time >= :start AND s.start_time < :end AND s.service = ANY(:services) "
            "AND NOT EXISTS (SELECT 1 FROM spans c WHERE c.env_id = s.env_id AND c.trace_id = s.trace_id AND c.parent_span_id = s.span_id AND c.is_error) "
            "ORDER BY s.service, s.name, s.start_time LIMIT 6"
        ),
        {**params, "services": services},
    ):
        exception = next((e.get("attributes", {}) for e in (r.events or []) if e.get("name") == "exception"), {})
        detail = exception.get("exception.message") or r.status_message or ""
        items.append({
            "kind": "trace", "service": r.service, "ts": r.start_time,
            "summary": f"Failing trace bottoms out in {r.service} span '{r.name}'" + (f" (HTTP {r.http_status})" if r.http_status else ""),
            "snippet": f"trace {r.trace_id}\nservices in trace: {r.path}\ndeepest error span: {r.service} {r.name} ({r.duration_ms:.0f} ms)\n{exception.get('exception.type', '')} {detail}".strip()[:1200],
            "ref": {"trace_id": r.trace_id},
            "relevance": rel(r.service, 0.6),
        })

    # 4. Slowest requests when latency is part of the incident
    if any(a.signal == "latency_p95" for a in incident.anomalies):
        for r in db.execute(
            text(
                "SELECT trace_id, service, name, start_time, duration_ms FROM spans "
                "WHERE env_id = :env AND start_time >= :start AND start_time < :end AND service = ANY(:services) AND kind IN (2, 5) "
                "ORDER BY duration_ms DESC LIMIT 3"
            ),
            {**params, "start": incident.started_at, "services": services},
        ):
            items.append({
                "kind": "trace", "service": r.service, "ts": r.start_time,
                "summary": f"Slow request in {r.service}: '{r.name}' took {r.duration_ms:.0f} ms",
                "snippet": f"trace {r.trace_id}\n{r.service} {r.name} duration={r.duration_ms:.0f} ms at {_fmt(r.start_time)}",
                "ref": {"trace_id": r.trace_id}, "relevance": rel(r.service, 0.4),
            })

    # 5. Deployments and operational changes shortly before the incident
    for e in db.scalars(
        select(OperationalEvent).where(
            OperationalEvent.env_id == incident.env_id,
            OperationalEvent.occurred_at >= incident.started_at - timedelta(minutes=30),
            OperationalEvent.occurred_at <= end,
        ).order_by(OperationalEvent.occurred_at.desc()).limit(6)
    ):
        minutes = (incident.started_at - e.occurred_at).total_seconds() / 60
        when = f"{minutes:.0f} min before the incident" if minutes >= 0 else f"{-minutes:.0f} min after it started"
        items.append({
            "kind": "deployment", "service": e.service, "ts": e.occurred_at,
            "summary": f"{e.kind.replace('_', ' ').capitalize()} of {e.service or 'environment'}{' to ' + e.version if e.version else ''}, {when}",
            "snippet": (e.description or "")[:600] + (f"\nsource: {e.source}" if e.source else ""),
            "ref": {"event_id": str(e.id), "kind": e.kind, "version": e.version}, "relevance": rel(e.service, 0.55 if minutes >= 0 else 0.2),
        })

    # 6. Similar past incidents and runbooks (hybrid search, same organization only)
    query = incident_query(incident)
    for hit in similar_incidents(db, incident, query):
        confirmed = hit.meta.get("confirmed_root_cause")
        items.append({
            "kind": "incident", "service": hit.meta.get("root_cause_service"), "ts": hit.ts,
            "summary": f"Similar past incident: {hit.title}" + (f" - root cause confirmed by an engineer: {confirmed}" if confirmed else " - root cause not confirmed"),
            "snippet": hit.content[:800], "ref": {"incident_id": hit.ref_id, "search_score": hit.score, "confirmed_root_cause": confirmed},
            "relevance": round(0.25 + 0.3 * hit.score, 3),
        })
    for hit in hybrid_search(db, incident.org_id, query, kinds=["runbook"], project_id=incident.project_id, limit=2):
        if hit.score >= 0.3:
            items.append({
                "kind": "runbook", "service": None, "ts": None, "summary": f"Runbook: {hit.title}",
                "snippet": hit.content[:1500], "ref": {"runbook_id": hit.ref_id, "search_score": hit.score}, "relevance": round(0.2 + 0.3 * hit.score, 3),
            })

    items.sort(key=lambda i: -i["relevance"])
    rows = []
    for seq, item in enumerate(items[:MAX_EVIDENCE], 1):
        row = Evidence(org_id=incident.org_id, incident_id=incident.id, seq=seq, key=f"E{seq}", **item)
        db.add(row)
        rows.append(row)
    db.flush()
    return rows


def index_incident(db: Session, incident: Incident) -> None:
    """Make the incident searchable for future similarity lookups."""
    confirmed = db.scalar(
        select(Feedback.actual_service).where(Feedback.incident_id == incident.id, Feedback.actual_service.is_not(None)).order_by(Feedback.created_at.desc())
    ) or db.scalar(
        select(Feedback.candidate_service).where(Feedback.incident_id == incident.id, Feedback.verdict == "correct", Feedback.target == "root_cause")
        .order_by(Feedback.created_at.desc())
    )
    signals = sorted({f"{a.service} {a.signal.split(':')[0]}" for a in incident.anomalies})
    templates = [a.details.get("template", "") for a in incident.anomalies if a.details.get("template")]
    logs = [e.snippet[:300] for e in incident.evidence if e.kind == "log"][:4]
    content = "\n".join(filter(None, [
        incident.summary, "Affected services: " + ", ".join(incident.affected_services), "Signals: " + "; ".join(signals),
        "Probable root cause: " + (incident.root_cause_service or "unknown"), *templates, *logs,
    ]))
    index_documents(db, [{
        "org_id": incident.org_id, "project_id": incident.project_id, "env_id": incident.env_id, "kind": "incident",
        "ref_id": incident.id, "service": incident.root_cause_service, "ts": incident.started_at, "title": incident.title, "content": content,
        "meta": {"number": incident.number, "root_cause_service": incident.root_cause_service, "confirmed_root_cause": confirmed,
                 "severity": incident.severity, "status": incident.status},
    }])
