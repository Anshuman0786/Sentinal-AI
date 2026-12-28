"""Alert rules, notifications, runbooks, usage, plans, models, system status, search and connection test."""

import json
import time
import uuid
from datetime import UTC, datetime, timedelta

import httpx
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select, text, update

from app.audit import audit
from app.billing.plans import PLANS, effective_plan
from app.billing.provider import get_billing_provider
from app.billing.usage import TELEMETRY_METRICS, month_total
from app.config import settings
from app.deps import Admin, Developer, Org, Owner
from app.mlops import registry
from app.models import (
    AlertRule,
    ApiKey,
    Membership,
    ModelVersion,
    Notification,
    NotificationChannel,
    NotificationDelivery,
    NotificationRule,
    Project,
    Runbook,
    SearchDocument,
    Subscription,
    UsageRecord,
    WorkerHeartbeat,
    utcnow,
)
from app.notifications import dispatch
from app.retrieval.search import hybrid_search, index_documents
from app.routers.common import iso
from app.security.crypto import encrypt
from app.security.tokens import new_api_key, new_token
from app.telemetry import factory

router = APIRouter(prefix="/orgs/{org_id}", tags=["platform"])
public_router = APIRouter(prefix="/public", tags=["public"])


@public_router.get("/plans")
def public_plans():
    """Plan limits for the public plans page. No prices are defined in this release."""
    return {
        "plans": [p.to_dict() for p in PLANS.values()],
        "pricing_note": "Prices are not defined in this release. Plan limits are configurable by the operator.",
        "registration_enabled": settings.registration_enabled,
    }

RULE_SIGNALS = ("error_rate", "latency_p50", "latency_p95", "latency_p99", "request_rate", "log_error_rate")


# ------------------------------------------------------------ alert rules
class AlertRuleIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    env_id: uuid.UUID | None = None
    service: str | None = Field(default=None, max_length=128)
    signal: str = Field(max_length=160, description="error_rate, latency_p95, request_rate, log_error_rate ... or metric:<name>")
    comparator: str = Field(pattern="^(gt|lt)$")
    threshold: float
    for_buckets: int = Field(default=2, ge=1, le=60)
    severity: str = Field(default="high", pattern="^(low|medium|high|critical)$")
    enabled: bool = True


def _rule_out(r: AlertRule) -> dict:
    return {"id": str(r.id), "project_id": str(r.project_id), "env_id": str(r.env_id) if r.env_id else None, "name": r.name, "service": r.service,
            "signal": r.signal, "comparator": r.comparator, "threshold": r.threshold, "for_buckets": r.for_buckets, "severity": r.severity,
            "enabled": r.enabled, "created_at": iso(r.created_at)}


def _check_rule(ctx, project: Project, body: AlertRuleIn) -> None:
    if body.signal not in RULE_SIGNALS and not (body.signal.startswith("metric:") and len(body.signal) > 7):
        raise HTTPException(422, f"signal must be one of {', '.join(RULE_SIGNALS)} or metric:<name>")
    if body.env_id is not None and body.env_id not in {e.id for e in project.environments}:
        raise HTTPException(404, "Environment not found")


@router.get("/projects/{project_id}/alert-rules")
def list_alert_rules(project_id: uuid.UUID, ctx: Org):
    project = ctx.project(project_id)
    rows = ctx.db.scalars(select(AlertRule).where(AlertRule.project_id == project.id, AlertRule.org_id == ctx.org.id).order_by(AlertRule.created_at)).all()
    return {"items": [_rule_out(r) for r in rows], "signals": list(RULE_SIGNALS), "bucket_seconds": settings.agg_bucket_seconds}


@router.post("/projects/{project_id}/alert-rules", status_code=201)
def create_alert_rule(project_id: uuid.UUID, body: AlertRuleIn, ctx: Developer, request: Request):
    project = ctx.project(project_id)
    _check_rule(ctx, project, body)
    if ctx.db.scalar(select(func.count()).select_from(AlertRule).where(AlertRule.project_id == project.id)) >= 100:
        raise HTTPException(409, "A project can have at most 100 alert rules")
    rule = AlertRule(org_id=ctx.org.id, project_id=project.id, created_by=ctx.user.id, **body.model_dump())
    ctx.db.add(rule)
    audit(ctx.db, "alert_rule.created", request=request, user_id=ctx.user.id, org_id=ctx.org.id, target_type="alert_rule", target_id=rule.id)
    ctx.db.commit()
    return _rule_out(rule)


