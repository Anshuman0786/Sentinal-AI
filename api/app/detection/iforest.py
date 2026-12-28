"""Per-service multivariate anomaly detection with Isolation Forest.

One model per (environment, service), trained on that service's own recent
history. It complements the univariate detectors by catching unusual
combinations (for example moderate latency and error increases together).

Promotion policy (automatic, because the model is an unsupervised per-service
baseline, not a shared classifier):
  1. hold out the most recent 20% of training buckets,
  2. reject the candidate if it flags more than MAX_HOLDOUT_FLAG_RATE of them,
  3. replace an existing production model only if the candidate's hold-out flag
     rate is not worse, or the production model has drifted from current data.
"""

import logging
import uuid
from dataclasses import dataclass

import numpy as np
from sklearn.ensemble import IsolationForest
from sqlalchemy.orm import Session

from app.mlops import registry

logger = logging.getLogger(__name__)
KIND = "isolation_forest"
FEATURES = ("request_rate", "error_rate", "latency_p50", "latency_p95", "log_error_rate")
MAX_HOLDOUT_FLAG_RATE = 0.05
DRIFT_PSI_THRESHOLD = 0.25
RANDOM_STATE = 17


@dataclass
class ForestArtifact:
    model: IsolationForest
    center: np.ndarray  # per-feature median of training data (also used for imputation)
    scale: np.ndarray  # per-feature robust scale
    threshold: float  # decision_function values below this are anomalous
    reference: np.ndarray  # scaled training sample kept for drift checks


def build_features(requests, errors, p50, p95, log_errors, bucket_seconds: int) -> np.ndarray:
    """Feature matrix, one row per bucket. NaN marks a missing value."""
    requests = np.asarray(requests, dtype=float)
    with np.errstate(divide="ignore", invalid="ignore"):
        error_rate = np.where(requests > 0, np.asarray(errors, dtype=float) / requests, 0.0)
    return np.column_stack(
        [
            np.log1p(requests / bucket_seconds),
            error_rate,
            np.log1p(np.asarray(p50, dtype=float)),
            np.log1p(np.asarray(p95, dtype=float)),
            np.log1p(np.asarray(log_errors, dtype=float) / bucket_seconds),
        ]
    )


def _scale(features: np.ndarray, center: np.ndarray, scale: np.ndarray) -> np.ndarray:
    filled = np.where(np.isfinite(features), features, center)  # impute missing with the training median
    return (filled - center) / scale


def fit(features: np.ndarray) -> tuple[ForestArtifact, dict]:
    """Train on `features` (rows with requests only) and evaluate on a chronological hold-out."""
    split = int(len(features) * 0.8)
    train, holdout = features[:split], features[split:]
    center = np.nanmedian(train, axis=0)
    center = np.where(np.isfinite(center), center, 0.0)
    q75, q25 = np.nanpercentile(train, 75, axis=0), np.nanpercentile(train, 25, axis=0)
    scale = np.maximum(np.where(np.isfinite(q75 - q25), q75 - q25, 0.0), np.maximum(np.abs(center) * 0.05, 0.01))
    scaled = _scale(train, center, scale)
    model = IsolationForest(n_estimators=100, contamination="auto", random_state=RANDOM_STATE, n_jobs=1).fit(scaled)
    train_scores = model.decision_function(scaled)
    # Threshold below the bulk of training scores: only clear outliers count.
    threshold = float(min(np.percentile(train_scores, 0.5), -0.05))
    artifact = ForestArtifact(model, center, scale, threshold, scaled[-500:])
    holdout_flag_rate = float(np.mean(model.decision_function(_scale(holdout, center, scale)) < threshold)) if len(holdout) else 0.0
    metrics = {
        "train_rows": int(len(train)), "holdout_rows": int(len(holdout)),
        "holdout_flag_rate": round(holdout_flag_rate, 4), "threshold": round(threshold, 4),
    }
    return artifact, metrics


def population_stability_index(reference: np.ndarray, current: np.ndarray, bins: int = 10) -> float:
    """Maximum per-feature PSI between two scaled samples. >0.25 is conventionally 'significant shift'."""
    worst = 0.0
    for col in range(reference.shape[1]):
        edges = np.unique(np.quantile(reference[:, col], np.linspace(0, 1, bins + 1)))
        if edges.size < 3:
            continue
        edges[0], edges[-1] = -np.inf, np.inf
        ref = np.histogram(reference[:, col], edges)[0] / len(reference) + 1e-4
        cur = np.histogram(current[:, col], edges)[0] / len(current) + 1e-4
        worst = max(worst, float(np.sum((cur - ref) * np.log(cur / ref))))
    return worst


def score(artifact: ForestArtifact, features: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return (decision scores, scaled features). Lower score = more anomalous."""
    scaled = _scale(features, artifact.center, artifact.scale)
    return artifact.model.decision_function(scaled), scaled


def train_and_maybe_promote(db: Session, *, org_id: uuid.UUID, env_id: uuid.UUID, service: str, features: np.ndarray) -> dict:
    """Train a candidate for one service and apply the promotion policy. Returns a decision record."""
    artifact, metrics = fit(features)
    candidate = registry.register(
        db, kind=KIND, artifact=artifact, org_id=org_id, env_id=env_id, scope=service,
        params={"features": FEATURES, "n_estimators": 100, "random_state": RANDOM_STATE},
        metrics=metrics, data_hash=registry.dataset_hash(features), rows=len(features),
    )
    decision = {"version": candidate.version, "promoted": False, "reason": "", **metrics}
    if metrics["holdout_flag_rate"] > MAX_HOLDOUT_FLAG_RATE:
        candidate.stage = "rejected"
        decision["reason"] = f"hold-out flag rate {metrics['holdout_flag_rate']:.3f} exceeds {MAX_HOLDOUT_FLAG_RATE}"
    else:
        current = registry.load_production(db, KIND, env_id, service)
        if current is None:
            decision.update(promoted=True, reason="no production model")
        else:
            _, current_artifact = current
            holdout = features[int(len(features) * 0.8) :]
            current_scores, current_scaled = score(current_artifact, holdout)
            current_rate = float(np.mean(current_scores < current_artifact.threshold))
            drift = population_stability_index(current_artifact.reference, current_scaled) if len(holdout) >= 20 else 0.0
            decision.update(production_holdout_flag_rate=round(current_rate, 4), production_drift_psi=round(drift, 4))
            if drift > DRIFT_PSI_THRESHOLD:
                decision.update(promoted=True, reason=f"production model drifted (PSI {drift:.2f})")
            elif metrics["holdout_flag_rate"] <= current_rate:
                decision.update(promoted=True, reason="candidate hold-out flag rate is not worse than production")
            else:
                decision["reason"] = "production model performs at least as well; kept"
        if decision["promoted"]:
            registry.promote(db, candidate, note=decision["reason"])
    candidate.metrics = {**candidate.metrics, "decision": decision["reason"], **{k: v for k, v in decision.items() if k.startswith("production_")}}
    logger.info("isolation forest trained", extra={"service": service, **decision})
    return decision
