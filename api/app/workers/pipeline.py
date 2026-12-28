"""Analysis pipeline worker.

Each tick, for every environment with recent telemetry:
    rollups -> anomaly detection -> incident correlation -> lifecycle
then, across environments:
    root-cause ranking + evidence + deterministic report for changed incidents,
    optional LLM pass, notification fan-out, outbox delivery, usage flush,
    and periodically model training and retention.

All state lives in PostgreSQL. Steps are idempotent and guarded by advisory or
row locks, so several pipeline workers can run and any of them can be restarted
at any point.
"""

import logging
import time
from datetime import datetime, timedelta

import numpy as np
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.billing.usage import flush_ingest_counters
from app.config import settings
from app.correlation import engine as correlation
from app.correlation.graph import load_graph
from app.db import SessionLocal, try_advisory_lock
from app.detection import iforest
from app.detection.engine import EnvRef, detect_environment
from app.investigation import engine as investigation
from app.investigation.llm import Provider, get_provider
from app.mlops import registry
from app.models import EnvironmentState, Incident, IncidentEvent, LogSignature, Project, SearchDocument, utcnow
from app.notifications import dispatch
from app.notifications.email import flush_email_outbox
from app.observability import PIPELINE_ERRORS, PIPELINE_STAGE_SECONDS, configure_logging
from app.rca import ranker
from app.retrieval import evidence as evidence_builder
from app.retrieval.embeddings import enable_background_loading
from app.retrieval.search import index_documents, reembed_stale
from app.telemetry.retention import apply_retention
from app.telemetry.rollups import bucket_floor, latest_closed_bucket, rollup_range
from app.telemetry.schema import analyze_telemetry
from app.workers.base import Worker

logger = logging.getLogger("sentinel.pipeline")
MAX_CATCHUP_BUCKETS = 240
MAX_DETECT_CATCHUP = 30
MAX_ANALYSIS_ATTEMPTS = 5
NOTIFY_KINDS = {"opened": "opened", "reopened": "reopened", "auto_resolved": "resolved", "resolved": "resolved", "severity_changed": "severity_increased"}


def active_environments(db: Session, now: datetime) -> list[EnvRef]:
    rows = db.execute(
        select(EnvironmentState, Project.settings)
        .join(Project, Project.id == EnvironmentState.project_id)
        .where(Project.archived_at.is_(None), EnvironmentState.last_event_at >= now - timedelta(hours=2))
    ).all()
    return [EnvRef(s.org_id, s.project_id, s.env_id, settings_ or {}) for s, settings_ in rows]


def process_environment(db: Session, env: EnvRef, now: datetime, bucket_seconds: int) -> dict:
    """Rollup, detect, correlate and update lifecycle for one environment in one transaction."""
    if not try_advisory_lock(db, f"pipeline:{env.env_id}"):
        return {"skipped": "locked"}
    state = db.get(EnvironmentState, env.env_id)
    if state is None:
        return {"skipped": "no telemetry"}
    step = timedelta(seconds=bucket_seconds)
    closed = latest_closed_bucket(now, bucket_seconds)
    out: dict = {"bucket": closed}

    start = closed - step * (settings.rollup_lookback_buckets - 1)
    if state.last_rollup_bucket is None:
        start = min(start, bucket_floor(state.first_event_at or now, bucket_seconds))
    elif state.last_rollup_bucket < start - step:
        start = state.last_rollup_bucket + step  # catch up after downtime
    start = max(start, closed - step * MAX_CATCHUP_BUCKETS)
    with PIPELINE_STAGE_SECONDS.labels("rollup").time():
        rollup_range(db, env.env_id, env.org_id, start, closed + step, bucket_seconds)
    state.last_rollup_bucket = closed

    if state.last_detect_bucket is None or state.last_detect_bucket < closed:
        first = closed if state.last_detect_bucket is None else max(state.last_detect_bucket + step, closed - step * (MAX_DETECT_CATCHUP - 1))
        opened = closed_count = 0
        with PIPELINE_STAGE_SECONDS.labels("detect").time():
            bucket = first
            while bucket <= closed:
                result = detect_environment(db, env, bucket, bucket_seconds)
                opened += len(result.opened)
                closed_count += len(result.closed)
                bucket += step
        state.last_detect_bucket = closed
        out.update(anomalies_opened=opened, anomalies_closed=closed_count)

    with PIPELINE_STAGE_SECONDS.labels("correlate").time():
        changed = correlation.correlate(db, env, now, bucket_seconds)
        resolved = correlation.update_lifecycle(db, env, now, bucket_seconds)
    out.update(incidents_changed=len(changed), incidents_resolved=len(resolved))
    return out


