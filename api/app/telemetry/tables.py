"""SQLAlchemy Core definitions for the partitioned telemetry tables.

They live in their own MetaData so Alembic autogenerate ignores them; the DDL of
record is `app.telemetry.schema.DDL`.
"""

from sqlalchemy import BigInteger, Boolean, Column, DateTime, Float, Integer, MetaData, SmallInteger, Table, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB

telemetry_metadata = MetaData()

spans = Table(
    "spans", telemetry_metadata,
    Column("org_id", Uuid), Column("project_id", Uuid), Column("env_id", Uuid, primary_key=True),
    Column("trace_id", Text, primary_key=True), Column("span_id", Text, primary_key=True),
    Column("parent_span_id", Text), Column("service", Text), Column("name", Text), Column("kind", SmallInteger),
    Column("start_time", DateTime(timezone=True), primary_key=True), Column("end_time", DateTime(timezone=True)),
    Column("duration_ms", Float), Column("status", SmallInteger), Column("status_message", Text),
    Column("http_status", Integer), Column("is_error", Boolean), Column("attributes", JSONB), Column("events", JSONB),
)

logs = Table(
    "logs", telemetry_metadata,
    Column("org_id", Uuid), Column("project_id", Uuid), Column("env_id", Uuid, primary_key=True),
    Column("log_id", Uuid, primary_key=True), Column("ts", DateTime(timezone=True), primary_key=True),
    Column("service", Text), Column("severity_number", SmallInteger), Column("severity", Text), Column("body", Text),
    Column("trace_id", Text), Column("span_id", Text), Column("signature_hash", Text), Column("attributes", JSONB),
)

metric_points = Table(
    "metric_points", telemetry_metadata,
    Column("env_id", Uuid), Column("series_id", BigInteger, primary_key=True),
    Column("ts", DateTime(timezone=True), primary_key=True), Column("value", Float),
    Column("count", BigInteger), Column("sum", Float), Column("buckets", JSONB),
)
