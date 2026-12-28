"""Explainable root-cause ranking.

Each candidate service gets a value in [0, 1] for a set of factors. The ranking
score is the weighted mean over the factors for which the incident has data, so a
missing data source (for example no traces) lowers confidence instead of silently
favouring whoever has the loudest metric. Scores order candidates; they are not
calibrated probabilities.
"""

import math
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import numpy as np
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.correlation.graph import EXTERNAL_PREFIX, ServiceGraph
from app.mlops import registry
from app.models import Anomaly, Incident, OperationalEvent, RootCauseCandidate

RANKER_VERSION = "weighted-v1"
LEARNED_KIND = "rca_ranker"
WEIGHTS = {
    "error_origin": 0.26,  # where failing traces bottom out
    "dependency": 0.18,  # does this service sit beneath the other affected services
    "latency_origin": 0.12,  # which service's own processing time grew
    "deployment": 0.12,  # recent deployment or configuration change
    "temporal": 0.10,  # who failed first
    "magnitude": 0.08,  # size of the deviation
    "resource": 0.06,  # pool / CPU / memory / queue anomalies on the service
    "logs": 0.05,  # share of error logs, new error messages
    "history": 0.03,  # confirmed root cause of similar past incidents
}
FEATURES = tuple(WEIGHTS)
UNCERTAIN_SCORE = 0.40
UNCERTAIN_MARGIN = 0.08
MAX_CANDIDATES = 6
RESOURCE_METRIC = re.compile(r"cpu|mem|heap|pool|connection|queue|disk|thread|saturat|gc|backlog|lag", re.IGNORECASE)
CATEGORY_KEYWORDS = (
    ("database", re.compile(r"pool|deadlock|sql|database|postgres|mysql|mongo|redis|connection limit|too many connections|(?<![a-z])db(?![a-z])", re.IGNORECASE)),
    ("network", re.compile(r"timed? ?out|timeout|connection refused|unreachable|reset by peer|dns|econn|503 service unavailable", re.IGNORECASE)),
    ("resource", re.compile(r"out of memory|oom|memory|cpu|disk full|no space|queue full|backlog", re.IGNORECASE)),
)
_TARGET = (
    "coalesce(s.attributes->>'peer.service', s.attributes->>'server.address', s.attributes->>'net.peer.name', "
    "s.attributes->>'http.host', s.attributes->>'db.system.name', s.attributes->>'db.system')"
)


@dataclass
class Candidate:
    service: str
    values: dict[str, float] = field(default_factory=dict)
    notes: dict[str, str] = field(default_factory=dict)
    score: float = 0.0
    category: str = "unknown"
    is_symptom: bool = False
    explanation: str = ""

    def vector(self) -> list[float]:
        return [self.values.get(f, 0.0) for f in FEATURES]


@dataclass
class Context:
    """Everything the ranker needs, loaded once."""

    incident: Incident
    anomalies: list[Anomaly]
    graph: ServiceGraph
    start: datetime
    end: datetime
    error_origins: dict[str, int] = field(default_factory=dict)
    origin_notes: dict[str, str] = field(default_factory=dict)
    first_error: dict[str, datetime] = field(default_factory=dict)
    self_time_excess: dict[str, float] = field(default_factory=dict)
    deployments: dict[str, list[OperationalEvent]] = field(default_factory=dict)
    error_logs: dict[str, int] = field(default_factory=dict)
    error_text: dict[str, str] = field(default_factory=dict)
    history: dict[str, float] = field(default_factory=dict)


@dataclass
class Ranking:
    candidates: list[Candidate]
    uncertain: bool
    reasons: list[str]
    available: list[str]
    ranker_version: str = RANKER_VERSION