@router.put("/projects/{project_id}/alert-rules/{rule_id}")
def update_alert_rule(project_id: uuid.UUID, rule_id: uuid.UUID, body: AlertRuleIn, ctx: Developer, request: Request):
    project = ctx.project(project_id)
    rule = ctx.get(AlertRule, rule_id, "Alert rule")
    if rule.project_id != project.id:
        raise HTTPException(404, "Alert rule not found")
    _check_rule(ctx, project, body)
    for key, value in body.model_dump().items():
        setattr(rule, key, value)
    audit(ctx.db, "alert_rule.updated", request=request, user_id=ctx.user.id, org_id=ctx.org.id, target_type="alert_rule", target_id=rule.id)
    ctx.db.commit()
    return _rule_out(rule)


@router.delete("/projects/{project_id}/alert-rules/{rule_id}", status_code=204)
def delete_alert_rule(project_id: uuid.UUID, rule_id: uuid.UUID, ctx: Developer, request: Request):
    project = ctx.project(project_id)
    rule = ctx.get(AlertRule, rule_id, "Alert rule")
    if rule.project_id != project.id:
        raise HTTPException(404, "Alert rule not found")
    ctx.db.delete(rule)
    audit(ctx.db, "alert_rule.deleted", request=request, user_id=ctx.user.id, org_id=ctx.org.id, target_type="alert_rule", target_id=rule_id)
    ctx.db.commit()


# -------------------------------------------------- notification channels
class ChannelIn(BaseModel):
    kind: str = Field(pattern="^(email|webhook|slack)$")
    name: str = Field(min_length=1, max_length=96)
    recipients: list[EmailStr] = Field(default_factory=list, max_length=20)
    url: str | None = Field(default=None, max_length=1000)
    enabled: bool = True


class RoutingRuleIn(BaseModel):
    channel_id: uuid.UUID
    project_id: uuid.UUID | None = None
    env_id: uuid.UUID | None = None
    min_severity: str = Field(default="high", pattern="^(low|medium|high|critical)$")
    events: list[str] = Field(default_factory=list, max_length=8)
    enabled: bool = True


def _channel_out(c: NotificationChannel, signing_secret: str | None = None) -> dict:
    return {"id": str(c.id), "kind": c.kind, "name": c.name, "enabled": c.enabled, "config": c.config, "created_at": iso(c.created_at),
            "has_destination": c.secret_encrypted is not None,
            # Shown once so the receiver can verify X-Sentinel-Signature. The URL itself is never returned.
            "signing_secret": signing_secret}


@router.get("/notification-channels")
def list_channels(ctx: Admin):
    channels = ctx.db.scalars(select(NotificationChannel).where(NotificationChannel.org_id == ctx.org.id).order_by(NotificationChannel.created_at)).all()
    rules = ctx.db.scalars(select(NotificationRule).where(NotificationRule.org_id == ctx.org.id).order_by(NotificationRule.created_at)).all()
    return {
        "channels": [_channel_out(c) for c in channels],
        "rules": [{"id": str(r.id), "channel_id": str(r.channel_id), "project_id": str(r.project_id) if r.project_id else None, "env_id": str(r.env_id) if r.env_id else None,
                   "min_severity": r.min_severity, "events": r.events, "enabled": r.enabled} for r in rules],
        "events": list(dispatch.EVENTS), "email_configured": bool(settings.smtp_host),
    }


