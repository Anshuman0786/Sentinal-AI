"""Model registry: versioned artifacts on disk, lifecycle state in PostgreSQL.

Stages: candidate -> production -> archived (or rejected). Only `production`
models are used for inference. Artifacts are joblib files written by SentinelAI's
own workers; they are never loaded from user-supplied paths.
"""

import hashlib
import logging
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import joblib
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import ModelVersion, utcnow

logger = logging.getLogger(__name__)
_cache: dict[tuple, tuple[float, str, object]] = {}
CACHE_SECONDS = 60


def dataset_hash(*arrays) -> str:
    digest = hashlib.sha256()
    for array in arrays:
        digest.update(memoryview(array).tobytes() if hasattr(array, "tobytes") else repr(array).encode())
    return digest.hexdigest()


def register(
    db: Session, *, kind: str, artifact: object, org_id: uuid.UUID | None = None, env_id: uuid.UUID | None = None,
    scope: str = "", params: dict | None = None, metrics: dict | None = None, data_hash: str = "", rows: int = 0, notes: str = "",
) -> ModelVersion:
    version = f"{kind}-{datetime.now(UTC):%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:6]}"
    directory = Path(settings.model_dir) / kind / (str(env_id) if env_id else "global")
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{version}.joblib"
    joblib.dump(artifact, path)
    row = ModelVersion(
        org_id=org_id, env_id=env_id, kind=kind, scope=scope, version=version, stage="candidate", artifact_path=str(path),
        dataset_hash=data_hash, training_rows=rows, params=params or {}, metrics=metrics or {}, notes=notes,
    )
    db.add(row)
    db.flush()
    return row


def _same_env(env_id: uuid.UUID | None):
    """Platform-wide models have no environment; SQL needs IS NULL for that case."""
    return ModelVersion.env_id.is_(None) if env_id is None else ModelVersion.env_id == env_id


def production(db: Session, kind: str, env_id: uuid.UUID | None, scope: str = "") -> ModelVersion | None:
    db.flush()  # stage changes made earlier in this transaction must be visible
    return db.scalar(
        select(ModelVersion)
        .where(ModelVersion.kind == kind, _same_env(env_id), ModelVersion.scope == scope, ModelVersion.stage == "production")
        .order_by(ModelVersion.promoted_at.desc())
    )


def load_production(db: Session, kind: str, env_id: uuid.UUID | None, scope: str = "") -> tuple[str, object] | None:
    """Return (version, artifact) of the production model, cached briefly per process."""
    key = (kind, env_id, scope)
    cached = _cache.get(key)
    if cached and cached[0] > time.monotonic():
        return (cached[1], cached[2]) if cached[2] is not None else None
    row = production(db, kind, env_id, scope)
    artifact = None
    if row is not None:
        try:
            artifact = joblib.load(row.artifact_path)
        except (OSError, EOFError, ValueError) as exc:
            logger.error("model artifact could not be loaded", extra={"version": row.version, "error": str(exc)})
    _cache[key] = (time.monotonic() + CACHE_SECONDS, row.version if row else "", artifact)
    return (row.version, artifact) if artifact is not None else None


def promote(db: Session, model: ModelVersion, *, user_id: uuid.UUID | None = None, note: str = "") -> ModelVersion:
    """Make `model` the production model for its scope; the previous one is archived, not deleted."""
    current = production(db, model.kind, model.env_id, model.scope)
    if current is not None and current.id != model.id:
        current.stage = "archived"
    model.stage, model.promoted_at, model.promoted_by = "production", utcnow(), user_id
    if note:
        model.notes = (model.notes + "\n" + note).strip()
    _cache.pop((model.kind, model.env_id, model.scope), None)
    return model


def rollback(db: Session, kind: str, env_id: uuid.UUID | None, scope: str = "", *, user_id: uuid.UUID | None = None) -> ModelVersion | None:
    """Archive the production model and restore the most recently archived one."""
    current = production(db, kind, env_id, scope)
    previous = db.scalar(
        select(ModelVersion)
        .where(ModelVersion.kind == kind, _same_env(env_id), ModelVersion.scope == scope, ModelVersion.stage == "archived")
        .order_by(ModelVersion.promoted_at.desc())
    )
    if previous is None:
        return None
    if current is not None:
        current.stage = "archived"
        current.notes = (current.notes + "\nrolled back").strip()
    previous.stage, previous.promoted_at, previous.promoted_by = "production", utcnow(), user_id
    _cache.pop((kind, env_id, scope), None)
    return previous