def gather(db: Session, incident: Incident, graph: ServiceGraph, now: datetime, history: dict[str, float] | None = None) -> Context:
    anomalies = [a for a in incident.anomalies if not a.suppressed and a.kind == "failure"]
    start = incident.started_at - timedelta(minutes=2)
    end = min(now, incident.last_activity_at + timedelta(minutes=2))
    ctx = Context(incident, anomalies, graph, start, end, history=history or {})
    params = {"env": incident.env_id, "start": start, "end": end}
    known = graph.nodes | set(incident.affected_services)

    # Error origin, judged per failing trace and per service. A service that made a failing
    # outbound call is passing a failure along; a service with errors and no failing outbound
    # call is where the failure started. (Leaf error spans alone are not reliable: common
    # instrumentations emit extra internal error spans in every service on the path.)
    for r in db.execute(
        text(
            "SELECT service, count(*) AS n, min(first_end) AS first_end FROM ("
            "  SELECT trace_id, service, bool_or(kind = 3) AS failed_call, min(end_time) AS first_end FROM spans "
            "  WHERE env_id = :env AND is_error AND start_time >= :start AND start_time < :end GROUP BY trace_id, service"
            ") t WHERE NOT failed_call GROUP BY service"
        ),
        params,
    ):
        ctx.error_origins[r.service] = int(r.n)
        ctx.first_error[r.service] = r.first_end

    # Outbound calls that failed without any span from the callee: either the callee is
    # unreachable or the caller cannot reach a healthy callee.
    unanswered = db.execute(
        text(
            f"SELECT s.service, {_TARGET} AS target, count(DISTINCT s.trace_id) AS n, min(s.end_time) AS first_end FROM spans s "
            "WHERE s.env_id = :env AND s.is_error AND s.kind = 3 AND s.start_time >= :start AND s.start_time < :end "
            "AND NOT EXISTS (SELECT 1 FROM spans c WHERE c.env_id = s.env_id AND c.trace_id = s.trace_id AND c.parent_span_id = s.span_id "
            "                AND c.service <> s.service AND c.start_time >= :start) "
            "GROUP BY 1, 2"
        ),
        params,
    ).all()
    served = dict(db.execute(
        text("SELECT service, count(*) FROM spans WHERE env_id = :env AND kind IN (2, 5) AND start_time >= :a AND start_time < :end GROUP BY service"),
        {**params, "a": incident.started_at},
    ).all())
    callers_of: dict[str, set[str]] = {}
    for r in unanswered:
        if r.target:
            callers_of.setdefault(r.target.split(":")[0], set()).add(r.service)
    for r in unanswered:
        host = (r.target or "").split(":")[0]
        if host in known and host != r.service and (served.get(host, 0) == 0 or len(callers_of[host]) > 1):
            origin = host
            ctx.origin_notes[origin] = f"calls from {', '.join(sorted(callers_of[host]))} fail without a response from {host}"
        elif host in known or not host:
            origin = r.service
            ctx.origin_notes.setdefault(origin, f"its calls to {host or 'a dependency'} fail before reaching it, while {host or 'the dependency'} keeps serving other requests")
        else:
            origin = EXTERNAL_PREFIX + host
            ctx.origin_notes[origin] = f"uninstrumented dependency called by {r.service}"
        ctx.error_origins[origin] = ctx.error_origins.get(origin, 0) + int(r.n)
        if origin not in ctx.first_error or r.first_end < ctx.first_error[origin]:
            ctx.first_error[origin] = r.first_end

    # Latency origin: growth of each service's own (exclusive) span time versus the preceding window.
    self_sql = (
        "SELECT s.service, avg(greatest(s.duration_ms - coalesce(c.child_ms, 0), 0)) AS self_ms FROM spans s "
        "LEFT JOIN (SELECT trace_id, parent_span_id, sum(duration_ms) AS child_ms FROM spans "
        "           WHERE env_id = :env AND start_time >= :a AND start_time < :b AND parent_span_id IS NOT NULL GROUP BY 1, 2) c "
        "  ON c.trace_id = s.trace_id AND c.parent_span_id = s.span_id "
        "WHERE s.env_id = :env AND s.start_time >= :a AND s.start_time < :b GROUP BY s.service"
    )
    if any(a.signal == "latency_p95" for a in anomalies):
        during = dict(db.execute(text(self_sql), {"env": incident.env_id, "a": incident.started_at, "b": end}).all())
        before = dict(db.execute(text(self_sql), {"env": incident.env_id, "a": incident.started_at - timedelta(minutes=10), "b": incident.started_at}).all())
        ctx.self_time_excess = {svc: max(0.0, float(ms) - float(before.get(svc, 0.0))) for svc, ms in during.items() if svc in before}

    for event in db.scalars(
        select(OperationalEvent).where(
            OperationalEvent.env_id == incident.env_id,
            OperationalEvent.occurred_at >= incident.started_at - timedelta(minutes=30),
            OperationalEvent.occurred_at <= incident.started_at + timedelta(minutes=2),
        )
    ):
        if event.service:
            ctx.deployments.setdefault(event.service, []).append(event)

    for r in db.execute(
        text(
            "SELECT service, count(*) AS n, string_agg(DISTINCT left(body, 200), ' | ') FILTER (WHERE rn <= 5) AS sample FROM ("
            "  SELECT service, body, row_number() OVER (PARTITION BY service ORDER BY ts) AS rn FROM logs "
            "  WHERE env_id = :env AND ts >= :start AND ts < :end AND severity_number >= 17) l GROUP BY service"
        ),
        params,
    ):
        ctx.error_logs[r.service], ctx.error_text[r.service] = int(r.n), r.sample or ""
    return ctx