@router.post("/notification-channels", status_code=201)
def create_channel(body: ChannelIn, ctx: Admin, request: Request):
    config = {"recipients": [str(r) for r in body.recipients]} if body.kind == "email" else {"host": httpx.URL(body.url).host if body.url else None}
    try:
        dispatch.validate_channel(body.kind, config, body.url)
    except (ValueError, httpx.InvalidURL) as exc:
        raise HTTPException(422, str(exc)) from exc
    if ctx.db.scalar(select(func.count()).select_from(NotificationChannel).where(NotificationChannel.org_id == ctx.org.id)) >= 25:
        raise HTTPException(409, "An organization can have at most 25 notification channels")
    signing_secret = new_token(24) if body.kind == "webhook" else None
    secret = encrypt(json.dumps({"url": body.url, "signing_secret": signing_secret})) if body.kind != "email" else None
    channel = NotificationChannel(org_id=ctx.org.id, kind=body.kind, name=body.name.strip(), config=config, secret_encrypted=secret, enabled=body.enabled)
    ctx.db.add(channel)
    audit(ctx.db, "notification_channel.created", request=request, user_id=ctx.user.id, org_id=ctx.org.id, target_type="notification_channel", target_id=channel.id, data={"kind": body.kind})
    ctx.db.commit()
    return _channel_out(channel, signing_secret)


@router.patch("/notification-channels/{channel_id}")
def toggle_channel(channel_id: uuid.UUID, ctx: Admin, enabled: bool):
    channel = ctx.get(NotificationChannel, channel_id, "Channel")
    channel.enabled = enabled
    ctx.db.commit()
    return _channel_out(channel)


@router.delete("/notification-channels/{channel_id}", status_code=204)
def delete_channel(channel_id: uuid.UUID, ctx: Admin, request: Request):
    channel = ctx.get(NotificationChannel, channel_id, "Channel")
    ctx.db.execute(update(NotificationDelivery).where(NotificationDelivery.channel_id == channel.id, NotificationDelivery.status == "pending").values(status="dead", last_error="channel deleted"))
    ctx.db.query(NotificationDelivery).filter(NotificationDelivery.channel_id == channel.id).delete()
    ctx.db.delete(channel)
    audit(ctx.db, "notification_channel.deleted", request=request, user_id=ctx.user.id, org_id=ctx.org.id, target_type="notification_channel", target_id=channel_id)
    ctx.db.commit()


@router.post("/notification-channels/{channel_id}/test")
def test_channel(channel_id: uuid.UUID, ctx: Admin):
    """Send a clearly labelled test message through the channel and report the outcome."""
    channel = ctx.get(NotificationChannel, channel_id, "Channel")
    payload = {
        "event": "test", "title": "[TEST] SentinelAI notification channel test", "text": f"Test message requested by {ctx.user.full_name}. No incident is open.",
        "incident": {"id": "00000000-0000-0000-0000-000000000000", "number": 0, "title": "Test notification", "severity": "low", "status": "resolved",
                     "affected_services": [], "probable_root_cause": None, "root_cause_uncertain": True, "started_at": utcnow().isoformat(),
                     "url": settings.public_app_url, "project_id": None, "environment_id": None},
        "sent_at": utcnow().isoformat(),
    }
    try:
        status = dispatch.deliver(channel, payload)
        return {"ok": status < 400, "status": status}
    except Exception as exc:  # noqa: BLE001 - report the failure to the admin instead of raising
        return {"ok": False, "error": str(exc)[:300]}


@router.post("/notification-rules", status_code=201)
def create_routing_rule(body: RoutingRuleIn, ctx: Admin):
    ctx.get(NotificationChannel, body.channel_id, "Channel")
    if body.project_id:
        ctx.project(body.project_id)
    if body.env_id:
        ctx.environment(body.env_id)
    unknown = set(body.events) - set(dispatch.EVENTS)
    if unknown:
        raise HTTPException(422, f"Unknown events: {', '.join(sorted(unknown))}")
    rule = NotificationRule(org_id=ctx.org.id, **body.model_dump())
    ctx.db.add(rule)
    ctx.db.commit()
    return {"id": str(rule.id)}


@router.delete("/notification-rules/{rule_id}", status_code=204)
def delete_routing_rule(rule_id: uuid.UUID, ctx: Admin):
    ctx.db.delete(ctx.get(NotificationRule, rule_id, "Rule"))
    ctx.db.commit()


