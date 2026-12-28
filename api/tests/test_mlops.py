"""Model registry lifecycle, Isolation Forest gating and learned-ranker training."""

import uuid

import numpy as np

from app.detection import iforest
from app.mlops import ranker_training, registry
from app.models import Feedback, Incident, ModelVersion, RootCauseCandidate, utcnow
from app.rca.ranker import FEATURES


def _features(rng, n, *, shift=0.0):
    return iforest.build_features(rng.normal(60 + shift, 4, n).clip(1), rng.poisson(0.3, n), rng.normal(20, 2, n).clip(1), rng.normal(45, 4, n).clip(1), rng.poisson(0.2, n), 60)


def test_registry_promote_and_rollback_keep_history(db, account):
    org, env = uuid.UUID(account.org_id), None
    first = registry.register(db, kind="isolation_forest", artifact={"v": 1}, org_id=org, env_id=env, scope="svc")
    second = registry.register(db, kind="isolation_forest", artifact={"v": 2}, org_id=org, env_id=env, scope="svc")
    assert first.stage == second.stage == "candidate" and registry.load_production(db, "isolation_forest", env, "svc") is None
    registry.promote(db, first)
    registry.promote(db, second)
    db.commit()
    assert (first.stage, second.stage) == ("archived", "production")
    assert registry.load_production(db, "isolation_forest", env, "svc")[1] == {"v": 2}
    restored = registry.rollback(db, "isolation_forest", env, "svc")
    db.commit()
    assert restored.id == first.id and (first.stage, second.stage) == ("production", "archived")
    assert registry.load_production(db, "isolation_forest", env, "svc")[1] == {"v": 1}


def test_isolation_forest_flags_outliers_and_is_reproducible():
    rng = np.random.default_rng(3)
    data = _features(rng, 400)
    a, metrics = iforest.fit(data)
    b, _ = iforest.fit(data)
    assert metrics["holdout_flag_rate"] <= iforest.MAX_HOLDOUT_FLAG_RATE
    outage = iforest.build_features([60, 58], [40, 45], [900, 950], [2500, 2600], [30, 40], 60)
    scores, scaled = iforest.score(a, outage)
    assert np.all(scores < a.threshold) and scaled[-1, 1:].max() > 4
    assert np.allclose(scores, iforest.score(b, outage)[0]), "same data and seed give the same model"
    normal_scores, _ = iforest.score(a, _features(np.random.default_rng(9), 200))
    assert np.mean(normal_scores < a.threshold) < 0.05


def test_newer_model_does_not_replace_production_unless_it_earns_it(db, account):
    org, env = uuid.UUID(account.org_id), uuid.UUID(account.project()["environments"][0]["id"])
    rng = np.random.default_rng(5)
    first = iforest.train_and_maybe_promote(db, org_id=org, env_id=env, service="api", features=_features(rng, 300))
    assert first["promoted"] and first["reason"] == "no production model"
    db.commit()
    registry._cache.clear()
    # A candidate trained on data whose most recent fifth is erratic fails the hold-out gate and is rejected.
    noisy = _features(rng, 300)
    noisy[240:, 1] = rng.uniform(0.3, 0.9, 60)
    noisy[240:, 3] += rng.uniform(1, 3, 60)
    second = iforest.train_and_maybe_promote(db, org_id=org, env_id=env, service="api", features=noisy)
    db.commit()
    assert not second["promoted"] and "exceeds" in second["reason"]
    stages = {m.version: m.stage for m in db.query(ModelVersion).filter(ModelVersion.scope == "api")}
    assert stages[first["version"]] == "production" and stages[second["version"]] == "rejected"
    # After a genuine shift in normal behaviour, drift is detected and the new model takes over.
    registry._cache.clear()
    third = iforest.train_and_maybe_promote(db, org_id=org, env_id=env, service="api", features=_features(rng, 300, shift=400))
    assert third["promoted"] and "drift" in third["reason"]


def test_learned_ranker_needs_enough_labels_and_is_never_auto_promoted(db, account):
    org = uuid.UUID(account.org_id)
    project = account.project()
    env = uuid.UUID(project["environments"][0]["id"])
    assert ranker_training.train(db)["registered"] is False

    rng = np.random.default_rng(11)
    for n in range(60):
        incident = Incident(org_id=org, project_id=uuid.UUID(project["id"]), env_id=env, number=n + 1, title=f"i{n}", severity="high",
                            started_at=utcnow(), last_activity_at=utcnow(), updated_at=utcnow(), affected_services=["a", "b", "c"])
        db.add(incident)
        db.flush()
        for rank, service in enumerate(("a", "b", "c"), 1):
            is_cause = service == "a"
            values = {f: float(np.clip(rng.normal(0.8 if is_cause else 0.25, 0.15), 0, 1)) for f in FEATURES}
            db.add(RootCauseCandidate(org_id=org, incident_id=incident.id, rank=rank, service=service, score=0.5, ranker_version="weighted-v1",
                                      factors={f: {"value": v, "weight": 0.1, "available": True, "note": ""} for f, v in values.items()}))
        db.add(Feedback(org_id=org, incident_id=incident.id, target="root_cause", verdict="correct", candidate_service="a"))
    db.commit()

    report = ranker_training.train(db)
    assert report["registered"] and report["stage"] == "candidate" and report["holdout_incidents"] >= 10
    assert report["holdout_top1_blended"] >= report["holdout_top1_weighted_baseline"]
    assert ranker_training.production_model(db) is None, "training alone never changes what production uses"
    assert ranker_training.train(db)["dataset_version"] == report["dataset_version"], "same data, same dataset version"
