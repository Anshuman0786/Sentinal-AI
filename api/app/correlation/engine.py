"""Incident correlation: group related anomalies into incidents and manage their lifecycle.

An anomaly joins an existing incident when it is close in time AND related by
service, dependency graph, shared failing traces or error signature. Otherwise a
primary anomaly opens a new incident. Supporting (resource/custom metric)
anomalies never open incidents on their own.
"""

import logging
import uuid
from datetime import datetime, timedelta

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.config import settings
from app.correlation.graph import ServiceGraph, load_graph
from app.detection.engine import EnvRef, is_primary
from app.models import SEVERITIES, SEVERITY_RANK, Anomaly, Incident, IncidentEvent, utcnow
from app.observability import INCIDENTS_OPENED

logger = logging.getLogger(__name__)
ACTIVE = ("open", "acknowledged", "investigating")
SIGNAL_LABELS = {
    "error_rate": "Elevated error rate", "latency_p95": "High latency", "log_error_rate": "Error log surge",
    "traffic_drop": "Traffic dropped", "multivariate": "Unusual behaviour",
}


def add_event(
    db: Session, incident: Incident, kind: str, message: str, *, data: dict | None = None,
    actor_id: uuid.UUID | None = None, dedupe_key: str | None = None, occurred_at: datetime | None = None,
) -> bool:
    """Append a timeline entry. With a dedupe key the entry is written at most once."""
    values = {
        "org_id": incident.org_id, "incident_id": incident.id, "kind": kind, "message": message, "data": data or {},
        "actor_id": actor_id, "dedupe_key": dedupe_key, "occurred_at": occurred_at or utcnow(),
    }
    stmt = insert(IncidentEvent).values(**values)
    if dedupe_key:
        stmt = stmt.on_conflict_do_nothing(index_elements=["incident_id", "dedupe_key"])
    # RETURNING, not rowcount: the driver does not report row counts for ON CONFLICT inserts reliably.
    return db.execute(stmt.returning(IncidentEvent.id)).first() is not None


def describe(anomaly: Anomaly) -> str:
    if anomaly.signal == "error_rate" and anomaly.value is not None:
        return f"error rate {anomaly.value:.1%} (baseline {anomaly.baseline or 0:.1%})"
    if anomaly.signal == "latency_p95" and anomaly.value is not None:
        return f"p95 latency {anomaly.value:.0f} ms (baseline {anomaly.baseline or 0:.0f} ms)"
    if anomaly.signal == "log_error_rate":
        return f"{anomaly.value:.0f} error logs per interval (baseline {anomaly.baseline or 0:.0f})"
    if anomaly.signal == "traffic_drop":
        return f"request volume fell to {anomaly.value:.0f} per interval (baseline {anomaly.baseline or 0:.0f})"
    if anomaly.signal.startswith("log_signature:"):
        return f"new error message: {anomaly.details.get('template', '')[:120]}"
    if anomaly.signal.startswith("rule:"):
        return f"alert rule '{anomaly.details.get('rule_name', '')}' breached (value {anomaly.value:.4g}, threshold {anomaly.baseline:.4g})"
    if anomaly.signal.startswith("metric:"):
        return f"{anomaly.signal[7:]} at {anomaly.value:.4g} (baseline {anomaly.baseline or 0:.4g})"
    return anomaly.details.get("description", anomaly.signal)


def _title(anomaly: Anomaly, services: list[str]) -> str:
    label = SIGNAL_LABELS.get(anomaly.signal) or ("New error signature" if anomaly.signal.startswith("log_signature:") else "Alert" if anomaly.signal.startswith("rule:") else "Anomaly")
    others = len(services) - 1
    return f"{label} on {anomaly.service}" + (f" (+{others} more service{'s' if others > 1 else ''})" if others > 0 else "")


def _lead_order(anomaly: Anomaly) -> tuple:
    """Which anomaly names the incident: the most telling signal, then the earliest."""
    priority = ("error_rate", "traffic_drop", "latency_p95", "rule:", "log_error_rate", "log_signature:", "multivariate")
    return (next((i for i, p in enumerate(priority) if anomaly.signal.startswith(p)), len(priority)), anomaly.started_at, anomaly.service)


def compute_severity(anomalies: list[Anomaly], services: list[str]) -> str:
    failures = [a for a in anomalies if a.kind == "failure" and not a.suppressed]
    if not failures:
        return "low"
    rank = max(SEVERITY_RANK[a.severity] for a in failures)
    # Wide blast radius raises severity one level.
    if len(services) >= 3 and rank >= SEVERITY_RANK["medium"]:
        rank = min(rank + 1, SEVERITY_RANK["critical"])
    return SEVERITIES[rank]