def _score(candidate: Candidate, available: list[str]) -> float:
    total = sum(WEIGHTS[f] for f in available)
    return sum(WEIGHTS[f] * candidate.values.get(f, 0.0) for f in available) / total if total else 0.0


def _category(c: Candidate, ctx: Context) -> str:
    if c.service.startswith(EXTERNAL_PREFIX):
        return "dependency"
    if c.values.get("deployment", 0) >= 0.4:
        return "deployment"
    text_blob = " ".join(
        [ctx.error_text.get(c.service, ""), c.service]
        + [a.signal for a in ctx.anomalies if a.service == c.service]
        + [a.details.get("template", "") for a in ctx.anomalies if a.service == c.service]
    )
    for category, pattern in CATEGORY_KEYWORDS:
        if pattern.search(text_blob):
            return category
    if c.service in ctx.origin_notes:
        return "network"
    return "resource" if c.values.get("resource", 0) > 0 else "unknown"


def _explain(c: Candidate, available: list[str]) -> str:
    parts = [c.notes[f] for f in sorted(available, key=lambda f: -WEIGHTS[f] * c.values.get(f, 0)) if c.values.get(f, 0) >= 0.15 and f in c.notes]
    if not parts:
        return "No strong evidence points at this service; it is listed because it is part of the affected call path."
    return "; ".join(parts[:4]) + "."