def analyze_incident(db: Session, incident: Incident, now: datetime, bucket_seconds: int, provider: Provider | None) -> None:
    """Rank root causes, collect evidence and write the deterministic report for one incident."""
    version = incident.analysis_version
    graph = load_graph(db, incident.env_id, incident.started_at - timedelta(hours=1), now + timedelta(seconds=bucket_seconds))
    ranking = ranker.rank_incident(db, incident, graph, now, bucket_seconds, evidence_builder.history_prior(db, incident))
    db.refresh(incident, ["candidates"])
    evidence = evidence_builder.collect(db, incident, list(incident.candidates), now)
    report = investigation.generate_deterministic(db, incident, list(incident.candidates), evidence, ranking.reasons, llm_configured=provider is not None)
    incident.summary = report.content["incident_summary"]
    top = ranking.candidates[0] if ranking.candidates else None
    if top is not None:
        note = "uncertain" if ranking.uncertain else f"ranking score {top.score:.2f}"
        correlation.add_event(db, incident, "analysis_completed", f"Root-cause analysis updated: probable origin {top.service} ({note})",
                              data={"service": top.service, "uncertain": ranking.uncertain, "ranker": ranking.ranker_version, "report_version": report.version},
                              dedupe_key=f"analysis:{version}")
    db.refresh(incident, ["evidence"])
    evidence_builder.index_incident(db, incident)
    incident.analyzed_version, incident.analysis_error, incident.updated_at = version, None, utcnow()


def analyze_pending(now: datetime, bucket_seconds: int, provider: Provider | None, limit: int = 5) -> int:
    """Analyze incidents whose membership changed since their last analysis. One transaction each."""
    done = 0
    for _ in range(limit):
        with SessionLocal() as db:
            incident = db.scalar(
                select(Incident)
                .where(Incident.analysis_version > Incident.analyzed_version, Incident.merged_into_id.is_(None), Incident.analysis_attempts < MAX_ANALYSIS_ATTEMPTS)
                .order_by(Incident.updated_at).limit(1).with_for_update(skip_locked=True)
            )
            if incident is None:
                return done
            incident_id = incident.id
            try:
                with PIPELINE_STAGE_SECONDS.labels("analyze").time():
                    analyze_incident(db, incident, now, bucket_seconds, provider)
                db.commit()
                done += 1
            except Exception as exc:  # noqa: BLE001 - one bad incident must not stall the others
                db.rollback()
                PIPELINE_ERRORS.labels("analyze").inc()
                logger.exception("incident analysis failed", extra={"incident": str(incident_id)})
                failed = db.get(Incident, incident_id)
                failed.analysis_attempts += 1
                failed.analysis_error = f"{type(exc).__name__}: {exc}"[:500]
                db.commit()
    return done


