"""Shared column helpers and enumerations."""

import uuid
from datetime import UTC, datetime
from typing import Annotated

from sqlalchemy import DateTime, ForeignKey, Uuid, func
from sqlalchemy.orm import mapped_column

ROLES = ("owner", "admin", "developer", "viewer")
ROLE_RANK = {role: rank for rank, role in enumerate(reversed(ROLES))}  # viewer=0 .. owner=3

SEVERITIES = ("low", "medium", "high", "critical")
SEVERITY_RANK = {s: i for i, s in enumerate(SEVERITIES)}

INCIDENT_STATUSES = ("open", "acknowledged", "investigating", "resolved")
ENVIRONMENT_KINDS = ("development", "staging", "production", "demo")
EVENT_KINDS = ("deployment", "config_change", "restart", "infra_change", "rollback")


def utcnow() -> datetime:
    return datetime.now(UTC)


UuidPk = Annotated[uuid.UUID, mapped_column(Uuid, primary_key=True, default=uuid.uuid4)]
CreatedAt = Annotated[
    datetime, mapped_column(DateTime(timezone=True), default=utcnow, server_default=func.now(), nullable=False)
]
Timestamp = Annotated[datetime, mapped_column(DateTime(timezone=True))]
OptTimestamp = Annotated[datetime | None, mapped_column(DateTime(timezone=True), nullable=True)]


def org_fk(index: bool = True):
    """Every tenant-owned row carries its organization id for scoped queries."""
    return mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=index)


def fk(target: str, *, nullable: bool = False, ondelete: str = "CASCADE", index: bool = True, pk: bool = False):
    if pk:
        return mapped_column(Uuid, ForeignKey(target, ondelete=ondelete), primary_key=True)
    return mapped_column(Uuid, ForeignKey(target, ondelete=ondelete), nullable=nullable, index=index)