def rank(ctx: Context, bucket_seconds: int, learned: tuple[str, object] | None = None) -> Ranking:
    affected = set(ctx.incident.affected_services)
    names = set(affected) | set(ctx.error_origins)
    for service in list(affected):
        names |= set(ctx.graph.downstream(service, max_hops=2))
    candidates = {name: Candidate(name) for name in names}

    onsets: dict[str, datetime] = {}
    for a in ctx.anomalies:
        onsets[a.service] = min(onsets.get(a.service, a.started_at), a.started_at)
    for service, ts in ctx.first_error.items():  # span end times are finer-grained than buckets
        onsets[service] = min(onsets.get(service, ts), ts)
    earliest = min(onsets.values(), default=ctx.incident.started_at)
    tau = max(2 * bucket_seconds, 60)

    total_origin = sum(ctx.error_origins.values())
    total_excess = sum(v for s, v in ctx.self_time_excess.items() if s in candidates)
    total_logs = sum(ctx.error_logs.values())
    graph_known = any(c in ctx.graph.nodes for c in candidates) and bool(ctx.graph.edges)

    for name, c in candidates.items():
        v, notes = c.values, c.notes
        if total_origin:
            v["error_origin"] = ctx.error_origins.get(name, 0) / total_origin
            if v["error_origin"] > 0:
                notes["error_origin"] = f"{v['error_origin']:.0%} of failing traces originate in {name}" + (f" ({ctx.origin_notes[name]})" if name in ctx.origin_notes else "")
        if total_excess > 5:
            v["latency_origin"] = ctx.self_time_excess.get(name, 0.0) / total_excess
            if v["latency_origin"] > 0:
                notes["latency_origin"] = f"{v['latency_origin']:.0%} of the added latency is time spent inside {name} itself (+{ctx.self_time_excess.get(name, 0):.0f} ms per span)"
        if graph_known:
            dependents = set(ctx.graph.upstream(name)) | {name}
            explained = len(affected & dependents) / max(len(affected), 1)
            failing_callees = [
                e.callee for e in ctx.graph.edges
                if e.caller == name and e.callee != name and (e.callee in affected or ctx.error_origins.get(e.callee, 0) > 0 or (e.errors >= 3 and e.error_rate > 0.2))
            ]
            v["dependency"] = explained * (0.35 if failing_callees else 1.0)
            if failing_callees:
                c.is_symptom = True
                notes["dependency"] = f"{name} calls {', '.join(sorted(set(failing_callees))[:3])}, which is also failing, so it is more likely a downstream symptom"
            elif explained > 0 and len(affected) > 1:
                notes["dependency"] = f"{explained:.0%} of the affected services depend on {name} and none of its own dependencies are failing"
        if name in onsets:
            delay = max(0.0, (onsets[name] - earliest).total_seconds())
            v["temporal"] = math.exp(-delay / tau)
            notes["temporal"] = "first service to show the problem" if delay < 1 else f"problem appeared {delay:.0f}s after the first affected service"
        scores = [a.score for a in ctx.anomalies if a.service == name]
        if scores:
            v["magnitude"] = max(scores)
            notes["magnitude"] = "largest deviation from baseline among its signals"
        events = ctx.deployments.get(name, [])
        if events:
            event = max(events, key=lambda e: e.occurred_at)
            minutes = max(0.0, (ctx.incident.started_at - event.occurred_at).total_seconds() / 60)
            v["deployment"] = (0.3 if event.kind == "rollback" else 1.0) * math.exp(-minutes / 15)
            notes["deployment"] = f"{event.kind.replace('_', ' ')}{' ' + event.version if event.version else ''} {minutes:.0f} min before the incident"
        resource = [a for a in ctx.anomalies if a.service == name and a.signal.startswith("metric:") and RESOURCE_METRIC.search(a.signal)]
        if resource:
            v["resource"] = max(a.score for a in resource) if max(a.score for a in resource) > 0.3 else 0.5
            notes["resource"] = "resource pressure: " + ", ".join(sorted({a.signal[7:] for a in resource})[:3])
        if total_logs:
            share = ctx.error_logs.get(name, 0) / total_logs
            new_signature = any(a.service == name and a.signal.startswith("log_signature:") for a in ctx.anomalies)
            v["logs"] = min(1.0, share + (0.3 if new_signature else 0.0))
            if v["logs"] > 0:
                notes["logs"] = f"{share:.0%} of error logs" + (", including a new error message" if new_signature else "")
        if name in ctx.history:
            v["history"] = ctx.history[name]
            notes["history"] = "confirmed root cause of a similar past incident"

    available = ["temporal", "magnitude"]
    available += ["error_origin"] if total_origin else []
    available += ["latency_origin"] if total_excess > 5 else []
    available += ["dependency"] if graph_known else []
    available += ["deployment"] if any(c.values.get("deployment") for c in candidates.values()) else []
    available += ["resource"] if any(c.values.get("resource") for c in candidates.values()) else []
    available += ["logs"] if total_logs else []
    available += ["history"] if ctx.history else []

    version = RANKER_VERSION
    for c in candidates.values():
        c.score = _score(c, available)
    if learned is not None and candidates:
        learned_version, model = learned
        probabilities = model.predict_proba(np.asarray([c.vector() for c in candidates.values()]))[:, 1]
        for c, p in zip(candidates.values(), probabilities, strict=True):
            c.score = 0.5 * c.score + 0.5 * float(p)
        version = f"{RANKER_VERSION}+{learned_version}"

    ordered = sorted(candidates.values(), key=lambda c: (-c.score, c.service))[:MAX_CANDIDATES]
    for c in ordered:
        c.category = _category(c, ctx)
        c.explanation = _explain(c, available)
    for c in ordered[1:]:
        if ordered[0].service in ctx.graph.downstream(c.service):
            c.is_symptom = True  # it depends on the top candidate

    reasons: list[str] = []
    if not ordered:
        reasons.append("No candidate services could be identified.")
    else:
        top = ordered[0]
        if "error_origin" not in available and "latency_origin" not in available:
            reasons.append("No distributed traces connect the affected services, so failure propagation could not be traced.")
        if "dependency" not in available and len(affected) > 1:
            reasons.append("The dependency graph has no observed edges between the affected services.")
        if top.score < UNCERTAIN_SCORE:
            reasons.append(f"The leading candidate has a low ranking score ({top.score:.2f}).")
        if len(ordered) > 1 and top.score - ordered[1].score < UNCERTAIN_MARGIN:
            reasons.append(f"{top.service} and {ordered[1].service} score almost equally ({top.score:.2f} vs {ordered[1].score:.2f}).")
        if top.service.startswith(EXTERNAL_PREFIX):
            reasons.append(f"{top.service[len(EXTERNAL_PREFIX):]} is not instrumented; only its callers' view of it is available.")
    return Ranking(ordered, bool(reasons), reasons, available, version)


