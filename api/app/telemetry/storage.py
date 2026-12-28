"""Idempotent persistence of normalized telemetry.

Every statement is an upsert or `ON CONFLICT DO NOTHING` on a natural key, so a
Kafka redelivery of the same batch leaves the database unchanged.
"""

import logging
import time
import uuid
from collections import OrderedDict

from sqlalchemy import func, select, text, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import EnvironmentState, LogSignature, MetricSeries, OperationalEvent, Service
from app.observability import WRITER_DROPPED, WRITER_ROWS
from app.telemetry.normalize import Batch
from app.telemetry.tables import logs, metric_points, spans

logger = logging.getLogger(__name__)
CHUNK = 1000


class SeriesCache:
    """Maps a series identity to its id, bounded LRU. Also caches per-env series counts."""

    def __init__(self, capacity: int = 100_000) -> None:
        self._ids: OrderedDict[tuple, int] = OrderedDict()
        self._counts: dict[str, tuple[float, int]] = {}
        self._capacity = capacity

    def get(self, key: tuple) -> int | None:
        value = self._ids.get(key)
        if value is not None:
            self._ids.move_to_end(key)
        return value

    def put(self, key: tuple, series_id: int) -> None:
        self._ids[key] = series_id
        if len(self._ids) > self._capacity:
            self._ids.popitem(last=False)

    def series_count(self, db: Session, env_id: str) -> int:
        cached = self._counts.get(env_id)
        if cached and cached[0] > time.monotonic():
            return cached[1]
        count = db.scalar(select(func.count()).select_from(MetricSeries).where(MetricSeries.env_id == uuid.UUID(env_id))) or 0
        self._counts[env_id] = (time.monotonic() + 30, count)
        return count

    def added(self, env_id: str, n: int) -> None:
        expires, count = self._counts.get(env_id, (0.0, 0))
        self._counts[env_id] = (expires, count + n)


series_cache = SeriesCache()


def _chunks(rows: list[dict]):
    for start in range(0, len(rows), CHUNK):
        yield rows[start : start + CHUNK]


def _dedupe(rows: list[dict], *key_fields: str) -> list[dict]:
    """A single INSERT cannot contain the same conflict key twice."""
    seen: dict[tuple, dict] = {}
    for row in rows:
        seen.setdefault(tuple(row[f] for f in key_fields), row)
    return list(seen.values())


def _resolve_series(db: Session, batch: Batch) -> list[dict]:
    """Attach series ids to points, creating new series within the cardinality limit."""
    key_of = lambda s: (s["env_id"], s["service"], s["name"], s["attrs_hash"])  # noqa: E731
    missing: dict[tuple, dict] = {}
    for point in batch.points:
        key = key_of(point["series"])
        if series_cache.get(key) is None:
            missing.setdefault(key, point["series"])

    if missing:
        keys = list(missing)
        for chunk_start in range(0, len(keys), 500):
            chunk = keys[chunk_start : chunk_start + 500]
            found = db.execute(
                select(MetricSeries.id, MetricSeries.env_id, MetricSeries.service, MetricSeries.name, MetricSeries.attrs_hash).where(
                    tuple_(MetricSeries.env_id, MetricSeries.service, MetricSeries.name, MetricSeries.attrs_hash).in_(
                        [(uuid.UUID(k[0]), k[1], k[2], k[3]) for k in chunk]
                    )
                )
            )
            for sid, env_id, service, name, attrs_hash in found:
                key = (str(env_id), service, name, attrs_hash)
                series_cache.put(key, sid)
                missing.pop(key, None)

    if missing:
        to_create: list[dict] = []
        budget: dict[str, int] = {}
        for series in missing.values():
            env_id = series["env_id"]
            if env_id not in budget:
                budget[env_id] = series["max_series"] - series_cache.series_count(db, env_id)
            if budget[env_id] <= 0:
                continue  # cardinality limit reached: the series is not created and its points are dropped
            budget[env_id] -= 1
            to_create.append({k: v for k, v in series.items() if k != "max_series"})
        for chunk in _chunks(to_create):
            created = db.execute(
                insert(MetricSeries).values(chunk).on_conflict_do_nothing(index_elements=["env_id", "service", "name", "attrs_hash"])
                .returning(MetricSeries.id, MetricSeries.env_id, MetricSeries.service, MetricSeries.name, MetricSeries.attrs_hash)
            )
            for sid, env_id, service, name, attrs_hash in created:
                series_cache.put((str(env_id), service, name, attrs_hash), sid)
                series_cache.added(str(env_id), 1)
        # A concurrent writer may have created some of them between our SELECT and INSERT.
        raced = [key_of(c) for c in to_create if series_cache.get(key_of(c)) is None]
        if raced:
            rows = db.execute(
                select(MetricSeries.id, MetricSeries.env_id, MetricSeries.service, MetricSeries.name, MetricSeries.attrs_hash).where(
                    tuple_(MetricSeries.env_id, MetricSeries.service, MetricSeries.name, MetricSeries.attrs_hash).in_(
                        [(uuid.UUID(k[0]), k[1], k[2], k[3]) for k in raced]
                    )
                )
            )
            for sid, env_id, service, name, attrs_hash in rows:
                series_cache.put((str(env_id), service, name, attrs_hash), sid)

    rows: list[dict] = []
    dropped = 0
    for point in batch.points:
        series_id = series_cache.get(key_of(point["series"]))
        if series_id is None:
            dropped += 1
            continue
        rows.append({"env_id": point["env_id"], "series_id": series_id, "ts": point["ts"], "value": point["value"], "count": point["count"], "sum": point["sum"], "buckets": point["buckets"]})
    if dropped:
        batch.drop("series_limit", dropped)
    return rows


