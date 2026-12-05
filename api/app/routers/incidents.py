"""Incident, Root Cause, Report, and Feedback endpoints."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session, joinedload

from app.auth import get_current_user, require_roles
from app.database import get_db
from app.models import Feedback, Incident, RootCause, User
from app.schemas import FeedbackCreate, FeedbackOut, IncidentDetail, IncidentSummary

router = APIRouter(tags=["incidents"])


@router.get("/incidents", response_model=list[IncidentSummary])
def list_incidents(
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return all incidents ordered by most recent first."""
    return db.query(Incident).order_by(Incident.started_at.desc()).all()


@router.get("/incidents/{incident_id}", response_model=IncidentDetail)
def get_incident(
    incident_id: str,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return full incident details including ranked root causes, evidence, report, and feedback."""
    incident = (
        db.query(Incident)
        .options(
            joinedload(Incident.root_causes),
            joinedload(Incident.report),
            joinedload(Incident.feedback_items).joinedload(Feedback.user),
        )
        .filter(Incident.id == incident_id)
        .first()
    )
    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Incident '{incident_id}' not found",
        )

    feedback_list = [
        FeedbackOut(
            id=fb.id,
            incident_id=fb.incident_id,
            root_cause_id=fb.root_cause_id,
            user_id=fb.user_id,
            username=fb.user.username if fb.user else None,
            verdict=fb.verdict,
            comment=fb.comment,
            created_at=fb.created_at,
        )
        for fb in incident.feedback_items
    ]

    return IncidentDetail(
        id=incident.id,
        title=incident.title,
        summary=incident.summary,
        severity=incident.severity,
        status=incident.status,
        affected_services=incident.affected_services,
        started_at=incident.started_at,
        resolved_at=incident.resolved_at,
        created_at=incident.created_at,
        root_causes=incident.root_causes,
        report=incident.report,
        feedback=feedback_list,
    )


@router.post("/feedback", response_model=FeedbackOut, status_code=status.HTTP_201_CREATED)
def submit_feedback(
    payload: FeedbackCreate,
    current_user: User = Depends(require_roles("admin", "engineer")),
    db: Session = Depends(get_db),
):
    """
    Record engineer/admin feedback (correct / incorrect / uncertain) on an incident's diagnosis.
    Viewers are read-only and receive HTTP 403.
    """
    incident = db.query(Incident).filter(Incident.id == payload.incident_id).first()
    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Incident '{payload.incident_id}' not found",
        )

    if payload.root_cause_id is not None:
        rc = (
            db.query(RootCause)
            .filter(
                RootCause.id == payload.root_cause_id,
                RootCause.incident_id == payload.incident_id,
            )
            .first()
        )
        if rc is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Root cause '{payload.root_cause_id}' not found for incident '{payload.incident_id}'",
            )

    fb = Feedback(
        id=f"fb-{uuid.uuid4().hex[:8]}",
        incident_id=payload.incident_id,
        root_cause_id=payload.root_cause_id,
        user_id=current_user.id,
        verdict=payload.verdict,
        comment=payload.comment,
    )
    db.add(fb)
    db.commit()
    db.refresh(fb)

    return FeedbackOut(
        id=fb.id,
        incident_id=fb.incident_id,
        root_cause_id=fb.root_cause_id,
        user_id=fb.user_id,
        username=current_user.username,
        verdict=fb.verdict,
        comment=fb.comment,
        created_at=fb.created_at,
    )
