"""Offline evaluation on simulated incidents with known root causes.

    python -m app.evaluation.offline --seeds 3 --out ../eval/results

Runs every fault scenario (plus healthy and traffic-spike controls) through the
real storage, rollup, detection, correlation, ranking, evidence and report code,
and scores the outcome against ground truth. Also scores two simple baselines:
static-threshold alerting and "blame the service with the most errors".

Use a dedicated database (DATABASE_URL), because the run creates organizations
and telemetry. All numbers describe SIMULATED traffic from
`app.evaluation.simulator`; they are not production results.
"""

import argparse
import json
import math
import platform
import statistics
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app import identity
from app.config import settings
from app.correlation.graph import load_graph
from app.db import SessionLocal
from app.detection.engine import EnvRef
from app.evaluation.simulator import FAULTS, Simulator
from app.investigation import engine as investigation
from app.models import Anomaly, Evidence, Incident, InvestigationReport, RootCauseCandidate, Subscription, User
from app.rca import ranker
from app.retrieval import evidence as evidence_builder
from app.retrieval.embeddings import get_embedder
from app.retrieval.search import hybrid_search
from app.telemetry.rollups import bucket_floor
from app.telemetry.schema import analyze_telemetry, ensure_partitions
from app.workers import pipeline

BS = 60
BASELINE, FAULT, RECOVERY = 26, 6, 4
CONTROLS = ("healthy", "traffic_spike")
THRESHOLD_ERROR_RATE, THRESHOLD_P95_MS = 0.05, 1000.0  # the static-threshold baseline


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, math.ceil(q * len(ordered)) - 1))]


def _threshold_baseline(db: Session, env_id, start: datetime, fault_start: datetime | None, fault_end: datetime | None) -> dict:
    """Static thresholds per service, two consecutive buckets, one alert per service per episode."""
    rows = db.execute(
        text("SELECT service, bucket, request_count, error_count, p95_ms FROM service_stats WHERE env_id = :env AND bucket >= :start ORDER BY service, bucket"),
        {"env": env_id, "start": start},
    ).all()
    alerts: list[tuple[str, datetime]] = []
    streak: dict[str, int] = {}
    firing: dict[str, bool] = {}
    for r in rows:
        breach = (r.request_count >= 3 and r.error_count / r.request_count > THRESHOLD_ERROR_RATE) or (r.p95_ms is not None and r.p95_ms > THRESHOLD_P95_MS)
        streak[r.service] = streak.get(r.service, 0) + 1 if breach else 0
        if streak[r.service] >= 2 and not firing.get(r.service):
            firing[r.service] = True
            alerts.append((r.service, r.bucket))
        if not breach:
            firing[r.service] = False
    in_window = [a for a in alerts if fault_start and fault_start <= a[1] < fault_end + timedelta(seconds=2 * BS)]
    outside = [a for a in alerts if a not in in_window]
    latency = min((a[1] + timedelta(seconds=BS) - fault_start).total_seconds() for a in in_window) if in_window else None
    return {"alerts_in_window": len(in_window), "alerts_outside": len(outside), "detected": bool(in_window), "latency_s": latency}


def _most_errors_baseline(db: Session, env_id, fault_start: datetime, fault_end: datetime) -> list[str]:
    """Naive RCA: rank services by error count, then by p95 latency."""
    rows = db.execute(
        text("SELECT service, sum(error_count) AS errors, max(p95_ms) AS p95 FROM service_stats WHERE env_id = :env AND bucket >= :a AND bucket < :b GROUP BY service ORDER BY 2 DESC, 3 DESC NULLS LAST"),
        {"env": env_id, "a": fault_start, "b": fault_end},
    ).all()
    return [r.service for r in rows]


def _rank_of(target: str, ordered: list[str]) -> int | None:
    return ordered.index(target) + 1 if target in ordered else None