def persist(db: Session, incident: Incident, ranking: Ranking) -> list[RootCauseCandidate]:
    for old in list(incident.candidates):
        db.delete(old)
    db.flush()
    rows = []
    for position, c in enumerate(ranking.candidates, 1):
        factors = {
            f: {"value": round(c.values.get(f, 0.0), 4), "weight": WEIGHTS[f], "available": f in ranking.available, "note": c.notes.get(f, "")}
            for f in FEATURES
        }
        row = RootCauseCandidate(
            org_id=incident.org_id, incident_id=incident.id, rank=position, service=c.service, category=c.category,
            score=round(c.score, 4), is_symptom=c.is_symptom, factors=factors, explanation=c.explanation, ranker_version=ranking.ranker_version,
        )
        db.add(row)
        rows.append(row)
    incident.root_cause_service = ranking.candidates[0].service if ranking.candidates else None
    incident.root_cause_uncertain = ranking.uncertain
    db.flush()
    return rows


def rank_incident(db: Session, incident: Incident, graph: ServiceGraph, now: datetime, bucket_seconds: int, history: dict[str, float] | None = None) -> Ranking:
    ctx = gather(db, incident, graph, now, history)
    learned = registry.load_production(db, LEARNED_KIND, None, "")
    ranking = rank(ctx, bucket_seconds, learned)
    persist(db, incident, ranking)
    return ranking


def feature_rows(db: Session, incident_ids: list[uuid.UUID]) -> list[tuple[uuid.UUID, str, list[float]]]:
    """Stored candidate feature vectors, used to build the learned ranker's training set."""
    rows = db.scalars(select(RootCauseCandidate).where(RootCauseCandidate.incident_id.in_(incident_ids)))
    return [(r.incident_id, r.service, [float(r.factors.get(f, {}).get("value", 0.0)) for f in FEATURES]) for r in rows]
