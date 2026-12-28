"""Projects, environments, services, ingestion keys and operational events."""

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Float, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models.base import CreatedAt, OptTimestamp, Timestamp, UuidPk, fk, org_fk


class Project(Base):
    __tablename__ = "projects"
    __table_args__ = (UniqueConstraint("org_id", "slug"),)

    id: Mapped[UuidPk]
    org_id: Mapped[uuid.UUID] = org_fk()
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    slug: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # Detection tuning: sensitivity (0.5 relaxed .. 2.0 strict), cooldown, auto_resolve.
    settings: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[CreatedAt]
    archived_at: Mapped[OptTimestamp]

    environments: Mapped[list["Environment"]] = relationship(
        back_populates="project", cascade="all, delete-orphan", order_by="Environment.created_at"
    )


class Environment(Base):
    __tablename__ = "environments"
    __table_args__ = (UniqueConstraint("project_id", "name"),)

    id: Mapped[UuidPk]
    org_id: Mapped[uuid.UUID] = org_fk()
    project_id: Mapped[uuid.UUID] = fk("projects.id")
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[CreatedAt]

    project: Mapped[Project] = relationship(back_populates="environments")


class EnvironmentState(Base):
    """Ingestion and pipeline watermarks for one environment."""

    __tablename__ = "environment_state"

    env_id: Mapped[uuid.UUID] = fk("environments.id", pk=True)
    org_id: Mapped[uuid.UUID] = org_fk()
    project_id: Mapped[uuid.UUID] = fk("projects.id")
    first_event_at: Mapped[OptTimestamp]
    last_event_at: Mapped[OptTimestamp]
    last_rollup_bucket: Mapped[OptTimestamp]
    last_detect_bucket: Mapped[OptTimestamp]


class Service(Base):
    """Service catalog entry, discovered from telemetry resource attributes."""

    __tablename__ = "services"
    __table_args__ = (UniqueConstraint("env_id", "name"),)

    id: Mapped[UuidPk]
    org_id: Mapped[uuid.UUID] = org_fk()
    project_id: Mapped[uuid.UUID] = fk("projects.id")
    env_id: Mapped[uuid.UUID] = fk("environments.id")
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    version: Mapped[str | None] = mapped_column(String(64))
    attributes: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    first_seen_at: Mapped[Timestamp]
    last_seen_at: Mapped[Timestamp]


