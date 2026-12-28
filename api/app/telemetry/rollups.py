"""Time-bucket aggregation of raw telemetry.

Each run deletes and recomputes a small range of recent closed buckets, so late
data is absorbed and re-running (or replaying) produces identical rows.
"""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session

BUCKET = "to_timestamp(floor(extract(epoch FROM {col}) / :bs) * :bs)"

_SERVICE_STATS = f"""
INSERT INTO service_stats (env_id, org_id, service, bucket, bucket_seconds, request_count, error_count,
                           p50_ms, p95_ms, p99_ms, avg_ms, log_count, log_error_count)
SELECT :env, :org, service, bucket, :bs, sum(req), sum(err), max(p50), max(p95), max(p99), max(avg_ms), sum(logs), sum(log_errs)
FROM (
    SELECT service, {BUCKET.format(col="start_time")} AS bucket,
           count(*) AS req, count(*) FILTER (WHERE is_error) AS err,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY duration_ms) AS p50,
           percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms) AS p95,
           percentile_cont(0.99) WITHIN GROUP (ORDER BY duration_ms) AS p99,
           avg(duration_ms) AS avg_ms, 0 AS logs, 0 AS log_errs
    FROM spans
    WHERE env_id = :env AND start_time >= :start AND start_time < :end
      AND (kind IN (2, 5) OR parent_span_id IS NULL)   -- server/consumer or root spans = handled requests
    GROUP BY 1, 2
    UNION ALL
    SELECT service, {BUCKET.format(col="ts")}, 0, 0, NULL, NULL, NULL, NULL,
           count(*), count(*) FILTER (WHERE severity_number >= 17)
    FROM logs
    WHERE env_id = :env AND ts >= :start AND ts < :end
    GROUP BY 1, 2
) s
GROUP BY service, bucket
"""

# Confirmed edges: a span in one service whose parent span belongs to another service.
_OBSERVED_EDGES = f"""
INSERT INTO service_edges (env_id, org_id, caller, callee, bucket, calls, errors, duration_sum_ms)
SELECT :env, :org, p.service, c.service, {BUCKET.format(col="c.start_time")}, count(*),
       count(*) FILTER (WHERE c.is_error), sum(c.duration_ms)
FROM spans c
JOIN spans p ON p.env_id = c.env_id AND p.trace_id = c.trace_id AND p.span_id = c.parent_span_id
WHERE c.env_id = :env AND c.start_time >= :start AND c.start_time < :end
  AND p.start_time >= :start - interval '10 minutes' AND p.start_time < :end
  AND p.service <> c.service
GROUP BY 1, 2, 3, 4, 5
"""

# Inferred edges: outgoing client calls with no instrumented callee span (databases, third-party
# APIs, or a service that is down). The callee is prefixed `ext:` and shown as unobserved.
TARGET = (
    "coalesce(c.attributes->>'peer.service', c.attributes->>'db.system.name', c.attributes->>'db.system', "
    "c.attributes->>'messaging.system', c.attributes->>'server.address', c.attributes->>'net.peer.name', "
    "c.attributes->>'http.host')"
)
_INFERRED_EDGES = f"""
INSERT INTO service_edges (env_id, org_id, caller, callee, bucket, calls, errors, duration_sum_ms)
SELECT :env, :org, c.service, 'ext:' || left({TARGET}, 120), {BUCKET.format(col="c.start_time")}, count(*),
       count(*) FILTER (WHERE c.is_error), sum(c.duration_ms)
FROM spans c
WHERE c.env_id = :env AND c.start_time >= :start AND c.start_time < :end
  AND c.kind = 3 AND {TARGET} IS NOT NULL
  AND NOT EXISTS (
      SELECT 1 FROM spans ch
      WHERE ch.env_id = c.env_id AND ch.trace_id = c.trace_id AND ch.parent_span_id = c.span_id
        AND ch.service <> c.service AND ch.start_time >= :start - interval '1 minute'
  )
GROUP BY 1, 2, 3, 4, 5
ON CONFLICT (env_id, caller, callee, bucket) DO NOTHING
"""

# `value` is the per-bucket quantity the detectors and charts use:
#   cumulative monotonic sum  -> increase during the bucket (counter resets handled)
#   delta sum                 -> total during the bucket
#   cumulative histogram      -> mean of observations recorded during the bucket
#   gauge / up-down counter   -> average
_METRIC_ROLLUPS = f"""
INSERT INTO metric_rollups (series_id, bucket, env_id, count, avg, min, max, last, value)
SELECT * FROM (
    SELECT p.series_id, {BUCKET.format(col="p.ts")} AS bucket, :env, count(*), avg(p.value), min(p.value), max(p.value),
           (array_agg(p.value ORDER BY p.ts DESC))[1],
           CASE
             WHEN s.kind = 'sum' AND s.monotonic AND s.cumulative
               THEN sum(CASE WHEN p.dv IS NULL THEN 0 WHEN p.dv < 0 THEN p.value ELSE p.dv END)
             WHEN s.kind = 'sum' AND s.monotonic THEN sum(p.value)
             WHEN s.kind = 'histogram' AND s.cumulative
               THEN sum(CASE WHEN p.dc > 0 THEN p.ds END) / nullif(sum(CASE WHEN p.dc > 0 THEN p.dc END), 0)
             ELSE avg(p.value)
           END AS value
    FROM (
        SELECT series_id, ts, value,
               value - lag(value) OVER w AS dv, count - lag(count) OVER w AS dc, sum - lag(sum) OVER w AS ds
        FROM metric_points
        WHERE env_id = :env AND ts >= :start - make_interval(secs => :bs * 2) AND ts < :end
        WINDOW w AS (PARTITION BY series_id ORDER BY ts)
    ) p
    JOIN metric_series s ON s.id = p.series_id
    WHERE p.ts >= :start
    GROUP BY p.series_id, 2, s.kind, s.monotonic, s.cumulative
) r
WHERE r.value IS NOT NULL
"""


def bucket_floor(ts: datetime, bucket_seconds: int) -> datetime:
    epoch = int(ts.timestamp())
    return datetime.fromtimestamp(epoch - epoch % bucket_seconds, tz=UTC)


def latest_closed_bucket(now: datetime, bucket_seconds: int, grace_seconds: float = 5.0) -> datetime:
    """Start of the most recent bucket that has fully elapsed (plus a small arrival grace)."""
    return bucket_floor(now - timedelta(seconds=grace_seconds), bucket_seconds) - timedelta(seconds=bucket_seconds)


def rollup_range(db: Session, env_id: uuid.UUID, org_id: uuid.UUID, start: datetime, end: datetime, bucket_seconds: int) -> None:
    """Recompute all aggregates for buckets in [start, end). Runs in the caller's transaction."""
    params = {"env": env_id, "org": org_id, "start": start, "end": end, "bs": bucket_seconds}
    scope = "env_id = :env AND bucket >= :start AND bucket < :end"
    for table in ("service_stats", "service_edges", "metric_rollups"):
        db.execute(text(f"DELETE FROM {table} WHERE {scope}"), params)
    for statement in (_SERVICE_STATS, _OBSERVED_EDGES, _INFERRED_EDGES, _METRIC_ROLLUPS):
        db.execute(text(statement), params)
