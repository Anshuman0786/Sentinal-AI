"""Incident management: listing, detail, lifecycle, assignment, reports and feedback."""

import uuid
from datetime import datetime

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from app.audit import audit
from app.correlation.engine import add_event
from app.deps import Developer, Org
from app.models import (
    Anomaly,
    Environment,
    Evidence,
    Feedback,
    Incident,
    InvestigationReport,
    Membership,
    Project,
    RootCauseCandidate,
    User,
    utcnow,
)
from app.retrieval.evidence import index_incident
from app.routers.common import Page, iso
from app.routers.telemetry import _anomaly_out

router = APIRouter(prefix="/orgs/{org_id}", tags=["incidents"])
# Allowed manual transitions. Resolution and reopening are always explicit actions.
TRANSITIONS = {
    "acknowledge": ({"open"}, "acknowledged"),
    "investigate": ({"open", "acknowledged"}, "investigating"),
    "resolve": ({"open", "acknowledged", "investigating"}, "resolved"),
    "reopen": ({"resolved"}, "open"),
}
SORTS = {
    "recent": Incident.started_at.desc(), "oldest": Incident.started_at.asc(), "updated": Incident.updated_at.desc(),
    "severity": func.array_position(["critical", "high", "medium", "low"], Incident.severity),
}


class IncidentPage(Page):
    items: list[dict]


class ActionIn(BaseModel):
    note: str = Field(default="", max_length=2000)


class AssignIn(BaseModel):
    assignee_id: uuid.UUID | None


class CommentIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class FeedbackIn(BaseModel):
    target: str = Field(default="root_cause", pattern="^(root_cause|report|detection)$")
    verdict: str = Field(pattern="^(correct|incorrect|uncertain)$")
    candidate_id: uuid.UUID | None = None
    actual_service: str | None = Field(default=None, max_length=128, description="The real root-cause service, if known")
    comment: str | None = Field(default=None, max_length=4000)


def _summary(i: Incident, names: dict[uuid.UUID, str] | None = None) -> dict:
    return {
        "id": str(i.id), "number": i.number, "title": i.title, "summary": i.summary, "severity": i.severity, "status": i.status,
        "affected_services": i.affected_services, "root_cause_service": i.root_cause_service, "root_cause_uncertain": i.root_cause_uncertain,
        "project_id": str(i.project_id), "env_id": str(i.env_id), "assignee_id": str(i.assignee_id) if i.assignee_id else None,
        "assignee_name": (names or {}).get(i.assignee_id), "started_at": iso(i.started_at), "last_activity_at": iso(i.last_activity_at),
        "acknowledged_at": iso(i.acknowledged_at), "resolved_at": iso(i.resolved_at), "signals_recovered_at": iso(i.signals_recovered_at),
        "analysis_pending": i.analysis_version > i.analyzed_version, "updated_at": iso(i.updated_at),
        "merged_into_id": str(i.merged_into_id) if i.merged_into_id else None,
    }


def _report_out(r: InvestigationReport) -> dict:
    return {
        "id": str(r.id), "incident_id": str(r.incident_id), "version": r.version, "generator": r.generator, "is_llm": r.is_llm,
        "content": r.content, "validation": r.validation, "input_tokens": r.input_tokens, "output_tokens": r.output_tokens,
        "latency_ms": r.latency_ms, "created_at": iso(r.created_at),
    }


def _names(ctx, ids: set) -> dict[uuid.UUID, str]:
    ids.discard(None)
    return dict(ctx.db.execute(select(User.id, User.full_name).where(User.id.in_(ids))).all()) if ids else {}