class ApiKey(Base):
    """Project+environment scoped ingestion credential. Only the hash is stored."""

    __tablename__ = "api_keys"

    id: Mapped[UuidPk]
    org_id: Mapped[uuid.UUID] = org_fk()
    project_id: Mapped[uuid.UUID] = fk("projects.id")
    env_id: Mapped[uuid.UUID] = fk("environments.id")
    name: Mapped[str] = mapped_column(String(96), nullable=False)
    prefix: Mapped[str] = mapped_column(String(24), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    created_by: Mapped[uuid.UUID | None] = fk("users.id", nullable=True, ondelete="SET NULL", index=False)
    rotated_from_id: Mapped[uuid.UUID | None] = fk("api_keys.id", nullable=True, ondelete="SET NULL", index=False)
    created_at: Mapped[CreatedAt]
    last_used_at: Mapped[OptTimestamp]
    expires_at: Mapped[OptTimestamp]
    revoked_at: Mapped[OptTimestamp]


class OperationalEvent(Base):
    """Deployments, config changes, restarts, infrastructure changes, rollbacks."""

    __tablename__ = "operational_events"
    __table_args__ = (
        UniqueConstraint("env_id", "dedupe_key"),
        Index("ix_operational_events_env_time", "env_id", "occurred_at"),
    )

    id: Mapped[UuidPk]
    org_id: Mapped[uuid.UUID] = org_fk()
    project_id: Mapped[uuid.UUID] = fk("projects.id")
    env_id: Mapped[uuid.UUID] = fk("environments.id", index=False)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    service: Mapped[str | None] = mapped_column(String(128))
    version: Mapped[str | None] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    attributes: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    source: Mapped[str] = mapped_column(String(24), default="api", nullable=False)
    dedupe_key: Mapped[str] = mapped_column(String(96), nullable=False)
    occurred_at: Mapped[Timestamp]
    created_at: Mapped[CreatedAt]


class MetricSeries(Base):
    """One time series: metric name + service + attribute set."""

    __tablename__ = "metric_series"
    __table_args__ = (
        UniqueConstraint("env_id", "service", "name", "attrs_hash"),
        Index("ix_metric_series_env_name", "env_id", "name"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    org_id: Mapped[uuid.UUID] = org_fk()
    project_id: Mapped[uuid.UUID] = fk("projects.id", index=False)
    env_id: Mapped[uuid.UUID] = fk("environments.id", index=False)
    service: Mapped[str] = mapped_column(String(128), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # gauge | sum | histogram
    unit: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    monotonic: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    cumulative: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    attributes: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    attrs_hash: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[CreatedAt]


class ServiceStat(Base):
    """Per-service request statistics for one closed time bucket (from spans and logs)."""

    __tablename__ = "service_stats"
    __table_args__ = (Index("ix_service_stats_env_bucket", "env_id", "bucket"),)

    env_id: Mapped[uuid.UUID] = fk("environments.id", pk=True)
    service: Mapped[str] = mapped_column(String(128), primary_key=True)
    bucket: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    org_id: Mapped[uuid.UUID] = org_fk(index=False)
    bucket_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    request_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    p50_ms: Mapped[float | None] = mapped_column(Float)
    p95_ms: Mapped[float | None] = mapped_column(Float)
    p99_ms: Mapped[float | None] = mapped_column(Float)
    avg_ms: Mapped[float | None] = mapped_column(Float)
    log_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    log_error_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class MetricRollup(Base):
    """Aggregated metric values per series and bucket."""

    __tablename__ = "metric_rollups"

    series_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    bucket: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    env_id: Mapped[uuid.UUID] = fk("environments.id")
    count: Mapped[int] = mapped_column(Integer, nullable=False)
    avg: Mapped[float] = mapped_column(Float, nullable=False)
    min: Mapped[float] = mapped_column(Float, nullable=False)
    max: Mapped[float] = mapped_column(Float, nullable=False)
    last: Mapped[float] = mapped_column(Float, nullable=False)
    # For cumulative monotonic sums: increase within the bucket. Otherwise equals avg.
    value: Mapped[float] = mapped_column(Float, nullable=False)


class ServiceEdge(Base):
    """Observed caller -> callee communication in one bucket (from parent/child spans)."""

    __tablename__ = "service_edges"

    env_id: Mapped[uuid.UUID] = fk("environments.id", pk=True)
    caller: Mapped[str] = mapped_column(String(128), primary_key=True)
    callee: Mapped[str] = mapped_column(String(128), primary_key=True)
    bucket: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    org_id: Mapped[uuid.UUID] = org_fk(index=False)
    calls: Mapped[int] = mapped_column(Integer, nullable=False)
    errors: Mapped[int] = mapped_column(Integer, nullable=False)
    duration_sum_ms: Mapped[float] = mapped_column(Float, nullable=False)


class LogSignature(Base):
    """Distinct warning/error log template per service (variables masked)."""

    __tablename__ = "log_signatures"
    __table_args__ = (UniqueConstraint("env_id", "service", "signature_hash"),)

    id: Mapped[UuidPk]
    org_id: Mapped[uuid.UUID] = org_fk()
    project_id: Mapped[uuid.UUID] = fk("projects.id", index=False)
    env_id: Mapped[uuid.UUID] = fk("environments.id")
    service: Mapped[str] = mapped_column(String(128), nullable=False)
    signature_hash: Mapped[str] = mapped_column(String(32), nullable=False)
    template: Mapped[str] = mapped_column(Text, nullable=False)
    sample: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    first_seen_at: Mapped[Timestamp]
    last_seen_at: Mapped[Timestamp]
