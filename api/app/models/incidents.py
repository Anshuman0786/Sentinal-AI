"""Anomalies, incidents, root-cause candidates, evidence, reports, feedback and search."""

import uuid

from pgvector.sqlalchemy import Vector
from sqlalchemy import Boolean, Computed, Float, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.config import settings
from app.db import Base
from app.models.base import CreatedAt, OptTimestamp, Timestamp, UuidPk, fk, org_fk


class Anomaly(Base):
    """A detected deviation on one signal of one service, open until it recovers."""

    __tablename__ = "anomalies"
    __table_args__ = (
        # At most one open anomaly per signal: replays and repeated ticks update it.
        Index(
            "uq_anomalies_open_fingerprint",
            "env_id",
            "fingerprint",
            unique=True,
            postgresql_where=text("ended_at IS NULL"),
        ),
        Index("ix_anomalies_env_started", "env_id", "started_at"),
    )

    id: Mapped[UuidPk]
    org_id: Mapped[uuid.UUID] = org_fk()
    project_id: Mapped[uuid.UUID] = fk("projects.id")
    env_id: Mapped[uuid.UUID] = fk("environments.id", index=False)
    incident_id: Mapped[uuid.UUID | None] = fk("incidents.id", nullable=True, ondelete="SET NULL")
    service: Mapped[str] = mapped_column(String(128), nullable=False)
    signal: Mapped[str] = mapped_column(String(160), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    detector: Mapped[str] = mapped_column(String(32), nullable=False)
    model_version: Mapped[str] = mapped_column(String(64), nullable=False)
    kind: Mapped[str] = mapped_column(String(24), default="failure", nullable=False)  # failure | traffic_spike
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False)  # 0..1, not a probability
    value: Mapped[float | None] = mapped_column(Float)
    baseline: Mapped[float | None] = mapped_column(Float)
    deviation: Mapped[float | None] = mapped_column(Float)
    bucket_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    details: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    suppressed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)  # marked false positive
    started_at: Mapped[Timestamp]
    last_seen_at: Mapped[Timestamp]
    ended_at: Mapped[OptTimestamp]
    created_at: Mapped[CreatedAt]


class Incident(Base):
    __tablename__ = "incidents"
    __table_args__ = (
        UniqueConstraint("org_id", "number"),
        Index("ix_incidents_env_status", "env_id", "status"),
        Index("ix_incidents_org_started", "org_id", "started_at"),
    )

    id: Mapped[UuidPk]
    org_id: Mapped[uuid.UUID] = org_fk(index=False)
    project_id: Mapped[uuid.UUID] = fk("projects.id")
    env_id: Mapped[uuid.UUID] = fk("environments.id", index=False)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="open", nullable=False)
    affected_services: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    root_cause_service: Mapped[str | None] = mapped_column(String(128))
    root_cause_uncertain: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    assignee_id: Mapped[uuid.UUID | None] = fk("users.id", nullable=True, ondelete="SET NULL", index=False)
    merged_into_id: Mapped[uuid.UUID | None] = fk("incidents.id", nullable=True, ondelete="SET NULL", index=False)
    started_at: Mapped[Timestamp]
    last_activity_at: Mapped[Timestamp]
    signals_recovered_at: Mapped[OptTimestamp]
    acknowledged_at: Mapped[OptTimestamp]
    resolved_at: Mapped[OptTimestamp]
    # Analysis bookkeeping: bumped when anomaly membership changes; the pipeline
    # re-ranks and re-investigates when analyzed_version lags behind.
    analysis_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    analyzed_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    analysis_attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    analysis_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[CreatedAt]
    updated_at: Mapped[Timestamp]

    anomalies: Mapped[list[Anomaly]] = relationship(
        primaryjoin="Incident.id == Anomaly.incident_id", order_by="Anomaly.started_at", viewonly=True
    )
    events: Mapped[list["IncidentEvent"]] = relationship(
        back_populates="incident", cascade="all, delete-orphan", order_by="IncidentEvent.created_at"
    )
    candidates: Mapped[list["RootCauseCandidate"]] = relationship(
        back_populates="incident", cascade="all, delete-orphan", order_by="RootCauseCandidate.rank"
    )
    evidence: Mapped[list["Evidence"]] = relationship(
        back_populates="incident", cascade="all, delete-orphan", order_by="Evidence.seq"
    )
    reports: Mapped[list["InvestigationReport"]] = relationship(
        back_populates="incident", cascade="all, delete-orphan", order_by="InvestigationReport.version.desc()"
    )
    feedback: Mapped[list["Feedback"]] = relationship(
        back_populates="incident", cascade="all, delete-orphan", order_by="Feedback.created_at.desc()"
    )


