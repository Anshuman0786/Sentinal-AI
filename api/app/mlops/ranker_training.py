"""Learned root-cause ranker: dataset preparation, training, validation and quality gate.

Labels come from two sources, both recorded per incident:
  * fault-injection ground truth (`fault_labels`, demo environments only),
  * engineer feedback (`feedback.actual_service`, or a "correct" verdict on a candidate).
Each ranked candidate becomes one row: the nine explainable factor values plus a
binary label (is this the true root cause). The model is a gradient-boosted
classifier (scikit-learn HistGradientBoosting, an XGBoost-equivalent that needs no
extra dependency).

A trained model is only ever registered as a *candidate*. It is used for
inference after a person promotes it (CLI or dashboard), and only if it passed
the quality gate against the weighted baseline on held-out incidents.
"""

import hashlib
import json
import random
import uuid
from dataclasses import dataclass

import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.mlops import registry
from app.models import FaultLabel, Feedback, Incident, ModelVersion, RootCauseCandidate
from app.rca.ranker import FEATURES, LEARNED_KIND, WEIGHTS

MIN_INCIDENTS = 40
HOLDOUT_FRACTION = 0.25
SEED = 17


@dataclass
class Dataset:
    incident_ids: list[uuid.UUID]
    groups: dict[uuid.UUID, list[tuple[str, list[float], int]]]  # incident -> [(service, features, label)]
    version: str  # content hash


def build_dataset(db: Session) -> Dataset:
    truth: dict[uuid.UUID, str] = {}
    for fb in db.scalars(select(Feedback).where(Feedback.target == "root_cause").order_by(Feedback.created_at)):
        if fb.actual_service:
            truth[fb.incident_id] = fb.actual_service
        elif fb.verdict == "correct" and fb.candidate_service:
            truth[fb.incident_id] = fb.candidate_service
    labels = db.scalars(select(FaultLabel)).all()
    if labels:
        for incident in db.scalars(select(Incident).where(Incident.env_id.in_({label.env_id for label in labels}), Incident.merged_into_id.is_(None))):
            match = next((label for label in labels if label.env_id == incident.env_id and label.started_at <= incident.started_at <= (label.ended_at or incident.started_at)), None)
            if match:
                truth.setdefault(incident.id, match.root_service)

    groups: dict[uuid.UUID, list[tuple[str, list[float], int]]] = {}
    if truth:
        for c in db.scalars(select(RootCauseCandidate).where(RootCauseCandidate.incident_id.in_(truth)).order_by(RootCauseCandidate.incident_id, RootCauseCandidate.rank)):
            features = [float(c.factors.get(f, {}).get("value", 0.0)) for f in FEATURES]
            groups.setdefault(c.incident_id, []).append((c.service, features, int(c.service == truth[c.incident_id])))
    # Keep only incidents where the true cause is among the candidates and there is something to rank.
    groups = {i: rows for i, rows in groups.items() if len(rows) > 1 and any(label for _, _, label in rows)}
    ids = sorted(groups, key=str)
    digest = hashlib.sha256(json.dumps([[str(i), groups[i]] for i in ids], default=str).encode()).hexdigest()
    return Dataset(ids, groups, digest)


def _top1(groups, ids, score) -> float:
    hits = 0
    for incident_id in ids:
        rows = groups[incident_id]
        best = max(range(len(rows)), key=lambda i: score(rows[i][1]))
        hits += rows[best][2]
    return hits / len(ids) if ids else 0.0


def train(db: Session, *, min_incidents: int = MIN_INCIDENTS) -> dict:
    """Train and register a candidate. Returns a report; `registered` is False when gated out."""
    data = build_dataset(db)
    report: dict = {"labelled_incidents": len(data.incident_ids), "dataset_version": data.version[:16], "registered": False}
    if len(data.incident_ids) < min_incidents:
        report["reason"] = f"need at least {min_incidents} labelled incidents with the true cause among the candidates"
        return report

    ids = list(data.incident_ids)
    random.Random(SEED).shuffle(ids)  # split by incident so candidates of one incident never straddle the split
    cut = max(1, int(len(ids) * (1 - HOLDOUT_FRACTION)))
    train_ids, test_ids = ids[:cut], ids[cut:]
    x = np.asarray([row[1] for i in train_ids for row in data.groups[i]])
    y = np.asarray([row[2] for i in train_ids for row in data.groups[i]])
    model = HistGradientBoostingClassifier(max_depth=3, max_iter=120, learning_rate=0.08, l2_regularization=1.0, class_weight="balanced", random_state=SEED).fit(x, y)

    weights = np.asarray([WEIGHTS[f] for f in FEATURES])
    baseline_top1 = _top1(data.groups, test_ids, lambda f: float(np.dot(weights, f)))
    learned_top1 = _top1(data.groups, test_ids, lambda f: float(model.predict_proba(np.asarray([f]))[0, 1]))
    blended_top1 = _top1(data.groups, test_ids, lambda f: 0.5 * float(np.dot(weights, f)) + 0.5 * float(model.predict_proba(np.asarray([f]))[0, 1]))
    metrics = {
        "train_incidents": len(train_ids), "holdout_incidents": len(test_ids), "train_rows": int(len(y)),
        "holdout_top1_weighted_baseline": round(baseline_top1, 4), "holdout_top1_learned": round(learned_top1, 4),
        "holdout_top1_blended": round(blended_top1, 4),
    }
    report.update(metrics)
    # Quality gate: the blend that production would use must not be worse than the explainable baseline.
    if blended_top1 + 1e-9 < baseline_top1:
        report["reason"] = "quality gate failed: blended ranking is worse than the weighted baseline on held-out incidents"
        return report
    row = registry.register(
        db, kind=LEARNED_KIND, artifact=model, params={"features": list(FEATURES), "model": "HistGradientBoostingClassifier", "seed": SEED},
        metrics=metrics, data_hash=data.version, rows=int(len(y)), notes="Awaiting manual promotion.",
    )
    report.update(registered=True, version=row.version, model_id=str(row.id), stage=row.stage)
    return report


def production_model(db: Session) -> ModelVersion | None:
    return registry.production(db, LEARNED_KIND, None, "")