@router.get("/notification-deliveries")
def delivery_history(ctx: Admin, limit: int = Query(default=50, ge=1, le=200)):
    rows = ctx.db.execute(
        select(NotificationDelivery, NotificationChannel.name, NotificationChannel.kind)
        .join(NotificationChannel, NotificationChannel.id == NotificationDelivery.channel_id)
        .where(NotificationDelivery.org_id == ctx.org.id).order_by(NotificationDelivery.created_at.desc()).limit(limit)
    ).all()
    return {"items": [
        {"id": str(d.id), "channel": name, "kind": kind, "event": d.event, "status": d.status, "attempts": d.attempts, "last_error": d.last_error,
         "response_status": d.response_status, "incident_id": str(d.incident_id) if d.incident_id else None, "title": d.payload.get("title"),
         "created_at": iso(d.created_at), "sent_at": iso(d.sent_at)}
        for d, name, kind in rows
    ]}


# ---------------------------------------------------- in-app notifications
@router.get("/notifications")
def my_notifications(ctx: Org, unread_only: bool = False, limit: int = Query(default=30, ge=1, le=100)):
    where = [Notification.org_id == ctx.org.id, Notification.user_id == ctx.user.id]
    unread = ctx.db.scalar(select(func.count()).select_from(Notification).where(*where, Notification.read_at.is_(None)))
    if unread_only:
        where.append(Notification.read_at.is_(None))
    rows = ctx.db.scalars(select(Notification).where(*where).order_by(Notification.created_at.desc()).limit(limit)).all()
    return {"unread": unread, "items": [
        {"id": str(n.id), "title": n.title, "body": n.body, "severity": n.severity, "incident_id": str(n.incident_id) if n.incident_id else None,
         "read": n.read_at is not None, "created_at": iso(n.created_at)} for n in rows
    ]}


@router.post("/notifications/read", status_code=204)
def mark_notifications_read(ctx: Org, notification_id: uuid.UUID | None = None):
    stmt = update(Notification).where(Notification.org_id == ctx.org.id, Notification.user_id == ctx.user.id, Notification.read_at.is_(None)).values(read_at=utcnow())
    if notification_id:
        stmt = stmt.where(Notification.id == notification_id)
    ctx.db.execute(stmt)
    ctx.db.commit()