def run_scenario(db: Session, org, scenario: str, seed: int, ratio: float) -> dict:
    project = identity.create_project(db, org, f"eval-{scenario}-{seed}-{uuid.uuid4().hex[:4]}")
    env = EnvRef(org.id, project.id, project.environments[0].id, {})
    db.commit()
    total = BASELINE + FAULT + RECOVERY
    start = bucket_floor(datetime.now(UTC), BS) - timedelta(seconds=BS * (total + 1))
    sim = Simulator(db, org.id, project.id, env.env_id, seed=seed, bucket_seconds=BS, requests_per_bucket=30)
    fault = None if scenario == "healthy" else scenario
    fault_start, fault_end = sim.run(start, baseline_buckets=BASELINE, fault=fault, fault_buckets=FAULT, recovery_buckets=RECOVERY, ratio=ratio)
    analyze_telemetry(db.connection())
    db.commit()

    is_fault = scenario not in CONTROLS
    first_incident_at: datetime | None = None
    for i in range(1, total + 1):
        now = start + timedelta(seconds=BS * i + 6)
        pipeline.process_environment(db, env, now, BS)
        db.commit()
        pipeline.analyze_pending(now, BS, None)
        if first_incident_at is None and db.scalar(select(func.count()).select_from(Incident).where(Incident.env_id == env.env_id)):
            first_incident_at = now
    db.expire_all()

    incidents = db.scalars(select(Incident).where(Incident.env_id == env.env_id, Incident.merged_into_id.is_(None)).order_by(Incident.started_at)).all()
    grace = timedelta(seconds=2 * BS)
    in_window = [i for i in incidents if is_fault and fault_start - timedelta(seconds=BS) <= i.started_at < fault_end + grace]
    false_incidents = [i for i in incidents if i not in in_window]
    result: dict = {
        "scenario": scenario, "seed": seed, "ratio": ratio, "is_fault": is_fault, "env_id": str(env.env_id),
        "incidents_in_window": len(in_window), "false_incidents": len(false_incidents), "detected": bool(in_window),
        "detection_latency_s": (first_incident_at - fault_start).total_seconds() if in_window and first_incident_at else None,
        "failure_anomalies": db.scalar(select(func.count()).select_from(Anomaly).where(Anomaly.env_id == env.env_id, Anomaly.kind == "failure")),
        "healthy_buckets": BASELINE + RECOVERY + (0 if is_fault else FAULT),
        "threshold_baseline": _threshold_baseline(db, env.env_id, start, fault_start if is_fault else None, fault_end if is_fault else None),
    }
    if is_fault and in_window:
        incident, truth = in_window[0], FAULTS[scenario]
        ranked = [c.service for c in db.scalars(select(RootCauseCandidate).where(RootCauseCandidate.incident_id == incident.id).order_by(RootCauseCandidate.rank))]
        report = db.scalars(select(InvestigationReport).where(InvestigationReport.incident_id == incident.id).order_by(InvestigationReport.version.desc())).first()
        keys = {e.key for e in db.scalars(select(Evidence).where(Evidence.incident_id == incident.id))}
        content = report.content if report else {}
        claims = content.get("symptoms", []) + content.get("timeline", []) + content.get("alternatives", []) + [content.get("probable_root_cause", {})]
        cited = [k for c in claims for k in c.get("evidence", [])]
        result.update(
            incident_id=str(incident.id), truth=truth.root_service, truth_category=truth.category,
            rca_rank=_rank_of(truth.root_service, ranked), rca_top=ranked[:3], rca_uncertain=incident.root_cause_uncertain,
            category=db.scalar(select(RootCauseCandidate.category).where(RootCauseCandidate.incident_id == incident.id, RootCauseCandidate.rank == 1)),
            baseline_rank=_rank_of(truth.root_service, _most_errors_baseline(db, env.env_id, fault_start, fault_end)),
            report_claims=len(claims), report_claims_cited=len([c for c in claims if c.get("evidence")]),
            report_citations=len(cited), report_citations_valid=len([k for k in cited if k in keys]),
            report_root_matches_truth=content.get("probable_root_cause", {}).get("service") == truth.root_service,
            **_time_analysis(db, incident, start + timedelta(seconds=BS * total + 6)),
        )
    return result