def run_llm_pass(db: Session, now: datetime, provider: Provider | None) -> int:
    if provider is None:
        return 0
    produced = 0
    for base in investigation.pending_llm_reports(db, now):
        with PIPELINE_STAGE_SECONDS.labels("llm").time():
            report = investigation.enhance_with_llm(db, base, provider)
        if report is not None:
            incident = db.get(Incident, report.incident_id)
            incident.summary = report.content["incident_summary"]
            correlation.add_event(db, incident, "report_generated", f"AI investigation report v{report.version} generated by {report.generator}",
                                  data={"report_version": report.version}, dedupe_key=f"report:{report.version}")
            produced += 1
        db.commit()
    return produced


def fan_out_notifications(db: Session, now: datetime) -> int:
    """Turn new timeline entries into notifications exactly once."""
    events = db.scalars(
        select(IncidentEvent)
        .where(IncidentEvent.kind.in_(NOTIFY_KINDS), IncidentEvent.created_at >= now - timedelta(days=1), ~IncidentEvent.data.has_key("notified"))
        .order_by(IncidentEvent.created_at).limit(100).with_for_update(skip_locked=True)
    ).all()
    created = 0
    for event in events:
        incident = db.get(Incident, event.incident_id)
        if incident is None or incident.merged_into_id is not None:
            event.data = {**event.data, "notified": False}
            continue
        if event.kind == "opened" and incident.analyzed_version == 0 and event.created_at > now - timedelta(seconds=90):
            continue  # wait briefly so the first notification can name a probable origin
        if event.kind == "severity_changed" and event.data.get("to") != incident.severity:
            event.data = {**event.data, "notified": False}  # superseded by a later change
            continue
        created += dispatch.enqueue(db, incident, NOTIFY_KINDS[event.kind], str(event.id))
        event.data = {**event.data, "notified": True}
    db.commit()
    return created


def index_new_signatures(db: Session, limit: int = 64) -> int:
    """Embed error-log templates that are not yet searchable."""
    rows = db.scalars(
        select(LogSignature)
        .outerjoin(SearchDocument, (SearchDocument.org_id == LogSignature.org_id) & (SearchDocument.kind == "log_signature") & (SearchDocument.ref_id == LogSignature.signature_hash))
        .where(SearchDocument.id.is_(None)).limit(limit)
    ).all()
    count = index_documents(db, [
        {"org_id": s.org_id, "project_id": s.project_id, "env_id": s.env_id, "kind": "log_signature", "ref_id": s.signature_hash,
         "service": s.service, "ts": s.first_seen_at, "title": f"{s.service} {s.severity}", "content": s.sample,
         "meta": {"template": s.template, "severity": s.severity}}
        for s in rows
    ])
    db.commit()
    return count


def train_models(db: Session, now: datetime, bucket_seconds: int) -> list[dict]:
    """Train per-service Isolation Forests where enough clean history exists and the model is due."""
    decisions = []
    due_before = now - timedelta(minutes=settings.iforest_retrain_minutes)
    for env in active_environments(db, now):
        services = db.execute(
            text("SELECT service, count(*) FROM service_stats WHERE env_id = :env AND request_count > 0 AND bucket_seconds = :bs GROUP BY service HAVING count(*) >= :min"),
            {"env": env.env_id, "bs": bucket_seconds, "min": settings.iforest_min_samples},
        ).all()
        for service, _count in services:
            current = registry.production(db, iforest.KIND, env.env_id, service)
            if current is not None and current.created_at > due_before:
                continue
            # Exclude buckets that overlap a detected failure: the model should learn normal behaviour.
            rows = db.execute(
                text(
                    "SELECT s.request_count, s.error_count, s.p50_ms, s.p95_ms, s.log_error_count FROM service_stats s "
                    "WHERE s.env_id = :env AND s.service = :svc AND s.request_count > 0 AND s.bucket_seconds = :bs "
                    "AND NOT EXISTS (SELECT 1 FROM anomalies a WHERE a.env_id = s.env_id AND a.service = s.service AND a.kind = 'failure' "
                    "                AND NOT a.suppressed AND s.bucket >= a.started_at - make_interval(secs => :bs) AND s.bucket <= coalesce(a.ended_at, now())) "
                    "ORDER BY s.bucket DESC LIMIT 4000"
                ),
                {"env": env.env_id, "svc": service, "bs": bucket_seconds},
            ).all()
            if len(rows) < settings.iforest_min_samples:
                continue
            data = np.asarray(rows[::-1], dtype=float)
            features = iforest.build_features(data[:, 0], data[:, 1], data[:, 2], data[:, 3], data[:, 4], bucket_seconds)
            decisions.append({"service": service, **iforest.train_and_maybe_promote(db, org_id=env.org_id, env_id=env.env_id, service=service, features=features)})
            db.commit()
    return decisions


