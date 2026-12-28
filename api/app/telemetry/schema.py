"""Partitioned telemetry tables and partition lifecycle.

`spans`, `logs` and `metric_points` are range-partitioned by day. Retention is
enforced by dropping whole partitions (cheap, no bloat); shorter per-plan
retention is applied with batched deletes in `app.telemetry.retention`.
"""

from datetime import UTC, date, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.engine import Connection

TELEMETRY_TABLES = {"spans": "start_time", "logs": "ts", "metric_points": "ts"}

DDL = """
CREATE TABLE IF NOT EXISTS spans (
    org_id          uuid NOT NULL,
    project_id      uuid NOT NULL,
    env_id          uuid NOT NULL,
    trace_id        text NOT NULL,
    span_id         text NOT NULL,
    parent_span_id  text,
    service         text NOT NULL,
    name            text NOT NULL,
    kind            smallint NOT NULL DEFAULT 0,
    start_time      timestamptz NOT NULL,
    end_time        timestamptz NOT NULL,
    duration_ms     double precision NOT NULL,
    status          smallint NOT NULL DEFAULT 0,
    status_message  text,
    http_status     integer,
    is_error        boolean NOT NULL DEFAULT false,
    attributes      jsonb NOT NULL DEFAULT '{}'::jsonb,
    events          jsonb,
    PRIMARY KEY (env_id, trace_id, span_id, start_time)
) PARTITION BY RANGE (start_time);
CREATE INDEX IF NOT EXISTS ix_spans_env_time ON spans (env_id, start_time DESC);
CREATE INDEX IF NOT EXISTS ix_spans_env_service_time ON spans (env_id, service, start_time DESC);
CREATE INDEX IF NOT EXISTS ix_spans_env_trace_parent ON spans (env_id, trace_id, parent_span_id);
CREATE INDEX IF NOT EXISTS ix_spans_env_errors ON spans (env_id, start_time DESC) WHERE is_error;

CREATE TABLE IF NOT EXISTS logs (
    org_id          uuid NOT NULL,
    project_id      uuid NOT NULL,
    env_id          uuid NOT NULL,
    log_id          uuid NOT NULL,
    ts              timestamptz NOT NULL,
    service         text NOT NULL,
    severity_number smallint NOT NULL DEFAULT 9,
    severity        text NOT NULL DEFAULT 'INFO',
    body            text NOT NULL,
    trace_id        text,
    span_id         text,
    signature_hash  text,
    attributes      jsonb NOT NULL DEFAULT '{}'::jsonb,
    PRIMARY KEY (env_id, log_id, ts)
) PARTITION BY RANGE (ts);
CREATE INDEX IF NOT EXISTS ix_logs_env_time ON logs (env_id, ts DESC);
CREATE INDEX IF NOT EXISTS ix_logs_env_service_time ON logs (env_id, service, ts DESC);
CREATE INDEX IF NOT EXISTS ix_logs_env_severity_time ON logs (env_id, severity_number, ts DESC);
CREATE INDEX IF NOT EXISTS ix_logs_env_trace ON logs (env_id, trace_id) WHERE trace_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_logs_body_fts ON logs USING gin (to_tsvector('simple', body));

CREATE TABLE IF NOT EXISTS metric_points (
    env_id     uuid NOT NULL,
    series_id  bigint NOT NULL,
    ts         timestamptz NOT NULL,
    value      double precision NOT NULL,
    count      bigint,
    sum        double precision,
    buckets    jsonb,
    PRIMARY KEY (series_id, ts)
) PARTITION BY RANGE (ts);
CREATE INDEX IF NOT EXISTS ix_metric_points_env_time ON metric_points (env_id, ts DESC);
"""

DROP_DDL = "DROP TABLE IF EXISTS spans CASCADE; DROP TABLE IF EXISTS logs CASCADE; DROP TABLE IF EXISTS metric_points CASCADE;"


def create_telemetry_tables(conn: Connection) -> None:
    for statement in filter(None, (s.strip() for s in DDL.split(";"))):
        conn.execute(text(statement))
    for table in TELEMETRY_TABLES:
        conn.execute(text(f"CREATE TABLE IF NOT EXISTS {table}_default PARTITION OF {table} DEFAULT"))


def _partition_name(table: str, day: date) -> str:
    return f"{table}_p{day:%Y%m%d}"


def ensure_partitions(conn: Connection, *, days_back: int = 2, days_ahead: int = 2) -> list[str]:
    """Create daily partitions around today. Safe to call concurrently and repeatedly."""
    today = datetime.now(UTC).date()
    created: list[str] = []
    # Serialize partition DDL across workers; attaching partitions takes heavy locks.
    conn.execute(text("SELECT pg_advisory_xact_lock(hashtext('sentinel:partitions'))"))
    existing = set(
        conn.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = current_schema()")).scalars()
    )
    for table in TELEMETRY_TABLES:
        for offset in range(-days_back, days_ahead + 1):
            day = today + timedelta(days=offset)
            name = _partition_name(table, day)
            if name in existing:
                continue
            conn.execute(
                text(
                    f"CREATE TABLE IF NOT EXISTS {name} PARTITION OF {table} "
                    f"FOR VALUES FROM ('{day.isoformat()}') TO ('{(day + timedelta(days=1)).isoformat()}')"
                )
            )
            created.append(name)
    return created


def drop_expired_partitions(conn: Connection, *, keep_days: int) -> list[str]:
    """Drop daily partitions older than `keep_days`. Returns dropped partition names."""
    cutoff = datetime.now(UTC).date() - timedelta(days=keep_days)
    dropped: list[str] = []
    rows = conn.execute(
        text("SELECT tablename FROM pg_tables WHERE schemaname = current_schema() AND tablename ~ '^(spans|logs|metric_points)_p[0-9]{8}$'")
    ).scalars()
    for name in rows:
        day = datetime.strptime(name.rsplit("_p", 1)[1], "%Y%m%d").date()
        if day < cutoff:
            conn.execute(text(f"DROP TABLE IF EXISTS {name}"))
            dropped.append(name)
    return dropped


def analyze_telemetry(conn: Connection) -> None:
    """Refresh planner statistics.

    Newly created daily partitions have no statistics until autovacuum reaches
    them; without statistics the parent/child span joins used by rollups and
    root-cause analysis are planned badly (seconds instead of milliseconds).
    """
    for table in TELEMETRY_TABLES:
        conn.execute(text(f"ANALYZE {table}"))
