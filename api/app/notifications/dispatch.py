"""Incident notifications: in-app, email, signed webhooks and Slack.

Enqueueing is idempotent: each (recipient or channel, incident, event, severity)
combination has a dedupe key with a unique constraint, so an unchanged incident
never notifies twice. External deliveries go through an outbox with retries.
"""

import json
import logging
import time
from datetime import timedelta
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.config import settings
from app.models import (
    SEVERITY_RANK,
    Incident,
    Membership,
    Notification,
    NotificationChannel,
    NotificationDelivery,
    NotificationRule,
    User,
    utcnow,
)
from app.notifications.email import send_smtp
from app.observability import NOTIFICATIONS_SENT
from app.security.crypto import decrypt, sign_payload
from app.security.ssrf import UnsafeUrlError, resolve_public_url

logger = logging.getLogger(__name__)
EVENTS = ("opened", "severity_increased", "reopened", "resolved")
MAX_ATTEMPTS = 6
SLACK_HOSTS = ("hooks.slack.com",)


def _incident_url(incident: Incident) -> str:
    return f"{settings.public_app_url}/app/incidents/{incident.id}"


def _title(incident: Incident, event: str) -> str:
    label = {
        "opened": "New incident", "severity_increased": f"Severity raised to {incident.severity}", "reopened": "Incident reopened",
        "resolved": "Incident resolved",
    }[event]
    return f"[{incident.severity.upper()}] {label}: #{incident.number} {incident.title}"


def _payload(incident: Incident, event: str) -> dict:
    return {
        "event": f"incident.{event}",
        "incident": {
            "id": str(incident.id), "number": incident.number, "title": incident.title, "severity": incident.severity,
            "status": incident.status, "affected_services": list(incident.affected_services),
            "probable_root_cause": incident.root_cause_service, "root_cause_uncertain": incident.root_cause_uncertain,
            "started_at": incident.started_at.isoformat(), "url": _incident_url(incident),
            "project_id": str(incident.project_id), "environment_id": str(incident.env_id),
        },
        "sent_at": utcnow().isoformat(),
    }


def enqueue(db: Session, incident: Incident, event: str, key: str) -> int:
    """Create in-app notifications and outbox rows for an incident event.

    `key` identifies the triggering timeline entry; together with the unique
    constraints it guarantees one notification per recipient per occurrence.
    """
    dedupe = f"{incident.id}:{key}"[:128]
    created = 0
    members = db.execute(select(User).join(Membership, Membership.user_id == User.id).where(Membership.org_id == incident.org_id, User.is_active)).scalars()
    body = f"Affected: {', '.join(incident.affected_services) or 'n/a'}." + (f" Probable origin: {incident.root_cause_service}{' (uncertain)' if incident.root_cause_uncertain else ''}." if incident.root_cause_service else "")
    for user in members:
        minimum = user.preferences.get("in_app_min_severity", "low")
        if SEVERITY_RANK[incident.severity] < SEVERITY_RANK.get(minimum, 0):
            continue
        created += len(db.execute(
            insert(Notification).values(
                org_id=incident.org_id, user_id=user.id, incident_id=incident.id, title=_title(incident, event), body=body,
                severity=incident.severity, dedupe_key=dedupe,
            ).on_conflict_do_nothing(index_elements=["user_id", "dedupe_key"]).returning(Notification.id)
        ).all())

    rules = db.execute(
        select(NotificationRule, NotificationChannel).join(NotificationChannel, NotificationChannel.id == NotificationRule.channel_id).where(
            NotificationRule.org_id == incident.org_id, NotificationRule.enabled, NotificationChannel.enabled,
            (NotificationRule.project_id.is_(None)) | (NotificationRule.project_id == incident.project_id),
            (NotificationRule.env_id.is_(None)) | (NotificationRule.env_id == incident.env_id),
        )
    ).all()
    for rule, channel in rules:
        if SEVERITY_RANK[incident.severity] < SEVERITY_RANK[rule.min_severity] or (rule.events and event not in rule.events):
            continue
        created += len(db.execute(
            insert(NotificationDelivery).values(
                org_id=incident.org_id, channel_id=channel.id, incident_id=incident.id, event=event, dedupe_key=dedupe,
                payload={**_payload(incident, event), "title": _title(incident, event), "text": body}, next_attempt_at=utcnow(),
            ).on_conflict_do_nothing(index_elements=["channel_id", "dedupe_key"]).returning(NotificationDelivery.id)
        ).all())
    return created