# ---------------------------------------------------------------- runbooks
class RunbookIn(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    content: str = Field(min_length=10, max_length=20000)
    project_id: uuid.UUID | None = None


def _runbook_out(r: Runbook) -> dict:
    return {"id": str(r.id), "title": r.title, "content": r.content, "project_id": str(r.project_id) if r.project_id else None, "updated_at": iso(r.updated_at)}


def _index_runbook(ctx, runbook: Runbook) -> None:
    index_documents(ctx.db, [{"org_id": ctx.org.id, "project_id": runbook.project_id, "kind": "runbook", "ref_id": runbook.id, "title": runbook.title, "content": runbook.content, "ts": None}])


@router.get("/runbooks")
def list_runbooks(ctx: Org):
    rows = ctx.db.scalars(select(Runbook).where(Runbook.org_id == ctx.org.id).order_by(Runbook.title)).all()
    return {"items": [_runbook_out(r) for r in rows]}


@router.post("/runbooks", status_code=201)
def create_runbook(body: RunbookIn, ctx: Developer):
    """Runbooks are retrieved as evidence for matching incidents. Their text is treated as untrusted input by the report generator."""
    if body.project_id:
        ctx.project(body.project_id)
    if ctx.db.scalar(select(func.count()).select_from(Runbook).where(Runbook.org_id == ctx.org.id)) >= 500:
        raise HTTPException(409, "An organization can have at most 500 runbooks")
    runbook = Runbook(org_id=ctx.org.id, project_id=body.project_id, title=body.title.strip(), content=body.content, created_by=ctx.user.id, updated_at=utcnow())
    ctx.db.add(runbook)
    ctx.db.flush()
    _index_runbook(ctx, runbook)
    ctx.db.commit()
    return _runbook_out(runbook)


@router.put("/runbooks/{runbook_id}")
def update_runbook(runbook_id: uuid.UUID, body: RunbookIn, ctx: Developer):
    runbook = ctx.get(Runbook, runbook_id, "Runbook")
    if body.project_id:
        ctx.project(body.project_id)
    runbook.title, runbook.content, runbook.project_id, runbook.updated_at = body.title.strip(), body.content, body.project_id, utcnow()
    _index_runbook(ctx, runbook)
    ctx.db.commit()
    return _runbook_out(runbook)


@router.delete("/runbooks/{runbook_id}", status_code=204)
def delete_runbook(runbook_id: uuid.UUID, ctx: Developer):
    runbook = ctx.get(Runbook, runbook_id, "Runbook")
    ctx.db.query(SearchDocument).filter(SearchDocument.org_id == ctx.org.id, SearchDocument.kind == "runbook", SearchDocument.ref_id == str(runbook.id)).delete()
    ctx.db.delete(runbook)
    ctx.db.commit()


@router.get("/search")
def search(ctx: Org, q: str = Query(min_length=2, max_length=300), kind: str | None = Query(default=None, pattern="^(incident|runbook|log_signature)$"),
           project_id: uuid.UUID | None = None, limit: int = Query(default=10, ge=1, le=30)):
    """Hybrid (keyword + vector) search over this organization's incidents, runbooks and error signatures."""
    hits = hybrid_search(ctx.db, ctx.org.id, q, kinds=[kind] if kind else ["incident", "runbook", "log_signature"], project_id=project_id, limit=limit)
    return {"items": [
        {"kind": h.kind, "ref_id": h.ref_id, "title": h.title, "snippet": h.content[:400], "service": h.service, "ts": iso(h.ts), "score": h.score,
         "matched": [m for m, r in (("keyword", h.keyword_rank), ("semantic", h.vector_rank)) if r is not None], "meta": h.meta}
        for h in hits
    ]}


# ---------------------------------------------------------- usage and plan
@router.get("/usage")
def usage(ctx: Org, days: int = Query(default=30, ge=1, le=92)):
    plan = effective_plan(ctx.db, ctx.org.id)
    today = datetime.now(UTC).date()
    rows = ctx.db.execute(
        select(UsageRecord.day, UsageRecord.metric, func.sum(UsageRecord.quantity)).where(UsageRecord.org_id == ctx.org.id, UsageRecord.day >= today - timedelta(days=days - 1))
        .group_by(UsageRecord.day, UsageRecord.metric).order_by(UsageRecord.day)
    ).all()
    daily: dict[str, dict] = {}
    for day, metric, quantity in rows:
        daily.setdefault(day.isoformat(), {})[metric] = int(quantity)
    by_project = ctx.db.execute(
        select(Project.name, func.sum(UsageRecord.quantity)).join(Project, Project.id == UsageRecord.project_id)
        .where(UsageRecord.org_id == ctx.org.id, UsageRecord.day >= today.replace(day=1), UsageRecord.metric.in_(("traces", "logs", "metrics")))
        .group_by(Project.name).order_by(func.sum(UsageRecord.quantity).desc())
    ).all()
    events = month_total(ctx.db, ctx.org.id, ("traces", "logs", "metrics"))
    return {
        "plan": plan.to_dict(),
        "month": today.strftime("%Y-%m"),
        "current": {
            "events": events, "bytes": month_total(ctx.db, ctx.org.id, ("bytes",)),
            "llm_investigations": month_total(ctx.db, ctx.org.id, ("llm_investigations",)),
            "llm_input_tokens": month_total(ctx.db, ctx.org.id, ("llm_input_tokens",)), "llm_output_tokens": month_total(ctx.db, ctx.org.id, ("llm_output_tokens",)),
            "projects": ctx.db.scalar(select(func.count()).select_from(Project).where(Project.org_id == ctx.org.id, Project.archived_at.is_(None))),
            "members": ctx.db.scalar(select(func.count()).select_from(Membership).where(Membership.org_id == ctx.org.id)),
        },
        "daily": [{"day": day, **{m: values.get(m, 0) for m in TELEMETRY_METRICS}, "llm_investigations": values.get("llm_investigations", 0)} for day, values in daily.items()],
        "by_project": [{"project": name, "events": int(quantity)} for name, quantity in by_project],
        "note": "Telemetry counters are flushed from the ingestion gateway about every 30 seconds.",
    }


@router.get("/billing")
def billing(ctx: Org):
    sub = ctx.db.get(Subscription, ctx.org.id)
    provider = get_billing_provider()
    return {
        "plan_key": sub.plan_key if sub else "free", "status": sub.status if sub else "active", "provider": sub.provider if sub else "none",
        "current_period_end": iso(sub.current_period_end) if sub else None, "overrides": sub.overrides if sub else {},
        "plans": [p.to_dict() for p in PLANS.values()],
        "self_service": provider is not None, "provider_mode": provider.name if provider else "operator_managed",
        "pricing_note": "Prices are not defined in this release. Plan limits are configurable.",
    }


class PlanIn(BaseModel):
    plan_key: str = Field(max_length=32)


@router.post("/billing/plan")
def change_plan(body: PlanIn, ctx: Owner, request: Request):
    """Change plan through the configured billing provider. Only the local test provider exists; it charges nothing."""
    provider = get_billing_provider()
    if provider is None:
        raise HTTPException(409, "Plan changes are managed by the operator in this deployment")
    if body.plan_key not in PLANS:
        raise HTTPException(422, "Unknown plan")
    result = provider.change_plan(ctx.db, ctx.org.id, body.plan_key)
    audit(ctx.db, "subscription.changed", request=request, user_id=ctx.user.id, org_id=ctx.org.id, target_type="subscription", target_id=ctx.org.id, data={"plan": body.plan_key, "provider": provider.name})
    ctx.db.commit()
    return {"status": result.status, "checkout_url": result.checkout_url, "reference": result.reference, "provider": provider.name}


# ------------------------------------------------------------------ models
def _model_out(m: ModelVersion) -> dict:
    return {"id": str(m.id), "kind": m.kind, "scope": m.scope, "env_id": str(m.env_id) if m.env_id else None, "version": m.version, "stage": m.stage,
            "training_rows": m.training_rows, "dataset_hash": m.dataset_hash[:16], "metrics": m.metrics, "params": m.params, "notes": m.notes,
            "created_at": iso(m.created_at), "promoted_at": iso(m.promoted_at), "shared": m.org_id is None}


@router.get("/models")
def list_models(ctx: Org, limit: int = Query(default=100, ge=1, le=300)):
    """Models trained on this organization's data, plus platform-wide models (read-only)."""
    rows = ctx.db.scalars(
        select(ModelVersion).where((ModelVersion.org_id == ctx.org.id) | (ModelVersion.org_id.is_(None))).order_by(ModelVersion.created_at.desc()).limit(limit)
    ).all()
    return {"items": [_model_out(m) for m in rows]}


@router.post("/models/{model_id}/promote")
def promote_model(model_id: uuid.UUID, ctx: Admin, request: Request):
    model = ctx.get(ModelVersion, model_id, "Model")
    if model.stage not in ("candidate", "archived"):
        raise HTTPException(409, f"A {model.stage} model cannot be promoted")
    registry.promote(ctx.db, model, user_id=ctx.user.id, note=f"promoted manually by {ctx.user.email}")
    audit(ctx.db, "model.promoted", request=request, user_id=ctx.user.id, org_id=ctx.org.id, target_type="model", target_id=model.id, data={"version": model.version})
    ctx.db.commit()
    return _model_out(model)


@router.post("/models/{model_id}/rollback")
def rollback_model(model_id: uuid.UUID, ctx: Admin, request: Request):
    """Archive this production model and restore the previously promoted one for the same scope."""
    model = ctx.get(ModelVersion, model_id, "Model")
    if model.stage != "production":
        raise HTTPException(409, "Only a production model can be rolled back")
    restored = registry.rollback(ctx.db, model.kind, model.env_id, model.scope, user_id=ctx.user.id)
    if restored is None:
        raise HTTPException(409, "There is no earlier model to roll back to")
    audit(ctx.db, "model.rolled_back", request=request, user_id=ctx.user.id, org_id=ctx.org.id, target_type="model", target_id=model.id, data={"restored": restored.version})
    ctx.db.commit()
    return _model_out(restored)


# ------------------------------------------------------------------ system
@router.get("/system")
def system_status(ctx: Admin):
    """Health of the shared processing pipeline (no tenant data)."""
    now = utcnow()
    workers = ctx.db.scalars(select(WorkerHeartbeat).where(WorkerHeartbeat.last_beat_at >= now - timedelta(minutes=10)).order_by(WorkerHeartbeat.kind, WorkerHeartbeat.name)).all()
    return {
        "bucket_seconds": settings.agg_bucket_seconds, "llm_provider": settings.llm_provider, "embedding_provider": settings.embedding_provider,
        "email_configured": bool(settings.smtp_host),
        "workers": [{"kind": w.kind, "name": w.name.split("@")[-1], "healthy": w.last_beat_at >= now - timedelta(seconds=90), "last_beat_at": iso(w.last_beat_at), "info": w.info} for w in workers],
    }


# --------------------------------------------------------- connection test
class ConnectionTestIn(BaseModel):
    env_id: uuid.UUID


@router.post("/projects/{project_id}/connection-test")
def connection_test(project_id: uuid.UUID, body: ConnectionTestIn, ctx: Developer):
    """Send real OTLP telemetry through the public ingestion endpoint and confirm it is stored.

    Uses a temporary key that expires within minutes. Each stage is reported so a
    failure shows where the path is broken.
    """
    project = ctx.project(project_id)
    env = next((e for e in project.environments if e.id == body.env_id), None)
    if env is None:
        raise HTTPException(404, "Environment not found")
    plaintext, prefix, key_hash = new_api_key()
    key = ApiKey(org_id=ctx.org.id, project_id=project.id, env_id=env.id, name="connection-test (temporary)", prefix=prefix, key_hash=key_hash,
                 created_by=ctx.user.id, expires_at=utcnow() + timedelta(minutes=3))
    ctx.db.add(key)
    ctx.db.commit()

    marker = f"sentinel-connection-test-{uuid.uuid4().hex[:12]}"
    from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest

    request = ExportLogsServiceRequest()
    factory.add_log(request, "sentinel-connection-test", f"SentinelAI connection test {marker}", attributes={"sentinel.test": True})
    stages = [{"stage": "key_issued", "ok": True, "detail": f"temporary key {prefix}… (expires in 3 minutes)"}]
    started = time.perf_counter()
    try:
        gateway = (settings.ingest_internal_url or settings.public_ingest_url).rstrip("/")
        response = httpx.post(f"{gateway}/v1/logs", content=request.SerializeToString(),
                              headers={"Authorization": f"Bearer {plaintext}", "Content-Type": "application/x-protobuf"}, timeout=10.0)
        accepted = response.status_code == 200
        stages.append({"stage": "gateway_accepted", "ok": accepted, "detail": f"HTTP {response.status_code} from the ingestion gateway (/v1/logs)"})
    except httpx.HTTPError as exc:
        accepted = False
        stages.append({"stage": "gateway_accepted", "ok": False, "detail": f"could not reach the ingestion gateway: {type(exc).__name__}"})

    stored = False
    if accepted:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and not stored:
            stored = bool(ctx.db.execute(text("SELECT 1 FROM logs WHERE env_id = :env AND org_id = :org AND ts > now() - interval '5 minutes' AND body LIKE :m LIMIT 1"),
                                         {"env": env.id, "org": ctx.org.id, "m": f"%{marker}"}).scalar())
            if not stored:
                time.sleep(0.5)
        stages.append({"stage": "stored", "ok": stored, "detail": "log record found in storage" if stored else "not stored within 15s - check the telemetry writer worker and Kafka"})
    key.revoked_at = utcnow()
    ctx.db.commit()
    return {"ok": accepted and stored, "elapsed_ms": int((time.perf_counter() - started) * 1000), "stages": stages}