def _time_analysis(db: Session, incident: Incident, now: datetime) -> dict:
    """Wall-clock cost of each analysis stage for one incident (changes are rolled back)."""
    timings = {}
    graph = load_graph(db, incident.env_id, incident.started_at - timedelta(hours=1), now)
    t = time.perf_counter()
    ranking = ranker.rank_incident(db, incident, graph, now, BS, evidence_builder.history_prior(db, incident))
    timings["rca_ms"] = (time.perf_counter() - t) * 1000
    db.refresh(incident, ["candidates"])
    t = time.perf_counter()
    evidence = evidence_builder.collect(db, incident, list(incident.candidates), now)
    timings["evidence_ms"] = (time.perf_counter() - t) * 1000
    t = time.perf_counter()
    hybrid_search(db, incident.org_id, evidence_builder.incident_query(incident), kinds=["incident", "runbook", "log_signature"], limit=10)
    timings["retrieval_ms"] = (time.perf_counter() - t) * 1000
    t = time.perf_counter()
    investigation.generate_deterministic(db, incident, list(incident.candidates), evidence, ranking.reasons, llm_configured=False)
    timings["report_ms"] = (time.perf_counter() - t) * 1000
    timings["investigation_total_ms"] = timings["rca_ms"] + timings["evidence_ms"] + timings["report_ms"]
    db.rollback()
    return {k: round(v, 2) for k, v in timings.items()}


def evaluate_retrieval(db: Session, org_id, runs: list[dict]) -> dict:
    """Similar-incident retrieval: an incident is relevant to a query incident when it came from the same fault scenario."""
    labelled = {r["incident_id"]: r["scenario"] for r in runs if r.get("incident_id")}
    out = {}
    for mode in ("hybrid", "keyword", "vector"):
        recall5, recall10, rr, ndcg, latencies = [], [], [], [], []
        for incident_id, scenario in labelled.items():
            relevant = {i for i, s in labelled.items() if s == scenario and i != incident_id}
            if not relevant:
                continue
            incident = db.get(Incident, uuid.UUID(incident_id))
            t = time.perf_counter()
            hits = [h.ref_id for h in hybrid_search(db, org_id, evidence_builder.incident_query(incident), kinds=["incident"], exclude_ref=incident_id, limit=10, mode=mode)]
            latencies.append((time.perf_counter() - t) * 1000)
            recall5.append(len(relevant & set(hits[:5])) / min(len(relevant), 5))
            recall10.append(len(relevant & set(hits[:10])) / min(len(relevant), 10))
            first = next((rank for rank, h in enumerate(hits, 1) if h in relevant), None)
            rr.append(1 / first if first else 0.0)
            dcg = sum(1 / math.log2(rank + 1) for rank, h in enumerate(hits, 1) if h in relevant)
            ideal = sum(1 / math.log2(rank + 1) for rank in range(1, min(len(relevant), 10) + 1))
            ndcg.append(dcg / ideal if ideal else 0.0)
        if recall5:
            out[mode] = {
                "queries": len(recall5), "recall_at_5": round(statistics.mean(recall5), 4), "recall_at_10": round(statistics.mean(recall10), 4),
                "mrr": round(statistics.mean(rr), 4), "ndcg_at_10": round(statistics.mean(ndcg), 4),
                "latency_p50_ms": round(percentile(latencies, 0.5), 2), "latency_p95_ms": round(percentile(latencies, 0.95), 2),
            }
    return out