@router.get("/incidents", response_model=IncidentPage)
def list_incidents(
    ctx: Org,
    project_id: uuid.UUID | None = None,
    env_id: uuid.UUID | None = None,
    status: str | None = Query(default=None, pattern="^(open|acknowledged|investigating|resolved|active)$"),
    severity: str | None = Query(default=None, pattern="^(critical|high|medium|low)$"),
    service: str | None = Query(default=None, max_length=128),
    q: str | None = Query(default=None, max_length=120),
    started_after: datetime | None = None,
    started_before: datetime | None = None,
    sort: str = Query(default="recent", pattern="^(recent|oldest|updated|severity)$"),
    limit: int = Query(default=25, ge=1, le=100), offset: int = Query(default=0, ge=0),
):
    where = [Incident.org_id == ctx.org.id, Incident.merged_into_id.is_(None)]
    if project_id:
        where.append(Incident.project_id == project_id)
    if env_id:
        where.append(Incident.env_id == env_id)
    if status == "active":
        where.append(Incident.status != "resolved")
    elif status:
        where.append(Incident.status == status)
    if severity:
        where.append(Incident.severity == severity)
    if service:
        where.append(Incident.affected_services.contains([service]))
    if q and q.strip():
        like = f"%{q.strip()}%"
        where.append(or_(Incident.title.ilike(like), Incident.summary.ilike(like), Incident.root_cause_service.ilike(like)))
    if started_after:
        where.append(Incident.started_at >= started_after)
    if started_before:
        where.append(Incident.started_at < started_before)
    total = ctx.db.scalar(select(func.count()).select_from(Incident).where(*where))
    rows = ctx.db.scalars(select(Incident).where(*where).order_by(SORTS[sort], Incident.started_at.desc()).limit(limit).offset(offset)).all()
    names = _names(ctx, {i.assignee_id for i in rows})
    return IncidentPage(total=total, limit=limit, offset=offset, items=[_summary(i, names) for i in rows])


@router.get("/incidents/{incident_id}")
def get_incident(incident_id: uuid.UUID, ctx: Org):
    incident = ctx.get(Incident, incident_id, "Incident")
    db = ctx.db
    names = _names(ctx, {incident.assignee_id} | {e.actor_id for e in incident.events} | {f.user_id for f in incident.feedback})
    project = db.get(Project, incident.project_id)
    env = db.get(Environment, incident.env_id)
    report = incident.reports[0] if incident.reports else None
    return {
        **_summary(incident, names),
        "project_name": project.name if project else None, "environment_name": env.name if env else None,
        "analysis_error": incident.analysis_error,
        "anomalies": [_anomaly_out(a) for a in incident.anomalies],
        "candidates": [
            {"id": str(c.id), "rank": c.rank, "service": c.service, "category": c.category, "score": c.score, "is_symptom": c.is_symptom,
             "factors": c.factors, "explanation": c.explanation, "ranker_version": c.ranker_version}
            for c in incident.candidates
        ],
        "evidence": [
            {"id": str(e.id), "key": e.key, "kind": e.kind, "service": e.service, "ts": iso(e.ts), "summary": e.summary, "snippet": e.snippet,
             "ref": e.ref, "relevance": e.relevance}
            for e in incident.evidence
        ],
        "timeline": [
            {"id": str(e.id), "kind": e.kind, "message": e.message, "actor": names.get(e.actor_id), "occurred_at": iso(e.occurred_at), "created_at": iso(e.created_at)}
            for e in incident.events
        ],
        "report": _report_out(report) if report else None,
        "report_versions": [{"version": r.version, "generator": r.generator, "is_llm": r.is_llm, "created_at": iso(r.created_at)} for r in incident.reports],
        "feedback": [
            {"id": str(f.id), "target": f.target, "verdict": f.verdict, "candidate_service": f.candidate_service, "actual_service": f.actual_service,
             "comment": f.comment, "user": names.get(f.user_id), "created_at": iso(f.created_at)}
            for f in incident.feedback
        ],
    }


@router.post("/incidents/{incident_id}/actions/{action}")
def transition(incident_id: uuid.UUID, action: str, body: ActionIn, ctx: Developer, request: Request):
    """acknowledge | investigate | resolve | reopen"""
    if action not in TRANSITIONS:
        raise HTTPException(404, "Unknown action")
    incident = ctx.db.scalar(select(Incident).where(Incident.id == incident_id, Incident.org_id == ctx.org.id).with_for_update())
    if incident is None or incident.merged_into_id is not None:
        raise HTTPException(404, "Incident not found")
    allowed_from, target = TRANSITIONS[action]
    if incident.status not in allowed_from:
        raise HTTPException(409, f"Cannot {action} an incident that is {incident.status}")
    now = utcnow()
    previous, incident.status, incident.updated_at = incident.status, target, now
    if action == "acknowledge":
        incident.acknowledged_at = now
        incident.assignee_id = incident.assignee_id or ctx.user.id
    elif action == "resolve":
        incident.resolved_at = now
    elif action == "reopen":
        incident.resolved_at, incident.signals_recovered_at = None, None
    kind = {"acknowledge": "acknowledged", "investigate": "investigating", "resolve": "resolved", "reopen": "reopened"}[action]
    note = f": {body.note.strip()}" if body.note.strip() else ""
    add_event(ctx.db, incident, kind, f"{ctx.user.full_name} marked the incident {target}{note}", actor_id=ctx.user.id, data={"from": previous, "to": target})
    audit(ctx.db, f"incident.{kind}", request=request, user_id=ctx.user.id, org_id=ctx.org.id, target_type="incident", target_id=incident.id)
    if action == "resolve":
        index_incident(ctx.db, incident)
    ctx.db.commit()
    return _summary(incident, _names(ctx, {incident.assignee_id}))