class PipelineWorker(Worker):
    kind = "pipeline"

    def __init__(self) -> None:
        super().__init__()
        self.provider = get_provider()
        self._last: dict[str, float] = {}

    def due(self, name: str, every_seconds: float) -> bool:
        now = time.monotonic()
        if now - self._last.get(name, -1e12) >= every_seconds:
            self._last[name] = now
            return True
        return False

    def guarded(self, stage: str, fn, *args):
        """Run a stage; log and count failures instead of letting them stop the loop."""
        try:
            with SessionLocal() as db:
                return fn(db, *args)
        except Exception:  # noqa: BLE001
            PIPELINE_ERRORS.labels(stage).inc()
            logger.exception("pipeline stage failed", extra={"stage": stage})
            return None

    def tick(self, now: datetime | None = None) -> dict:
        now = now or utcnow()
        bs = settings.agg_bucket_seconds
        summary: dict = {"environments": 0}
        if self.due("analyze", 300):
            self.guarded("analyze", lambda db: (analyze_telemetry(db.connection()), db.commit()))
        with SessionLocal() as db:
            environments = active_environments(db, now)
        for env in environments:
            try:
                with SessionLocal() as db:
                    process_environment(db, env, now, bs)
                    db.commit()
                summary["environments"] += 1
            except Exception:  # noqa: BLE001 - isolate tenants from each other's failures
                PIPELINE_ERRORS.labels("environment").inc()
                logger.exception("environment processing failed", extra={"env": str(env.env_id)})
        summary["analyzed"] = analyze_pending(now, bs, self.provider)
        summary["llm_reports"] = self.guarded("llm", run_llm_pass, now, self.provider)
        summary["notifications"] = self.guarded("notify", fan_out_notifications, now)
        self.guarded("outbox", dispatch.process_outbox)
        self.guarded("email", flush_email_outbox)
        if self.due("index", 20):
            self.guarded("index", index_new_signatures)
            self.guarded("reembed", lambda db: (reembed_stale(db), db.commit()))
        if self.due("usage", 30):
            self.guarded("usage", lambda db: (flush_ingest_counters(db), db.commit()))
        if self.due("train", 300):
            self.guarded("train", train_models, now, bs)
        if self.due("retention", 3600):
            self.guarded("retention", apply_retention)
        return summary

    def run(self) -> None:
        configure_logging("pipeline")
        self.install_signal_handlers()
        self.start_metrics_server()
        enable_background_loading()  # the first model download must not stall detection
        logger.info("pipeline worker started", extra={"worker": self.name, "bucket_seconds": settings.agg_bucket_seconds, "llm": self.provider.name if self.provider else "none"})
        while not self.stop_event.is_set():
            started = time.monotonic()
            summary = self.tick()
            if self.due("heartbeat", 15):
                self.heartbeat({**{k: v for k, v in summary.items() if isinstance(v, (int, float))}, "tick_seconds": round(time.monotonic() - started, 3)})
            self.stop_event.wait(max(0.5, settings.pipeline_tick_seconds - (time.monotonic() - started)))
        self.clear_heartbeat()
        logger.info("pipeline worker stopped", extra={"worker": self.name})


def main() -> None:
    PipelineWorker().run()


if __name__ == "__main__":
    main()