def _shares_failing_trace(db: Session, env_id: uuid.UUID, service: str, others: list[str], start: datetime, end: datetime) -> bool:
    return bool(
        db.execute(
            text(
                "SELECT 1 FROM spans a JOIN spans b ON b.env_id = a.env_id AND b.trace_id = a.trace_id "
                "WHERE a.env_id = :env AND a.service = :svc AND a.is_error AND a.start_time >= :start AND a.start_time < :end "
                "AND b.service = ANY(:others) AND b.is_error AND b.start_time >= :start AND b.start_time < :end LIMIT 1"
            ),
            {"env": env_id, "svc": service, "others": others, "start": start, "end": end},
        ).scalar()
    )


def _related(db: Session, anomaly: Anomaly, incident: Incident, graph: ServiceGraph) -> str | None:
    """Reason the anomaly belongs to the incident, or None."""
    window = timedelta(seconds=settings.correlation_window_seconds)
    if not (incident.started_at - window <= anomaly.started_at <= incident.last_activity_at + window):
        return None
    services = list(incident.affected_services)
    if anomaly.service in services:
        return "same service"
    for other in services:
        hops = graph.distance(anomaly.service, other, max_hops=2)
        if hops is not None:
            return f"dependency of {other}" if hops == 1 else f"{hops} hops from {other} in the dependency graph"
    if anomaly.signal.startswith("log_signature:") and any(a.signal == anomaly.signal for a in incident.anomalies):
        return "same error signature"
    start = min(anomaly.started_at, incident.started_at) - timedelta(minutes=2)
    if _shares_failing_trace(db, anomaly.env_id, anomaly.service, services, start, anomaly.last_seen_at + timedelta(minutes=1)):
        return "shares failing traces"
    return None


def _next_number(db: Session, org_id: uuid.UUID) -> int:
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"incident-number:{org_id}"})
    return (db.scalar(select(func.max(Incident.number)).where(Incident.org_id == org_id)) or 0) + 1


def _refresh(db: Session, incident: Incident, *, reason: str) -> None:
    """Recompute derived fields after membership changed and request re-analysis."""
    db.flush()
    db.refresh(incident, ["anomalies"])
    members = [a for a in incident.anomalies if not a.suppressed]
    services = sorted({a.service for a in members if a.kind == "failure"}) or sorted({a.service for a in members})
    severity = compute_severity(members, services)
    if severity != incident.severity:
        direction = "raised" if SEVERITY_RANK[severity] > SEVERITY_RANK[incident.severity] else "lowered"
        if direction == "raised" or incident.status == "open":
            add_event(db, incident, "severity_changed", f"Severity {direction} from {incident.severity} to {severity} ({reason})",
                      data={"from": incident.severity, "to": severity})
            incident.severity = severity
    incident.affected_services = services
    incident.started_at = min([incident.started_at] + [a.started_at for a in members])
    incident.last_activity_at = max([incident.last_activity_at] + [a.last_seen_at for a in members if is_primary(a.signal)])
    incident.analysis_version += 1
    incident.analysis_attempts = 0
    incident.updated_at = utcnow()


def _merge(db: Session, keep: Incident, absorbed: Incident, reason: str) -> None:
    for anomaly in list(absorbed.anomalies):
        anomaly.incident_id = keep.id
    absorbed.status, absorbed.merged_into_id, absorbed.resolved_at = "resolved", keep.id, utcnow()
    absorbed.updated_at = utcnow()
    add_event(db, absorbed, "merged", f"Merged into incident #{keep.number}: {reason}", data={"into": str(keep.id)})
    add_event(db, keep, "merged", f"Incident #{absorbed.number} merged into this incident: {reason}", data={"from": str(absorbed.id)},
              dedupe_key=f"merge:{absorbed.id}")
    keep.started_at = min(keep.started_at, absorbed.started_at)