@router.patch("/incidents/{incident_id}/assignee")
def assign(incident_id: uuid.UUID, body: AssignIn, ctx: Developer, request: Request):
    incident = ctx.get(Incident, incident_id, "Incident")
    name = "nobody"
    if body.assignee_id is not None:
        member = ctx.db.execute(
            select(User).join(Membership, Membership.user_id == User.id).where(Membership.org_id == ctx.org.id, User.id == body.assignee_id)
        ).scalar()
        if member is None:
            raise HTTPException(422, "Assignee must be a member of this organization")
        name = member.full_name
    incident.assignee_id, incident.updated_at = body.assignee_id, utcnow()
    add_event(ctx.db, incident, "assigned", f"{ctx.user.full_name} assigned the incident to {name}", actor_id=ctx.user.id)
    audit(ctx.db, "incident.assigned", request=request, user_id=ctx.user.id, org_id=ctx.org.id, target_type="incident", target_id=incident.id)
    ctx.db.commit()
    return _summary(incident, _names(ctx, {incident.assignee_id}))


@router.post("/incidents/{incident_id}/timeline/comments", status_code=201)
def comment(incident_id: uuid.UUID, body: CommentIn, ctx: Developer):
    incident = ctx.get(Incident, incident_id, "Incident")
    add_event(ctx.db, incident, "comment", body.message.strip(), actor_id=ctx.user.id)
    incident.updated_at = utcnow()
    ctx.db.commit()
    return {"ok": True}


@router.post("/incidents/{incident_id}/analysis", status_code=202)
def request_reanalysis(incident_id: uuid.UUID, ctx: Developer):
    """Queue a fresh root-cause analysis and report (picked up by the pipeline worker)."""
    incident = ctx.get(Incident, incident_id, "Incident")
    incident.analysis_version += 1
    incident.analysis_attempts, incident.analysis_error = 0, None
    add_event(ctx.db, incident, "analysis_requested", f"{ctx.user.full_name} requested a new analysis", actor_id=ctx.user.id)
    ctx.db.commit()
    return {"queued": True, "analysis_version": incident.analysis_version}


@router.get("/incidents/{incident_id}/reports/{version}")
def get_report(incident_id: uuid.UUID, version: int, ctx: Org):
    incident = ctx.get(Incident, incident_id, "Incident")
    report = ctx.db.scalar(select(InvestigationReport).where(InvestigationReport.incident_id == incident.id, InvestigationReport.org_id == ctx.org.id, InvestigationReport.version == version))
    if report is None:
        raise HTTPException(404, "Report not found")
    return _report_out(report)


@router.post("/incidents/{incident_id}/feedback", status_code=201)
def submit_feedback(incident_id: uuid.UUID, body: FeedbackIn, ctx: Developer, request: Request):
    """Engineer verdict on the diagnosis. Feeds evaluation, history similarity and ranker training."""
    incident = ctx.get(Incident, incident_id, "Incident")
    candidate = None
    if body.candidate_id is not None:
        candidate = ctx.db.scalar(select(RootCauseCandidate).where(RootCauseCandidate.id == body.candidate_id, RootCauseCandidate.incident_id == incident.id, RootCauseCandidate.org_id == ctx.org.id))
        if candidate is None:
            raise HTTPException(404, "Root-cause candidate not found for this incident")
    elif body.target == "root_cause" and incident.candidates:
        candidate = incident.candidates[0]
    feedback = Feedback(
        org_id=ctx.org.id, incident_id=incident.id, candidate_id=candidate.id if candidate else None, user_id=ctx.user.id, target=body.target,
        verdict=body.verdict, candidate_service=candidate.service if candidate else None,
        actual_service=(body.actual_service or "").strip() or None, comment=(body.comment or "").strip() or None,
    )
    ctx.db.add(feedback)
    what = {"root_cause": "root-cause ranking", "report": "investigation report", "detection": "detection"}[body.target]
    add_event(ctx.db, incident, "feedback", f"{ctx.user.full_name} rated the {what} as {body.verdict}" + (f" (actual root cause: {feedback.actual_service})" if feedback.actual_service else ""), actor_id=ctx.user.id)
    audit(ctx.db, "feedback.submitted", request=request, user_id=ctx.user.id, org_id=ctx.org.id, target_type="incident", target_id=incident.id, data={"verdict": body.verdict, "target": body.target})
    ctx.db.flush()
    ctx.db.refresh(incident, ["feedback"])
    index_incident(ctx.db, incident)  # confirmed causes become searchable history
    ctx.db.commit()
    return {"id": str(feedback.id), "verdict": feedback.verdict, "target": feedback.target, "created_at": iso(feedback.created_at)}


