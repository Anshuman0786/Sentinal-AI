"""Data retention: per-plan deletes, partition drops and housekeeping."""

import logging
from datetime import timedelta

from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.billing.plans import effective_plan
from app.config import settings
from app.models import AuthToken, EmailOutbox, Environment, Notification, NotificationDelivery, Organization, utcnow
from app.models import Session as LoginSession
from app.telemetry.schema import drop_expired_partitions, ensure_partitions

logger = logging.getLogger(__name__)
DERIVED_RETENTION_DAYS = 35  # rollups outlive raw data so trends stay visible


def apply_retention(db: Session) -> dict:
    """Run all retention work. Each statement is bounded by time and environment."""
    now = utcnow()
    summary: dict = {"deleted": {}}
    ensure_partitions(db.connection())
    summary["dropped_partitions"] = drop_expired_partitions(db.connection(), keep_days=settings.max_retention_days)
    db.commit()

    for org in db.scalars(select(Organization)):
        days = min(effective_plan(db, org.id).retention_days, settings.max_retention_days)
        cutoff = now - timedelta(days=days)
        env_ids = list(db.scalars(select(Environment.id).where(Environment.org_id == org.id)))
        if not env_ids:
            continue
        for table, column in (("spans", "start_time"), ("logs", "ts"), ("metric_points", "ts")):
            result = db.execute(text(f"DELETE FROM {table} WHERE env_id = ANY(:envs) AND {column} < :cutoff"), {"envs": env_ids, "cutoff": cutoff})
            summary["deleted"][table] = summary["deleted"].get(table, 0) + result.rowcount
        derived_cutoff = now - timedelta(days=max(days, DERIVED_RETENTION_DAYS))
        for table in ("service_stats", "service_edges", "metric_rollups"):
            db.execute(text(f"DELETE FROM {table} WHERE env_id = ANY(:envs) AND bucket < :cutoff"), {"envs": env_ids, "cutoff": derived_cutoff})
        db.commit()

    # Housekeeping of short-lived rows.
    db.execute(delete(LoginSession).where(LoginSession.expires_at < now - timedelta(days=7)))
    db.execute(delete(AuthToken).where(AuthToken.expires_at < now - timedelta(days=7)))
    db.execute(delete(EmailOutbox).where(EmailOutbox.status != "pending", EmailOutbox.created_at < now - timedelta(days=14)))
    db.execute(delete(NotificationDelivery).where(NotificationDelivery.status != "pending", NotificationDelivery.created_at < now - timedelta(days=30)))
    db.execute(delete(Notification).where(Notification.created_at < now - timedelta(days=60)))
    db.commit()
    logger.info("retention applied", extra=summary)
    return summary
