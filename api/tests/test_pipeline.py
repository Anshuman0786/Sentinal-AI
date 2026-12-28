"""Detection -> correlation -> root-cause ranking -> evidence -> report, on simulated incidents."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.detection.engine import EnvRef
from app.evaluation.simulator import Simulator
from app.models import Anomaly, Evidence, Incident, IncidentEvent, InvestigationReport, Notification, RootCauseCandidate, SearchDocument
from app.telemetry.rollups import bucket_floor
from app.telemetry.schema import analyze_telemetry
from app.workers import pipeline

BS = 60
BASELINE = 26


@pytest.fixture
def scenario(account, db):
    """Run a fault scenario through the pipeline and return the resulting state."""
    project = account.project()
    env_id = uuid.UUID(next(e["id"] for e in project["environments"] if e["name"] == "production"))
    env = EnvRef(uuid.UUID(account.org_id), uuid.UUID(project["id"]), env_id, {})

    def run(fault, *, fault_buckets=5, recovery_buckets=0, ratio=1.0, extra_ticks=0):
        total = BASELINE + fault_buckets + recovery_buckets
        start = bucket_floor(datetime.now(UTC), BS) - timedelta(seconds=BS * (total + 1))
        sim = Simulator(db, env.org_id, env.project_id, env.env_id, bucket_seconds=BS, requests_per_bucket=30)
        fault_start, fault_end = sim.run(start, baseline_buckets=BASELINE, fault=fault, fault_buckets=fault_buckets, recovery_buckets=recovery_buckets, ratio=ratio)
        analyze_telemetry(db.connection())  # the pipeline worker does this periodically
        db.commit()
        now = start
        for i in range(1, total + 1 + extra_ticks):
            now = start + timedelta(seconds=BS * i + 6)
            pipeline.process_environment(db, env, now, BS)
            db.commit()
            pipeline.analyze_pending(now, BS, None)
        db.expire_all()
        return {"env": env, "now": now, "fault_start": fault_start, "fault_end": fault_end, "account": account, "project": project}

    return run


def _incidents(db, env):
    return db.scalars(select(Incident).where(Incident.env_id == env.env_id, Incident.merged_into_id.is_(None)).order_by(Incident.started_at)).all()


def test_healthy_traffic_produces_no_anomalies(scenario, db):
    state = scenario(None, fault_buckets=6)
    assert db.scalar(select(func.count()).select_from(Anomaly).where(Anomaly.env_id == state["env"].env_id, Anomaly.kind == "failure")) == 0
    assert _incidents(db, state["env"]) == []


def test_traffic_spike_is_not_treated_as_a_failure(scenario, db):
    state = scenario("traffic_spike", fault_buckets=5)
    anomalies = db.scalars(select(Anomaly).where(Anomaly.env_id == state["env"].env_id)).all()
    assert any(a.signal == "traffic_spike" for a in anomalies), "the spike itself is recorded"
    assert all(a.kind == "traffic_spike" for a in anomalies)
    assert _incidents(db, state["env"]) == []


def test_cascading_database_failure_becomes_one_incident_with_correct_root_cause(scenario, db):
    state = scenario("db_pool_exhaustion")
    env = state["env"]
    incidents = _incidents(db, env)
    assert len(incidents) == 1, "three failing services must be grouped, not reported three times"
    incident = incidents[0]
    assert set(incident.affected_services) >= {"checkout", "payment", "db-service"}
    assert incident.severity == "critical" and incident.status == "open"
    assert abs((incident.started_at - state["fault_start"]).total_seconds()) <= BS

    error_anomalies = {a.service for a in incident.anomalies if a.signal == "error_rate"}
    assert {"checkout", "payment", "db-service"} <= error_anomalies
    assert all(a.model_version and a.detector for a in incident.anomalies)

    ranked = db.scalars(select(RootCauseCandidate).where(RootCauseCandidate.incident_id == incident.id).order_by(RootCauseCandidate.rank)).all()
    assert ranked[0].service == "db-service" and ranked[0].category == "database"
    assert ranked[0].factors["error_origin"]["value"] > 0.8 and not ranked[0].is_symptom
    assert next(c for c in ranked if c.service == "checkout").is_symptom, "the entry service is a symptom, not the cause"
    assert incident.root_cause_service == "db-service" and incident.root_cause_uncertain is False

    evidence = db.scalars(select(Evidence).where(Evidence.incident_id == incident.id).order_by(Evidence.seq)).all()
    kinds = {e.kind for e in evidence}
    assert {"metric", "log", "trace"} <= kinds
    assert any("PoolExhaustedError" in e.snippet for e in evidence if e.kind == "log")
    assert [e.key for e in evidence] == [f"E{i}" for i in range(1, len(evidence) + 1)]

    report = db.scalars(select(InvestigationReport).where(InvestigationReport.incident_id == incident.id).order_by(InvestigationReport.version.desc())).first()
    assert report.is_llm is False and "deterministic" in report.generator
    keys = {e.key for e in evidence}
    content = report.content
    assert content["probable_root_cause"]["service"] == "db-service" and content["probable_root_cause"]["evidence"]
    cited = [k for s in content["symptoms"] + content["timeline"] for k in s["evidence"]] + content["probable_root_cause"]["evidence"]
    assert cited and set(cited) <= keys, "every citation refers to stored evidence"
    assert all(m["requires_approval"] for m in content["mitigations"])
    assert report.validation["accepted"] is True and report.validation["invalid_citations"] == []

    kinds = [e.kind for e in db.scalars(select(IncidentEvent).where(IncidentEvent.incident_id == incident.id).order_by(IncidentEvent.created_at))]
    assert kinds[0] == "opened" and "anomaly_added" in kinds and "analysis_completed" in kinds
    assert db.scalar(select(SearchDocument).where(SearchDocument.kind == "incident", SearchDocument.ref_id == str(incident.id))) is not None


def test_reprocessing_the_same_buckets_creates_no_duplicates(scenario, db):
    state = scenario("db_pool_exhaustion")
    env = state["env"]
    before = (len(_incidents(db, env)), db.scalar(select(func.count()).select_from(Anomaly).where(Anomaly.env_id == env.env_id)))
    from app.models import EnvironmentState

    env_state = db.get(EnvironmentState, env.env_id)
    env_state.last_detect_bucket = env_state.last_detect_bucket - timedelta(seconds=BS * 4)  # force re-evaluation of recent buckets
    env_state.last_rollup_bucket = None
    db.commit()
    for _ in range(2):
        pipeline.process_environment(db, env, state["now"], BS)
        db.commit()
    db.expire_all()
    assert (len(_incidents(db, env)), db.scalar(select(func.count()).select_from(Anomaly).where(Anomaly.env_id == env.env_id))) == before


def test_bad_deployment_is_attributed_to_the_deployed_service(scenario, db):
    state = scenario("bad_deployment")
    incident = _incidents(db, state["env"])[0]
    top = db.scalars(select(RootCauseCandidate).where(RootCauseCandidate.incident_id == incident.id).order_by(RootCauseCandidate.rank)).first()
    assert top.service == "payment" and top.category == "deployment"
    assert top.factors["deployment"]["value"] > 0.5 and top.factors["deployment"]["available"]
    assert "db-service" not in incident.affected_services, "the healthy database is not blamed"
    evidence = db.scalars(select(Evidence).where(Evidence.incident_id == incident.id)).all()
    assert any(e.kind == "deployment" and e.service == "payment" for e in evidence)


def test_latency_incident_is_attributed_by_exclusive_time(scenario, db):
    state = scenario("db_latency")
    incidents = _incidents(db, state["env"])
    assert len(incidents) == 1
    incident = incidents[0]
    assert {a.signal for a in incident.anomalies} >= {"latency_p95"}
    top = db.scalars(select(RootCauseCandidate).where(RootCauseCandidate.incident_id == incident.id).order_by(RootCauseCandidate.rank)).first()
    assert top.service == "db-service" and top.factors["latency_origin"]["value"] > 0.8


def test_unreachable_dependency_is_identified_without_its_own_telemetry(scenario, db):
    state = scenario("db_unavailable")
    incident = _incidents(db, state["env"])[0]
    top = db.scalars(select(RootCauseCandidate).where(RootCauseCandidate.incident_id == incident.id).order_by(RootCauseCandidate.rank)).first()
    assert top.service == "db-service", "callers' failed client spans point at the silent dependency"
    assert any(a.service == "db-service" and a.signal == "traffic_drop" for a in incident.anomalies)


def test_incident_recovers_auto_resolves_and_notifies_once(scenario, db):
    state = scenario("db_pool_exhaustion", fault_buckets=4, recovery_buckets=24)
    env = state["env"]
    incident = _incidents(db, env)[0]
    assert all(a.ended_at is not None for a in incident.anomalies)
    assert incident.status == "resolved" and incident.signals_recovered_at is not None
    kinds = [e.kind for e in db.scalars(select(IncidentEvent).where(IncidentEvent.incident_id == incident.id))]
    assert "signals_recovered" in kinds and "auto_resolved" in kinds

    for _ in range(3):  # repeated fan-out must not re-notify
        pipeline.fan_out_notifications(db, state["now"])
    titles = [n.title for n in db.scalars(select(Notification).where(Notification.incident_id == incident.id).order_by(Notification.created_at))]
    assert len([t for t in titles if "New incident" in t]) == 1 and len([t for t in titles if "resolved" in t]) == 1


def test_cold_start_service_uses_static_thresholds(account, db):
    project = account.project()
    env_id = uuid.UUID(project["environments"][0]["id"])
    env = EnvRef(uuid.UUID(account.org_id), uuid.UUID(project["id"]), env_id, {})
    start = bucket_floor(datetime.now(UTC), BS) - timedelta(seconds=BS * 6)
    sim = Simulator(db, env.org_id, env.project_id, env.env_id, bucket_seconds=BS, requests_per_bucket=30)
    sim.run(start, baseline_buckets=1, fault="db_pool_exhaustion", fault_buckets=4)
    for i in range(1, 6):
        pipeline.process_environment(db, env, start + timedelta(seconds=BS * i + 6), BS)
        db.commit()
    anomalies = db.scalars(select(Anomaly).where(Anomaly.env_id == env_id, Anomaly.signal == "error_rate")).all()
    assert anomalies and all(a.detector == "cold_start_threshold" and a.details["cold_start"] for a in anomalies)
