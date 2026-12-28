"""Usage metering.

Telemetry volume is counted by the ingestion gateway in Redis (fast path) and
flushed to `usage_records` here. Other metered actions (LLM investigations,
tokens) are written directly in the transaction that performs them.
"""

import logging
import uuid
from datetime import UTC, date, datetime

import redis
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.cache import get_redis
from app.models import UsageRecord

logger = logging.getLogger(__name__)
TELEMETRY_METRICS = ("traces", "logs", "metrics", "events", "bytes")


def add(db: Session, org_id: uuid.UUID, project_id: uuid.UUID, metric: str, quantity: int, day: date | None = None) -> None:
    stmt = insert(UsageRecord).values(org_id=org_id, project_id=project_id, day=day or datetime.now(UTC).date(), metric=metric, quantity=quantity)
    db.execute(stmt.on_conflict_do_update(index_elements=["org_id", "project_id", "day", "metric"], set_={"quantity": UsageRecord.quantity + stmt.excluded.quantity}))


def month_total(db: Session, org_id: uuid.UUID, metrics: tuple[str, ...], today: date | None = None) -> int:
    today = today or datetime.now(UTC).date()
    return int(
        db.scalar(
            select(func.coalesce(func.sum(UsageRecord.quantity), 0)).where(
                UsageRecord.org_id == org_id, UsageRecord.metric.in_(metrics), UsageRecord.day >= today.replace(day=1)
            )
        )
    )


def flush_ingest_counters(db: Session) -> int:
    """Copy the gateway's daily Redis counters into PostgreSQL.

    Values are written as absolutes with GREATEST, so flushing repeatedly is
    idempotent and a Redis restart cannot lower a recorded total.
    """
    client = get_redis()
    flushed = 0
    try:
        for key in client.scan_iter(match="usage:d:*", count=200):
            _, _, org_id, project_id, day = key.split(":")
            values = client.hgetall(key)
            for metric, quantity in values.items():
                stmt = insert(UsageRecord).values(
                    org_id=org_id, project_id=project_id, day=datetime.strptime(day, "%Y%m%d").date(), metric=metric, quantity=int(quantity)
                )
                db.execute(stmt.on_conflict_do_update(
                    index_elements=["org_id", "project_id", "day", "metric"],
                    set_={"quantity": func.greatest(UsageRecord.quantity, stmt.excluded.quantity)},
                ))
                flushed += 1
    except redis.RedisError as exc:
        logger.warning("usage flush skipped: redis unavailable", extra={"error": str(exc)})
    return flushed