def summarize(runs: list[dict]) -> dict:
    faults = [r for r in runs if r["is_fault"]]
    detected = [r for r in faults if r["detected"]]
    tp, fn = len(detected), len(faults) - len(detected)
    fp = sum(r["false_incidents"] for r in runs)
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if faults else None
    healthy_buckets = sum(r["healthy_buckets"] for r in runs)

    base_tp = sum(1 for r in faults if r["threshold_baseline"]["detected"])
    base_fp = sum(r["threshold_baseline"]["alerts_outside"] for r in runs)
    base_precision = base_tp / (base_tp + base_fp) if base_tp + base_fp else None
    base_recall = base_tp / len(faults) if faults else None

    def f1(p, r):
        return round(2 * p * r / (p + r), 4) if p and r else None

    ranked = [r for r in detected if r.get("rca_rank") is not None or "rca_rank" in r]
    ranks = [r["rca_rank"] for r in ranked]
    base_ranks = [r["baseline_rank"] for r in ranked]

    def top(k, values):
        return round(sum(1 for v in values if v is not None and v <= k) / len(values), 4) if values else None

    def mrr(values):
        return round(statistics.mean(1 / v if v else 0.0 for v in values), 4) if values else None

    def lat(key):
        values = [r[key] for r in ranked if key in r]
        return {"p50": round(percentile(values, 0.5), 2), "p95": round(percentile(values, 0.95), 2), "max": round(max(values), 2)} if values else None

    incidents_in_window = sum(r["incidents_in_window"] for r in faults)
    claims = sum(r.get("report_claims", 0) for r in ranked)
    citations = sum(r.get("report_citations", 0) for r in ranked)
    latencies = [r["detection_latency_s"] for r in detected if r["detection_latency_s"] is not None]
    base_latencies = [r["threshold_baseline"]["latency_s"] for r in faults if r["threshold_baseline"]["latency_s"] is not None]
    return {
        "runs": len(runs), "fault_runs": len(faults), "control_runs": len(runs) - len(faults),
        "detection": {
            "true_positives": tp, "false_negatives": fn, "false_positive_incidents": fp,
            "precision": round(precision, 4) if precision is not None else None, "recall": round(recall, 4) if recall is not None else None,
            "f1": f1(precision, recall), "false_incidents_per_healthy_bucket": round(fp / healthy_buckets, 5) if healthy_buckets else None,
            "healthy_buckets_evaluated": healthy_buckets,
            "detection_latency_s": {"mean": round(statistics.mean(latencies), 1), "p95": percentile(latencies, 0.95), "max": max(latencies)} if latencies else None,
            "missed": [f"{r['scenario']}#{r['seed']}@{r['ratio']}" for r in faults if not r["detected"]],
        },
        "detection_threshold_baseline": {
            "rule": f"error_rate > {THRESHOLD_ERROR_RATE} or p95 > {THRESHOLD_P95_MS} ms for 2 intervals, per service",
            "true_positives": base_tp, "false_positive_alerts": base_fp,
            "precision": round(base_precision, 4) if base_precision is not None else None, "recall": round(base_recall, 4) if base_recall is not None else None,
            "f1": f1(base_precision, base_recall),
            "alerts_per_detected_fault": round(sum(r["threshold_baseline"]["alerts_in_window"] for r in faults) / base_tp, 2) if base_tp else None,
            "detection_latency_s": {"mean": round(statistics.mean(base_latencies), 1), "max": max(base_latencies)} if base_latencies else None,
        },
        "correlation": {
            "faults_with_exactly_one_incident": round(sum(1 for r in faults if r["incidents_in_window"] == 1) / len(faults), 4) if faults else None,
            "duplicate_incident_rate": round((incidents_in_window - len(detected)) / incidents_in_window, 4) if incidents_in_window else None,
            "missed_incident_rate": round(fn / len(faults), 4) if faults else None,
            "incidents_per_detected_fault": round(incidents_in_window / len(detected), 3) if detected else None,
        },
        "root_cause": {
            "evaluated_incidents": len(ranked), "top1": top(1, ranks), "top3": top(3, ranks), "mrr": mrr(ranks),
            "marked_uncertain": round(sum(1 for r in ranked if r.get("rca_uncertain")) / len(ranked), 4) if ranked else None,
            "category_match": round(sum(1 for r in ranked if r.get("category") == r.get("truth_category")) / len(ranked), 4) if ranked else None,
            "wrong_top1": [f"{r['scenario']}#{r['seed']}@{r['ratio']}: got {r['rca_top'][:1]}, truth {r['truth']}" for r in ranked if r["rca_rank"] != 1],
        },
        "root_cause_most_errors_baseline": {"top1": top(1, base_ranks), "top3": top(3, base_ranks), "mrr": mrr(base_ranks)},
        "reports_deterministic": {
            "reports": len(ranked),
            "root_cause_statement_matches_ground_truth": round(sum(1 for r in ranked if r.get("report_root_matches_truth")) / len(ranked), 4) if ranked else None,
            "citation_validity": round(sum(r.get("report_citations_valid", 0) for r in ranked) / citations, 4) if citations else None,
            "claims_with_citation": round(sum(r.get("report_claims_cited", 0) for r in ranked) / claims, 4) if claims else None,
            "unsupported_claim_rate": round(1 - sum(r.get("report_claims_cited", 0) for r in ranked) / claims, 4) if claims else None,
            "note": "Deterministic reports cite evidence by construction; these rates verify the generator, not an LLM.",
        },
        "latency_ms": {"root_cause_ranking": lat("rca_ms"), "evidence_collection": lat("evidence_ms"), "hybrid_retrieval": lat("retrieval_ms"),
                       "deterministic_report": lat("report_ms"), "investigation_total": lat("investigation_total_ms")},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seeds", type=int, default=3)
    parser.add_argument("--ratios", default="1.0,0.6", help="fraction of requests affected by the fault")
    parser.add_argument("--scenarios", default="", help="comma-separated subset (default: all)")
    parser.add_argument("--out", default="../eval/results")
    args = parser.parse_args()

    scenarios = [s for s in args.scenarios.split(",") if s] or [s for s in FAULTS if s != "traffic_spike"] + list(CONTROLS)
    ratios = [float(r) for r in args.ratios.split(",")]
    started = time.time()
    with SessionLocal() as db:
        ensure_partitions(db.connection())
        user = User(email=f"eval-{uuid.uuid4().hex[:8]}@sentinel.local", password_hash="!", full_name="Evaluation run")  # noqa: S106 - unusable hash, the account cannot sign in
        db.add(user)
        db.flush()
        org = identity.create_organization(db, user, f"evaluation-{datetime.now(UTC):%Y%m%d-%H%M%S}")
        db.flush()
        db.get(Subscription, org.id).overrides = {"max_projects": 100000}
        db.commit()

        runs = []
        for scenario in scenarios:
            for seed in range(1, args.seeds + 1):
                for ratio in ratios if scenario not in CONTROLS else [1.0]:
                    t = time.time()
                    run = run_scenario(db, org, scenario, seed, ratio)
                    runs.append(run)
                    print(f"{scenario:<20} seed={seed} ratio={ratio:<4} detected={run['detected']!s:<5} incidents={run['incidents_in_window']} false={run['false_incidents']} "
                          f"rca_rank={run.get('rca_rank')} latency={run.get('detection_latency_s')} ({time.time() - t:.1f}s)", flush=True)
        summary = summarize(runs)
        summary["retrieval"] = evaluate_retrieval(db, org.id, runs)

    result = {
        "generated_at": datetime.now(UTC).isoformat(), "duration_s": round(time.time() - started, 1),
        "dataset": {
            "kind": "simulated", "generator": "app.evaluation.simulator", "topology": "checkout -> payment -> db-service; checkout -> inventory -> db-service",
            "bucket_seconds": BS, "baseline_buckets": BASELINE, "fault_buckets": FAULT, "recovery_buckets": RECOVERY, "requests_per_bucket": 30,
            "scenarios": scenarios, "seeds": args.seeds, "fault_ratios": ratios,
        },
        "config": {"embedding_model": get_embedder().name, "persistence_buckets": settings.anomaly_persistence_buckets,
                   "min_baseline_buckets": settings.min_baseline_buckets, "ranker": ranker.RANKER_VERSION, "llm_provider": settings.llm_provider},
        "hardware": {"machine": platform.machine(), "processor": platform.processor() or platform.uname().processor, "python": platform.python_version(), "system": platform.platform()},
        "summary": summary, "runs": runs,
    }
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"offline-{datetime.now(UTC):%Y%m%dT%H%M%SZ}.json"
    path.write_text(json.dumps(result, indent=2, default=str))
    print(json.dumps(summary, indent=2, default=str))
    print(f"\nwrote {path}")


if __name__ == "__main__":
    main()