def _upsert_services(db: Session, batch: Batch) -> None:
    """Maintain the service catalog and record a deployment when a service's version changes."""
    if not batch.services:
        return
    existing = {
        (str(env_id), name): version
        for env_id, name, version in db.execute(
            select(Service.env_id, Service.name, Service.version).where(
                tuple_(Service.env_id, Service.name).in_([(uuid.UUID(e), n) for e, n in batch.services])
            )
        )
    }
    rows = [
        {"org_id": s["org_id"], "project_id": s["project_id"], "env_id": s["env_id"], "name": s["name"], "version": s["version"],
         "attributes": s["attributes"], "first_seen_at": s["seen"], "last_seen_at": s["seen"]}
        for _, s in sorted(batch.services.items())  # sorted: consistent row-lock order across writers
    ]
    stmt = insert(Service).values(rows)
    db.execute(
        stmt.on_conflict_do_update(
            index_elements=["env_id", "name"],
            set_={
                "last_seen_at": func.greatest(Service.last_seen_at, stmt.excluded.last_seen_at),
                "version": func.coalesce(stmt.excluded.version, Service.version),
                "attributes": stmt.excluded.attributes,
            },
        )
    )
    for key, info in batch.services.items():
        previous = existing.get(key)
        if info["version"] and previous and previous != info["version"]:
            batch.events.append(
                {
                    "org_id": info["org_id"], "project_id": info["project_id"], "env_id": info["env_id"], "id": uuid.uuid4(),
                    "kind": "deployment", "service": info["name"], "version": info["version"],
                    "description": f"Version changed from {previous} to {info['version']} (detected from telemetry)",
                    "attributes": {"previous_version": previous}, "source": "detected",
                    "dedupe_key": f"ver:{info['name']}:{info['version']}"[:96], "occurred_at": info["seen"],
                }
            )


def persist(db: Session, batch: Batch) -> dict[str, int]:
    """Write a batch inside the caller's transaction. Returns rows attempted per table."""
    written: dict[str, int] = {}
    _upsert_services(db, batch)

    for table, rows, keys in (
        (spans, batch.spans, ("env_id", "trace_id", "span_id", "start_time")),
        (logs, batch.logs, ("env_id", "log_id", "ts")),
    ):
        rows = _dedupe(rows, *keys)
        for chunk in _chunks(rows):
            db.execute(insert(table).values(chunk).on_conflict_do_nothing())
        written[table.name] = len(rows)

    if batch.points:
        point_rows = _dedupe(_resolve_series(db, batch), "series_id", "ts")
        for chunk in _chunks(point_rows):
            db.execute(insert(metric_points).values(chunk).on_conflict_do_nothing())
        written["metric_points"] = len(point_rows)

    if batch.signatures:
        rows = [
            {"org_id": s["org_id"], "project_id": s["project_id"], "env_id": s["env_id"], "service": s["service"],
             "signature_hash": s["signature_hash"], "template": s["template"], "sample": s["sample"], "severity": s["severity"],
             "first_seen_at": s["first"], "last_seen_at": s["last"]}
            for _, s in sorted(batch.signatures.items())
        ]
        stmt = insert(LogSignature).values(rows)
        db.execute(
            stmt.on_conflict_do_update(
                index_elements=["env_id", "service", "signature_hash"],
                set_={
                    "first_seen_at": func.least(LogSignature.first_seen_at, stmt.excluded.first_seen_at),
                    "last_seen_at": func.greatest(LogSignature.last_seen_at, stmt.excluded.last_seen_at),
                },
            )
        )

    if batch.events:
        events = _dedupe(batch.events, "env_id", "dedupe_key")
        db.execute(insert(OperationalEvent).values(events).on_conflict_do_nothing(index_elements=["env_id", "dedupe_key"]))
        written["operational_events"] = len(events)

    if batch.env_times:
        rows = [
            {"env_id": env_id, "org_id": s["org_id"], "project_id": s["project_id"], "first_event_at": s["first"], "last_event_at": s["last"]}
            for env_id, s in sorted(batch.env_times.items())
        ]
        stmt = insert(EnvironmentState).values(rows)
        db.execute(
            stmt.on_conflict_do_update(
                index_elements=["env_id"],
                set_={
                    "first_event_at": func.least(func.coalesce(EnvironmentState.first_event_at, stmt.excluded.first_event_at), stmt.excluded.first_event_at),
                    "last_event_at": func.greatest(func.coalesce(EnvironmentState.last_event_at, stmt.excluded.last_event_at), stmt.excluded.last_event_at),
                },
            )
        )

    for table, count in written.items():
        WRITER_ROWS.labels(table).inc(count)
    for reason, count in batch.dropped.items():
        WRITER_DROPPED.labels(reason).inc(count)
    return written


def scope_exists(db: Session, org_id: str, project_id: str, env_id: str) -> bool:
    """Guard against messages for environments deleted after they were accepted."""
    return bool(
        db.execute(
            text("SELECT 1 FROM environments WHERE id = :e AND project_id = :p AND org_id = :o"),
            {"e": env_id, "p": project_id, "o": org_id},
        ).scalar()
    )