@router.get("/reports")
def list_reports(ctx: Org, llm_only: bool = False, limit: int = Query(default=25, ge=1, le=100), offset: int = Query(default=0, ge=0)):
    """Latest investigation report of each incident."""
    latest = select(InvestigationReport.incident_id, func.max(InvestigationReport.version).label("v")).where(InvestigationReport.org_id == ctx.org.id).group_by(InvestigationReport.incident_id).subquery()
    base = (
        select(InvestigationReport, Incident)
        .join(latest, (latest.c.incident_id == InvestigationReport.incident_id) & (latest.c.v == InvestigationReport.version))
        .join(Incident, Incident.id == InvestigationReport.incident_id)
        .where(InvestigationReport.org_id == ctx.org.id, Incident.merged_into_id.is_(None))
    )
    if llm_only:
        base = base.where(InvestigationReport.is_llm)
    total = ctx.db.scalar(select(func.count()).select_from(base.subquery()))
    rows = ctx.db.execute(base.order_by(InvestigationReport.created_at.desc()).limit(limit).offset(offset)).all()
    return {
        "total": total, "limit": limit, "offset": offset,
        "items": [
            {"incident_id": str(i.id), "incident_number": i.number, "incident_title": i.title, "severity": i.severity, "status": i.status,
             "version": r.version, "generator": r.generator, "is_llm": r.is_llm, "created_at": iso(r.created_at),
             "root_cause": r.content.get("probable_root_cause", {}), "summary": r.content.get("incident_summary", "")}
            for r, i in rows
        ],
    }


@router.get("/feedback")
def list_feedback(ctx: Org, limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0)):
    where = [Feedback.org_id == ctx.org.id]
    total = ctx.db.scalar(select(func.count()).select_from(Feedback).where(*where))
    rows = ctx.db.execute(
        select(Feedback, Incident.number, Incident.title, User.full_name).join(Incident, Incident.id == Feedback.incident_id)
        .outerjoin(User, User.id == Feedback.user_id).where(*where).order_by(Feedback.created_at.desc()).limit(limit).offset(offset)
    ).all()
    verdicts = dict(ctx.db.execute(select(Feedback.verdict, func.count()).where(Feedback.org_id == ctx.org.id, Feedback.target == "root_cause").group_by(Feedback.verdict)).all())
    return {
        "total": total, "limit": limit, "offset": offset, "root_cause_verdicts": verdicts,
        "items": [
            {"id": str(f.id), "incident_id": str(f.incident_id), "incident_number": number, "incident_title": title, "target": f.target, "verdict": f.verdict,
             "candidate_service": f.candidate_service, "actual_service": f.actual_service, "comment": f.comment, "user": user, "created_at": iso(f.created_at)}
            for f, number, title, user in rows
        ],
    }


@router.get("/anomalies/unassigned-count")
def unassigned_anomalies(ctx: Org):
    """Open failure anomalies not attached to any incident (supporting signals awaiting correlation)."""
    return {"count": ctx.db.scalar(select(func.count()).select_from(Anomaly).where(Anomaly.org_id == ctx.org.id, Anomaly.ended_at.is_(None), Anomaly.incident_id.is_(None), Anomaly.kind == "failure"))}


@router.get("/evidence/{evidence_id}")
def get_evidence(evidence_id: uuid.UUID, ctx: Org):
    e = ctx.get(Evidence, evidence_id, "Evidence")
    return {"id": str(e.id), "incident_id": str(e.incident_id), "key": e.key, "kind": e.kind, "service": e.service, "ts": iso(e.ts), "summary": e.summary, "snippet": e.snippet, "ref": e.ref}
