"""Dashboard-facing API over a real simulated incident: queries, lifecycle, feedback, isolation."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.detection.engine import EnvRef
from app.evaluation.simulator import Simulator
from app.telemetry.rollups import bucket_floor
from app.telemetry.schema import analyze_telemetry
from app.workers import pipeline

BS = 60


@pytest.fixture
def incident_env(account, db):
    project = account.project()
    env_id = next(e["id"] for e in project["environments"] if e["name"] == "production")
    env = EnvRef(uuid.UUID(account.org_id), uuid.UUID(project["id"]), uuid.UUID(env_id), {})
    total = 30
    start = bucket_floor(datetime.now(UTC), BS) - timedelta(seconds=BS * (total + 1))
    Simulator(db, env.org_id, env.project_id, env.env_id, requests_per_bucket=25).run(start, baseline_buckets=25, fault="db_pool_exhaustion", fault_buckets=5)
    analyze_telemetry(db.connection())
    db.commit()
    for i in range(1, total + 1):
        now = start + timedelta(seconds=BS * i + 6)
        pipeline.process_environment(db, env, now, BS)
        db.commit()
        pipeline.analyze_pending(now, BS, None)
    return account, project, env_id


def test_dashboard_queries_return_real_data(incident_env):
    account, project, env_id = incident_env
    base = f"/orgs/{account.org_id}/envs/{env_id}"
    overview = account.get(f"{base}/overview?minutes=60").json()
    assert overview["incidents"]["active"] == 1 and overview["incidents"]["critical"] == 1
    assert overview["services"]["failing"] >= 3 and overview["request_rate"] > 0 and overview["error_rate"] > 0
    assert overview["latency"]["p95_ms"] and len(overview["series"]) > 10 and overview["ingestion"]["connected"]

    services = {s["name"]: s for s in account.get(f"{base}/services?minutes=60").json()["items"]}
    assert services["db-service"]["health"] == "failing" and services["db-service"]["error_rate"] > 0

    graph = account.get(f"{base}/graph?minutes=60").json()
    edges = {(e["source"], e["target"]) for e in graph["edges"]}
    assert {("checkout", "payment"), ("payment", "db-service"), ("checkout", "inventory")} <= edges
    assert all(e["observed"] for e in graph["edges"]) and any(e["error_rate"] > 0 for e in graph["edges"])

    names = [m["name"] for m in account.get(f"{base}/metrics/names").json()["items"]]
    assert "db_pool_active_connections" in names and "service.error_rate" in names
    pool = account.get(f"{base}/metrics/query?name=db_pool_active_connections&minutes=60").json()
    assert pool["series"][0]["service"] == "db-service" and max(p["v"] for p in pool["series"][0]["points"]) == 10
    assert account.get(f"{base}/metrics/query?name=service.latency_p95&service=checkout&minutes=60").json()["series"]
    assert account.get(f"{base}/metrics/query?name=does_not_exist").status_code == 404

    logs = account.get(f"{base}/logs?minutes=60&min_severity=17&q=PoolExhaustedError&limit=5").json()
    assert len(logs["items"]) == 5 and logs["next_cursor"] and all("PoolExhaustedError" in entry["body"] for entry in logs["items"])
    page2 = account.get(f"{base}/logs?minutes=60&min_severity=17&q=PoolExhaustedError&limit=5&cursor={logs['next_cursor']}").json()
    assert not {entry["id"] for entry in logs["items"]} & {entry["id"] for entry in page2["items"]}

    traces = account.get(f"{base}/traces?minutes=60&errors_only=true&limit=5").json()["items"]
    assert traces and all(t["has_error"] and t["root_service"] == "checkout" for t in traces)
    trace = account.get(f"{base}/traces/{traces[0]['trace_id']}").json()
    assert {"checkout", "payment", "db-service"} <= set(trace["services"]) and any(s["is_error"] for s in trace["spans"])
    assert account.get(f"{base}/traces/{'0' * 32}").status_code == 404

    anomalies = account.get(f"{base}/anomalies?status=open").json()
    assert anomalies["total"] >= 3 and all(a["status"] == "open" for a in anomalies["items"])
    assert account.get(f"{base}/live").json()["now"]


def test_incident_lifecycle_assignment_and_feedback(incident_env, client, db):
    account, project, env_id = incident_env
    org = f"/orgs/{account.org_id}"
    listing = account.get(f"{org}/incidents?status=active&severity=critical&sort=severity").json()
    assert listing["total"] == 1
    incident_id = listing["items"][0]["id"]
    assert account.get(f"{org}/incidents?q=checkout").json()["total"] == 1 and account.get(f"{org}/incidents?q=zzzz").json()["total"] == 0
    assert account.get(f"{org}/incidents?service=db-service").json()["total"] == 1

    detail = account.get(f"{org}/incidents/{incident_id}").json()
    assert detail["candidates"][0]["service"] == "db-service" and detail["report"]["is_llm"] is False
    assert detail["evidence"] and detail["timeline"][0]["kind"] == "opened" and detail["anomalies"]

    assert account.post(f"{org}/incidents/{incident_id}/actions/reopen", {}).status_code == 409, "cannot reopen an open incident"
    ack = account.post(f"{org}/incidents/{incident_id}/actions/acknowledge", {"note": "looking"}).json()
    assert ack["status"] == "acknowledged" and ack["assignee_id"] == account.user_id and ack["acknowledged_at"]
    assert account.post(f"{org}/incidents/{incident_id}/actions/investigate", {}).json()["status"] == "investigating"
    assert account.patch(f"{org}/incidents/{incident_id}/assignee", {"assignee_id": str(uuid.uuid4())}).status_code == 422
    assert account.post(f"{org}/incidents/{incident_id}/timeline/comments", {"message": "pool size raised to 20"}).status_code == 201

    candidate_id = detail["candidates"][0]["id"]
    fb = account.post(f"{org}/incidents/{incident_id}/feedback", {"verdict": "correct", "candidate_id": candidate_id, "comment": "confirmed in db logs"})
    assert fb.status_code == 201
    assert account.post(f"{org}/incidents/{incident_id}/feedback", {"verdict": "maybe"}).status_code == 422
    assert account.post(f"{org}/incidents/{incident_id}/feedback", {"verdict": "correct", "candidate_id": str(uuid.uuid4())}).status_code == 404

    resolved = account.post(f"{org}/incidents/{incident_id}/actions/resolve", {"note": "pool resized"}).json()
    assert resolved["status"] == "resolved" and resolved["resolved_at"]
    assert account.post(f"{org}/incidents/{incident_id}/actions/reopen", {}).json()["status"] == "open"

    final = account.get(f"{org}/incidents/{incident_id}").json()
    kinds = [e["kind"] for e in final["timeline"]]
    for expected in ("acknowledged", "investigating", "comment", "feedback", "resolved", "reopened"):
        assert expected in kinds
    assert final["feedback"][0]["verdict"] == "correct" and final["feedback"][0]["candidate_service"] == "db-service"
    assert account.get(f"{org}/feedback").json()["root_cause_verdicts"] == {"correct": 1}
    assert account.get(f"{org}/reports").json()["items"][0]["root_cause"]["service"] == "db-service"

    hits = account.get(f"{org}/search?q=connection pool exhausted database&kind=incident").json()["items"]
    assert hits and hits[0]["ref_id"] == incident_id and hits[0]["meta"]["confirmed_root_cause"] == "db-service"


def test_other_tenant_cannot_see_or_touch_the_incident(incident_env, make_account):
    account, project, env_id = incident_env
    incident_id = account.get(f"/orgs/{account.org_id}/incidents").json()["items"][0]["id"]
    detail = account.get(f"/orgs/{account.org_id}/incidents/{incident_id}").json()
    trace_id = account.get(f"/orgs/{account.org_id}/envs/{env_id}/traces?minutes=60&limit=1").json()["items"][0]["trace_id"]
    anomaly_id = detail["anomalies"][0]["id"]
    intruder = make_account(org_name="Intruder")
    other_env = intruder.project()["environments"][0]["id"]
    mine = f"/orgs/{intruder.org_id}"

    # Through the victim's organization path: everything is 404.
    for path in (f"/orgs/{account.org_id}/incidents", f"/orgs/{account.org_id}/incidents/{incident_id}", f"/orgs/{account.org_id}/envs/{env_id}/overview",
                 f"/orgs/{account.org_id}/envs/{env_id}/logs", f"/orgs/{account.org_id}/reports", f"/orgs/{account.org_id}/usage", f"/orgs/{account.org_id}/search?q=pool"):
        assert intruder.get(path).status_code == 404, path

    # Through the intruder's own organization path with the victim's resource ids.
    assert intruder.get(f"{mine}/incidents/{incident_id}").status_code == 404
    assert intruder.get(f"{mine}/incidents/{incident_id}/reports/1").status_code == 404
    assert intruder.get(f"{mine}/evidence/{detail['evidence'][0]['id']}").status_code == 404
    assert intruder.post(f"{mine}/incidents/{incident_id}/actions/resolve", {}).status_code == 404
    assert intruder.post(f"{mine}/incidents/{incident_id}/feedback", {"verdict": "incorrect"}).status_code == 404
    assert intruder.patch(f"{mine}/incidents/{incident_id}/assignee", {"assignee_id": None}).status_code == 404
    for path in ("overview", "services", "graph", "logs", "traces", "anomalies", "metrics/names", "live", "events"):
        assert intruder.get(f"{mine}/envs/{env_id}/{path}").status_code == 404, path
    assert intruder.get(f"{mine}/envs/{other_env}/traces/{trace_id}").status_code == 404, "a known trace id is not readable from another environment"
    assert intruder.post(f"{mine}/envs/{other_env}/anomalies/{anomaly_id}/false-positive", {}).status_code == 404

    # The intruder's own views are empty, and search never crosses organizations.
    assert intruder.get(f"{mine}/incidents").json()["total"] == 0
    assert intruder.get(f"{mine}/search?q=connection pool exhausted database checkout payment").json()["items"] == []
    assert intruder.get(f"{mine}/envs/{other_env}/logs?minutes=120").json()["items"] == []
    assert account.get(f"/orgs/{account.org_id}/incidents/{incident_id}").json()["status"] == "open", "nothing was changed"


def test_false_positive_suppresses_and_requeues_analysis(incident_env):
    account, project, env_id = incident_env
    org = f"/orgs/{account.org_id}"
    incident = account.get(f"{org}/incidents").json()["items"][0]
    anomaly = next(a for a in account.get(f"{org}/incidents/{incident['id']}").json()["anomalies"] if a["signal"].startswith("metric:"))
    marked = account.post(f"{org}/envs/{env_id}/anomalies/{anomaly['id']}/false-positive", {"mute_hours": 2, "note": "pool gauge is noisy"}).json()
    assert marked["suppressed"] and marked["status"] == "closed" and marked["details"]["muted_until"]
    assert account.get(f"{org}/incidents/{incident['id']}").json()["analysis_pending"] is True
