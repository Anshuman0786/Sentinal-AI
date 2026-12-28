"""Alert rules, notifications, subscriptions, usage, model registry and worker health."""

import uuid
from datetime import date

from sqlalchemy import BigInteger, Boolean, Date, Float, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models.base import CreatedAt, OptTimestamp, Timestamp, UuidPk, fk, org_fk


class AlertRule(Base):
    """User-defined threshold on a service signal or custom metric."""

    __tablename__ = "alert_rules"

    id: Mapped[UuidPk]
    org_id: Mapped[uuid.UUID] = org_fk()
    project_id: Mapped[uuid.UUID] = fk("projects.id")
    env_id: Mapped[uuid.UUID | None] = fk("environments.id", nullable=True, index=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    service: Mapped[str | None] = mapped_column(String(128))  # null = every service
    signal: Mapped[str] = mapped_column(String(160), nullable=False)
    comparator: Mapped[str] = mapped_column(String(4), nullable=False)  # gt | lt
    threshold: Mapped[float] = mapped_column(Float, nullable=False)
    for_buckets: Mapped[int] = mapped_column(Integer, default=2, nullable=False)
    severity: Mapped[str] = mapped_column(String(16), default="high", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_by: Mapped[uuid.UUID | None] = fk("users.id", nullable=True, ondelete="SET NULL", index=False)
    created_at: Mapped[CreatedAt]


class NotificationChannel(Base):
    __tablename__ = "notification_channels"

    id: Mapped[UuidPk]
    org_id: Mapped[uuid.UUID] = org_fk()
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # email | webhook | slack
    name: Mapped[str] = mapped_column(String(96), nullable=False)
    config: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)  # non-secret settings
    secret_encrypted: Mapped[str | None] = mapped_column(Text)  # Fernet token: URL / signing secret
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[CreatedAt]

    rules: Mapped[list["NotificationRule"]] = relationship(back_populates="channel", cascade="all, delete-orphan")


class NotificationRule(Base):
    """Routes incident events of at least `min_severity` in a scope to a channel."""

    __tablename__ = "notification_rules"

    id: Mapped[UuidPk]
    org_id: Mapped[uuid.UUID] = org_fk()
    channel_id: Mapped[uuid.UUID] = fk("notification_channels.id")
    project_id: Mapped[uuid.UUID | None] = fk("projects.id", nullable=True, index=False)
    env_id: Mapped[uuid.UUID | None] = fk("environments.id", nullable=True, index=False)
    min_severity: Mapped[str] = mapped_column(String(16), default="high", nullable=False)
    events: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[CreatedAt]

    channel: Mapped[NotificationChannel] = relationship(back_populates="rules")


class Notification(Base):
    """In-app notification for one user."""

    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint("user_id", "dedupe_key"),
        Index("ix_notifications_user_created", "user_id", "created_at"),
    )

    id: Mapped[UuidPk]
    org_id: Mapped[uuid.UUID] = org_fk()
    user_id: Mapped[uuid.UUID] = fk("users.id", index=False)
    incident_id: Mapped[uuid.UUID | None] = fk("incidents.id", nullable=True, index=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    body: Mapped[str] = mapped_column(Text, default="", nullable=False)
    severity: Mapped[str | None] = mapped_column(String(16))
    dedupe_key: Mapped[str] = mapped_column(String(128), nullable=False)
    read_at: Mapped[OptTimestamp]
    created_at: Mapped[CreatedAt]


class NotificationDelivery(Base):
    """Outbox row for an external delivery; retried with backoff by the pipeline worker."""

    __tablename__ = "notification_deliveries"
    __table_args__ = (
        UniqueConstraint("channel_id", "dedupe_key"),
        Index("ix_notification_deliveries_due", "status", "next_attempt_at"),
    )

    id: Mapped[UuidPk]
    org_id: Mapped[uuid.UUID] = org_fk()
    channel_id: Mapped[uuid.UUID] = fk("notification_channels.id", index=False)
    incident_id: Mapped[uuid.UUID | None] = fk("incidents.id", nullable=True)
    event: Mapped[str] = mapped_column(String(32), nullable=False)
    dedupe_key: Mapped[str] = mapped_column(String(128), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(String(12), default="pending", nullable=False)  # pending|sent|dead
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_attempt_at: Mapped[Timestamp]
    last_error: Mapped[str | None] = mapped_column(Text)
    response_status: Mapped[int | None] = mapped_column(Integer)
    sent_at: Mapped[OptTimestamp]
    created_at: Mapped[CreatedAt]

    channel: Mapped[NotificationChannel] = relationship()


class EmailOutbox(Base):
    """Transactional email queue (verification, reset, invitations)."""

    __tablename__ = "email_outbox"
    __table_args__ = (Index("ix_email_outbox_due", "status", "next_attempt_at"),)

    id: Mapped[UuidPk]
    to_address: Mapped[str] = mapped_column(String(320), nullable=False)
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(12), default="pending", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_attempt_at: Mapped[Timestamp]
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[CreatedAt]


class Subscription(Base):
    __tablename__ = "subscriptions"

    org_id: Mapped[uuid.UUID] = fk("organizations.id", pk=True)
    plan_key: Mapped[str] = mapped_column(String(32), default="free", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    provider: Mapped[str] = mapped_column(String(24), default="none", nullable=False)
    provider_ref: Mapped[str | None] = mapped_column(String(128))
    overrides: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)  # per-org quota overrides
    current_period_start: Mapped[OptTimestamp]
    current_period_end: Mapped[OptTimestamp]
    updated_at: Mapped[Timestamp]


class UsageRecord(Base):
    """Daily metered usage. Written as absolute values, so re-flushing is idempotent."""

    __tablename__ = "usage_records"

    org_id: Mapped[uuid.UUID] = fk("organizations.id", pk=True)
    project_id: Mapped[uuid.UUID] = fk("projects.id", pk=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    metric: Mapped[str] = mapped_column(String(32), primary_key=True)
    quantity: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)


class ModelVersion(Base):
    """Registry entry for a trained model artifact."""

    __tablename__ = "model_versions"
    __table_args__ = (Index("ix_model_versions_lookup", "kind", "env_id", "scope", "stage"),)

    id: Mapped[UuidPk]
    org_id: Mapped[uuid.UUID | None] = fk("organizations.id", nullable=True)
    env_id: Mapped[uuid.UUID | None] = fk("environments.id", nullable=True, index=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)  # isolation_forest | rca_ranker
    scope: Mapped[str] = mapped_column(String(128), default="", nullable=False)  # service name or ""
    version: Mapped[str] = mapped_column(String(64), nullable=False)
    stage: Mapped[str] = mapped_column(String(16), default="candidate", nullable=False)
    artifact_path: Mapped[str] = mapped_column(String(512), nullable=False)
    dataset_hash: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    training_rows: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    params: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    metrics: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    promoted_by: Mapped[uuid.UUID | None] = fk("users.id", nullable=True, ondelete="SET NULL", index=False)
    promoted_at: Mapped[OptTimestamp]
    created_at: Mapped[CreatedAt]


class WorkerHeartbeat(Base):
    __tablename__ = "worker_heartbeats"

    name: Mapped[str] = mapped_column(String(96), primary_key=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    info: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    last_beat_at: Mapped[Timestamp]