class IncidentEvent(Base):
    """Persistent incident timeline entry."""

    __tablename__ = "incident_events"
    __table_args__ = (UniqueConstraint("incident_id", "dedupe_key"),)

    id: Mapped[UuidPk]
    org_id: Mapped[uuid.UUID] = org_fk()
    incident_id: Mapped[uuid.UUID] = fk("incidents.id")
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_id: Mapped[uuid.UUID | None] = fk("users.id", nullable=True, ondelete="SET NULL", index=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    data: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    dedupe_key: Mapped[str | None] = mapped_column(String(96))
    occurred_at: Mapped[Timestamp]
    created_at: Mapped[CreatedAt]

    incident: Mapped[Incident] = relationship(back_populates="events")


class RootCauseCandidate(Base):
    __tablename__ = "root_cause_candidates"

    id: Mapped[UuidPk]
    org_id: Mapped[uuid.UUID] = org_fk()
    incident_id: Mapped[uuid.UUID] = fk("incidents.id")
    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    service: Mapped[str] = mapped_column(String(128), nullable=False)
    category: Mapped[str] = mapped_column(String(32), default="unknown", nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False)  # ranking score, uncalibrated
    is_symptom: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    factors: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    explanation: Mapped[str] = mapped_column(Text, default="", nullable=False)
    ranker_version: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[CreatedAt]

    incident: Mapped[Incident] = relationship(back_populates="candidates")


class Evidence(Base):
    """A concrete telemetry fact attached to an incident. `key` (E1, E2, ...) is what reports cite."""

    __tablename__ = "evidence"
    __table_args__ = (UniqueConstraint("incident_id", "key"),)

    id: Mapped[UuidPk]
    org_id: Mapped[uuid.UUID] = org_fk()
    incident_id: Mapped[uuid.UUID] = fk("incidents.id")
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    key: Mapped[str] = mapped_column(String(12), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # log|metric|trace|deployment|incident|runbook
    service: Mapped[str | None] = mapped_column(String(128))
    ts: Mapped[OptTimestamp]
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    snippet: Mapped[str] = mapped_column(Text, default="", nullable=False)
    ref: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    relevance: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    incident: Mapped[Incident] = relationship(back_populates="evidence")


class InvestigationReport(Base):
    __tablename__ = "investigation_reports"
    __table_args__ = (UniqueConstraint("incident_id", "version"),)

    id: Mapped[UuidPk]
    org_id: Mapped[uuid.UUID] = org_fk()
    incident_id: Mapped[uuid.UUID] = fk("incidents.id")
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    generator: Mapped[str] = mapped_column(String(96), nullable=False)
    is_llm: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    content: Mapped[dict] = mapped_column(JSONB, nullable=False)
    validation: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[CreatedAt]

    incident: Mapped[Incident] = relationship(back_populates="reports")


class Feedback(Base):
    __tablename__ = "feedback"

    id: Mapped[UuidPk]
    org_id: Mapped[uuid.UUID] = org_fk()
    incident_id: Mapped[uuid.UUID] = fk("incidents.id")
    candidate_id: Mapped[uuid.UUID | None] = fk("root_cause_candidates.id", nullable=True, ondelete="SET NULL", index=False)
    user_id: Mapped[uuid.UUID | None] = fk("users.id", nullable=True, ondelete="SET NULL", index=False)
    target: Mapped[str] = mapped_column(String(16), default="root_cause", nullable=False)  # root_cause|report|detection
    verdict: Mapped[str] = mapped_column(String(16), nullable=False)  # correct|incorrect|uncertain
    candidate_service: Mapped[str | None] = mapped_column(String(128))
    actual_service: Mapped[str | None] = mapped_column(String(128))
    comment: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[CreatedAt]

    incident: Mapped[Incident] = relationship(back_populates="feedback")


class Runbook(Base):
    __tablename__ = "runbooks"

    id: Mapped[UuidPk]
    org_id: Mapped[uuid.UUID] = org_fk()
    project_id: Mapped[uuid.UUID | None] = fk("projects.id", nullable=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[uuid.UUID | None] = fk("users.id", nullable=True, ondelete="SET NULL", index=False)
    created_at: Mapped[CreatedAt]
    updated_at: Mapped[Timestamp]


class SearchDocument(Base):
    """Hybrid-search index: keyword (tsvector) + dense vector, always scoped by org."""

    __tablename__ = "search_documents"
    __table_args__ = (
        UniqueConstraint("org_id", "kind", "ref_id"),
        Index("ix_search_documents_tsv", "tsv", postgresql_using="gin"),
        Index(
            "ix_search_documents_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_search_documents_scope", "org_id", "project_id", "kind"),
    )

    id: Mapped[UuidPk]
    org_id: Mapped[uuid.UUID] = org_fk(index=False)
    project_id: Mapped[uuid.UUID | None] = fk("projects.id", nullable=True, index=False)
    env_id: Mapped[uuid.UUID | None] = fk("environments.id", nullable=True, index=False)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)  # log_signature|incident|report|runbook|event
    ref_id: Mapped[str] = mapped_column(String(64), nullable=False)
    service: Mapped[str | None] = mapped_column(String(128))
    ts: Mapped[OptTimestamp]
    title: Mapped[str] = mapped_column(Text, default="", nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    meta: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    tsv = mapped_column(
        TSVECTOR, Computed("to_tsvector('english', coalesce(title, '') || ' ' || content)", persisted=True)
    )
    embedding = mapped_column(Vector(settings.embedding_dim), nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(String(96))
    updated_at: Mapped[Timestamp]


class FaultLabel(Base):
    """Ground truth recorded by the demo fault injector; used only for evaluation."""

    __tablename__ = "fault_labels"

    id: Mapped[UuidPk]
    org_id: Mapped[uuid.UUID] = org_fk()
    env_id: Mapped[uuid.UUID] = fk("environments.id")
    scenario: Mapped[str] = mapped_column(String(64), nullable=False)
    root_service: Mapped[str] = mapped_column(String(128), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    started_at: Mapped[Timestamp]
    ended_at: Mapped[OptTimestamp]
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
