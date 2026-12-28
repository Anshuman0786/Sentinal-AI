"""Audit trail for security-relevant actions."""

import uuid

from fastapi import Request
from sqlalchemy.orm import Session

from app.models import AuditLog


def audit(
    db: Session,
    action: str,
    *,
    request: Request | None = None,
    user_id: uuid.UUID | None = None,
    org_id: uuid.UUID | None = None,
    target_type: str | None = None,
    target_id: object | None = None,
    data: dict | None = None,
) -> None:
    """Add an audit row to the current transaction (committed with the action it records)."""
    db.add(
        AuditLog(
            org_id=org_id,
            user_id=user_id,
            action=action,
            target_type=target_type,
            target_id=str(target_id) if target_id is not None else None,
            ip=request.client.host if request and request.client else None,
            data=data or {},
        )
    )