def validate_channel(kind: str, config: dict, url: str | None) -> None:
    """Raise ValueError if a channel configuration is unusable or unsafe."""
    if kind == "email":
        recipients = config.get("recipients") or []
        if not recipients or len(recipients) > 20 or not all(isinstance(r, str) and "@" in r for r in recipients):
            raise ValueError("Email channels need 1-20 recipient addresses")
    elif kind in ("webhook", "slack"):
        if not url:
            raise ValueError("A destination URL is required")
        if kind == "slack" and (urlsplit(url).scheme != "https" or urlsplit(url).hostname not in SLACK_HOSTS):
            raise ValueError("Slack channels require an https://hooks.slack.com/ incoming-webhook URL")
        try:
            resolve_public_url(url)
        except UnsafeUrlError as exc:
            raise ValueError(str(exc)) from exc
    else:
        raise ValueError("Unknown channel kind")


def _post(url: str, body: bytes, headers: dict[str, str]) -> int:
    """POST to a validated public URL, connecting to the IP that was validated."""
    host, ip, port = resolve_public_url(url)
    parts = urlsplit(url)
    netloc = f"[{ip}]:{port}" if ":" in ip else f"{ip}:{port}"
    target = f"{parts.scheme}://{netloc}{parts.path or '/'}" + (f"?{parts.query}" if parts.query else "")
    with httpx.Client(timeout=8.0, follow_redirects=False) as client:
        response = client.post(target, content=body, headers={**headers, "Host": host}, extensions={"sni_hostname": host})
    return response.status_code


def deliver(channel: NotificationChannel, payload: dict) -> int:
    """Send one notification. Returns an HTTP-like status code; raises on transport failure."""
    secret = decrypt(channel.secret_encrypted) if channel.secret_encrypted else None
    if channel.kind == "email":
        if not settings.smtp_host:
            raise RuntimeError("SMTP is not configured")
        incident = payload["incident"]
        text_body = f"{payload['title']}\n\n{payload['text']}\n\nStatus: {incident['status']}\nStarted: {incident['started_at']}\n\nOpen in SentinelAI: {incident['url']}\n"
        for recipient in channel.config.get("recipients", []):
            send_smtp(recipient, payload["title"], text_body)
        return 250
    if not secret:
        raise RuntimeError("channel has no destination configured")
    config = json.loads(secret)
    if channel.kind == "slack":
        incident = payload["incident"]
        message = {"text": f"*{payload['title']}*\n{payload['text']}\n<{incident['url']}|Open incident #{incident['number']}>"}
        return _post(config["url"], json.dumps(message).encode(), {"Content-Type": "application/json"})
    body = json.dumps({k: v for k, v in payload.items() if k not in ("title", "text")}, separators=(",", ":")).encode()
    timestamp = str(int(time.time()))
    headers = {
        "Content-Type": "application/json", "User-Agent": "SentinelAI-Webhook/1",
        "X-Sentinel-Event": payload["event"], "X-Sentinel-Timestamp": timestamp,
        "X-Sentinel-Signature": "sha256=" + sign_payload(config["signing_secret"], timestamp, body),
    }
    return _post(config["url"], body, headers)


def process_outbox(db: Session, limit: int = 20) -> int:
    """Attempt due deliveries. Failures back off exponentially and are marked dead after MAX_ATTEMPTS."""
    rows = db.scalars(
        select(NotificationDelivery)
        .where(NotificationDelivery.status == "pending", NotificationDelivery.next_attempt_at <= utcnow())
        .order_by(NotificationDelivery.next_attempt_at).limit(limit).with_for_update(skip_locked=True)
    ).all()
    sent = 0
    for row in rows:
        channel = db.get(NotificationChannel, row.channel_id)
        row.attempts += 1
        try:
            if channel is None or not channel.enabled:
                raise RuntimeError("channel disabled or deleted")
            status = deliver(channel, row.payload)
            row.response_status = status
            if status >= 400:
                raise RuntimeError(f"destination returned HTTP {status}")
            row.status, row.sent_at, row.last_error = "sent", utcnow(), None
            sent += 1
            NOTIFICATIONS_SENT.labels(channel.kind, "sent").inc()
        except Exception as exc:  # noqa: BLE001 - every failure is recorded and retried
            row.last_error = str(exc)[:500]
            permanent = isinstance(exc, UnsafeUrlError) or (row.response_status is not None and 400 <= row.response_status < 500 and row.response_status not in (408, 429))
            row.status = "dead" if permanent or row.attempts >= MAX_ATTEMPTS else "pending"
            row.next_attempt_at = utcnow() + timedelta(seconds=min(3600, 15 * 2**row.attempts))
            NOTIFICATIONS_SENT.labels(channel.kind if channel else "unknown", "failed").inc()
    db.commit()
    return sent