def correlate(db: Session, env: EnvRef, now: datetime, bucket_seconds: int) -> list[Incident]:
    """Assign unassigned open anomalies to incidents. Returns incidents that changed."""
    pending = db.scalars(
        select(Anomaly)
        .where(Anomaly.env_id == env.env_id, Anomaly.incident_id.is_(None), Anomaly.ended_at.is_(None),
               Anomaly.kind == "failure", Anomaly.suppressed.is_(False))
        .order_by(Anomaly.started_at, Anomaly.created_at)
    ).all()
    if not pending:
        return []
    graph = load_graph(db, env.env_id, now - timedelta(hours=1), now + timedelta(seconds=bucket_seconds))
    reopen_after = now - timedelta(seconds=settings.incident_reopen_window_seconds)
    candidates = db.scalars(
        select(Incident)
        .where(Incident.env_id == env.env_id, Incident.merged_into_id.is_(None),
               (Incident.status.in_(ACTIVE)) | (Incident.resolved_at >= reopen_after))
        .order_by(Incident.started_at)
    ).all()
    changed: dict[uuid.UUID, Incident] = {}

    # Primary anomalies first so supporting signals can attach to the incidents they create.
    for anomaly in sorted(pending, key=lambda a: (not is_primary(a.signal), a.started_at)):
        matches = [(inc, why) for inc in candidates if inc.merged_into_id is None and (why := _related(db, anomaly, inc, graph))]
        if not is_primary(anomaly.signal):
            # Supporting signals add context to an ongoing incident; they never reopen or prolong one.
            matches = [(inc, why) for inc, why in matches if inc.status != "resolved" and inc.signals_recovered_at is None]
        if not matches:
            if not is_primary(anomaly.signal):
                continue  # stays unassigned; retried on later ticks while it is open
            incident = Incident(
                org_id=env.org_id, project_id=env.project_id, env_id=env.env_id, number=_next_number(db, env.org_id),
                title=_title(anomaly, [anomaly.service]), severity=anomaly.severity, status="open",
                affected_services=[anomaly.service], started_at=anomaly.started_at, last_activity_at=anomaly.last_seen_at,
                updated_at=utcnow(),
            )
            db.add(incident)
            db.flush()
            add_event(db, incident, "opened", f"Incident opened: {anomaly.service} {describe(anomaly)}",
                      data={"anomaly_id": str(anomaly.id)}, occurred_at=anomaly.started_at)
            candidates.append(incident)
            INCIDENTS_OPENED.labels(incident.severity).inc()
            why = "initial signal"
        else:
            # Prefer an active incident over a recently resolved one, then the oldest.
            matches.sort(key=lambda m: (m[0].status == "resolved", m[0].started_at))
            incident, why = matches[0]
            for other, other_why in matches[1:]:
                if other.status != "resolved":
                    _merge(db, incident, other, f"{anomaly.service} links both ({other_why})")
                    changed.pop(other.id, None)
            if incident.status == "resolved":
                incident.status, incident.resolved_at, incident.signals_recovered_at = "open", None, None
                add_event(db, incident, "reopened", f"Reopened: {anomaly.service} {describe(anomaly)} recurred")

        anomaly.incident_id = incident.id
        if why != "initial signal":
            add_event(db, incident, "anomaly_added", f"{anomaly.service}: {describe(anomaly)} ({why})",
                      data={"anomaly_id": str(anomaly.id), "reason": why}, dedupe_key=f"anomaly:{anomaly.id}", occurred_at=anomaly.started_at)
        if is_primary(anomaly.signal):
            incident.signals_recovered_at = None
        _refresh(db, incident, reason=f"{anomaly.service} {anomaly.signal}")
        if incident.status != "resolved":
            lead = min((a for a in incident.anomalies if is_primary(a.signal)), key=_lead_order, default=anomaly)
            incident.title = _title(lead, incident.affected_services)  # derived, so it follows the strongest signal
        changed[incident.id] = incident
    return list(changed.values())


def update_lifecycle(db: Session, env: EnvRef, now: datetime, bucket_seconds: int = 60) -> list[Incident]:
    """Track recovery and auto-resolve quiet incidents. Returns incidents whose status changed."""
    settle = timedelta(seconds=max(60, 4 * bucket_seconds))
    changed = []
    incidents = db.scalars(
        select(Incident).where(Incident.env_id == env.env_id, Incident.status.in_(ACTIVE), Incident.merged_into_id.is_(None))
    ).all()
    quiet = timedelta(seconds=int(env.project_settings.get("auto_resolve_seconds", settings.incident_quiet_resolve_seconds)))
    for incident in incidents:
        # The first analysis runs within seconds of detection, before late spans and logs have
        # arrived. Analyse once more when the picture is complete.
        if now - incident.created_at >= settle and add_event(
            db, incident, "analysis_requested", "Re-analysing with the telemetry that arrived after detection", dedupe_key="settle-refresh"
        ):
            incident.analysis_version += 1
        # Recovery is judged on the primary signals; a lingering supporting metric does not hold an incident open.
        members = [a for a in incident.anomalies if not a.suppressed and a.kind == "failure" and is_primary(a.signal)]
        still_open = [a for a in members if a.ended_at is None]
        if members:
            incident.last_activity_at = max(incident.last_activity_at, max(a.last_seen_at for a in members))
        if still_open:
            incident.signals_recovered_at = None
            continue
        if incident.signals_recovered_at is None:
            incident.signals_recovered_at = max((a.ended_at for a in members), default=now)
            add_event(db, incident, "signals_recovered", "All anomalous signals returned to baseline",
                      dedupe_key=f"recovered:{incident.signals_recovered_at.isoformat()}", occurred_at=incident.signals_recovered_at)
            incident.updated_at = utcnow()
        if env.project_settings.get("auto_resolve", True) and now - incident.signals_recovered_at >= quiet:
            incident.status, incident.resolved_at, incident.updated_at = "resolved", now, utcnow()
            add_event(db, incident, "auto_resolved", f"Resolved automatically after {int(quiet.total_seconds() // 60)} minutes without anomalous signals")
            changed.append(incident)
    return changed
