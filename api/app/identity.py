"""Identity business logic: accounts, sessions, one-time tokens, organizations."""

import re
import uuid
from datetime import timedelta

from fastapi import HTTPException, Request, status
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session as DbSession

from app.billing.plans import effective_plan
from app.config import settings
from app.models import (
    AuthToken,
    Environment,
    Membership,
    Organization,
    Project,
    Session,
    Subscription,
    User,
    utcnow,
)
from app.notifications.email import queue_email
from app.security.tokens import hash_token, new_token

VERIFY_TTL = timedelta(hours=48)
RESET_TTL = timedelta(hours=1)
INVITE_TTL = timedelta(days=7)
DEFAULT_ENVIRONMENTS = (("production", "production"), ("staging", "staging"), ("development", "development"))


def slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")[:48]
    return slug or "org"


def unique_slug(db: DbSession, model, base: str, **scope) -> str:
    slug, n = base, 1
    while db.scalar(select(func.count()).select_from(model).where(model.slug == slug, *[getattr(model, k) == v for k, v in scope.items()])):
        n += 1
        slug = f"{base}-{n}"
    return slug


def create_session(db: DbSession, user: User, request: Request | None) -> tuple[Session, str]:
    token = new_token()
    now = utcnow()
    session = Session(
        user_id=user.id,
        token_hash=hash_token(token),
        csrf_token=new_token(24),
        ip=request.client.host if request and request.client else None,
        user_agent=(request.headers.get("user-agent", "")[:255] if request else None),
        last_seen_at=now,
        expires_at=now + timedelta(hours=settings.session_ttl_hours),
    )
    db.add(session)
    user.last_login_at = now
    return session, token


def revoke_sessions(db: DbSession, user_id: uuid.UUID, *, except_id: uuid.UUID | None = None) -> int:
    stmt = update(Session).where(Session.user_id == user_id, Session.revoked_at.is_(None)).values(revoked_at=utcnow())
    if except_id:
        stmt = stmt.where(Session.id != except_id)
    return db.execute(stmt).rowcount


def issue_auth_token(db: DbSession, user: User, purpose: str, ttl: timedelta) -> str:
    # A new token supersedes outstanding ones of the same purpose.
    db.execute(
        update(AuthToken)
        .where(AuthToken.user_id == user.id, AuthToken.purpose == purpose, AuthToken.used_at.is_(None))
        .values(used_at=utcnow())
    )
    token = new_token()
    db.add(AuthToken(user_id=user.id, purpose=purpose, token_hash=hash_token(token), expires_at=utcnow() + ttl))
    return token


def consume_auth_token(db: DbSession, token: str, purpose: str) -> User:
    row = db.scalar(
        select(AuthToken)
        .where(AuthToken.token_hash == hash_token(token), AuthToken.purpose == purpose)
        .with_for_update()
    )
    if row is None or row.used_at is not None or row.expires_at <= utcnow():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "This link is invalid or has expired")
    row.used_at = utcnow()
    user = db.get(User, row.user_id)
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "This link is invalid or has expired")
    return user


def send_verification_email(db: DbSession, user: User) -> None:
    token = issue_auth_token(db, user, "verify_email", VERIFY_TTL)
    link = f"{settings.public_app_url}/verify-email?token={token}"
    queue_email(
        db,
        user.email,
        "Verify your SentinelAI email address",
        f"Hi {user.full_name},\n\nConfirm your email address to finish setting up SentinelAI:\n\n{link}\n\n"
        "This link expires in 48 hours. If you did not create an account, ignore this message.\n",
    )


def send_password_reset_email(db: DbSession, user: User) -> None:
    token = issue_auth_token(db, user, "reset_password", RESET_TTL)
    link = f"{settings.public_app_url}/reset-password?token={token}"
    queue_email(
        db,
        user.email,
        "Reset your SentinelAI password",
        f"Hi {user.full_name},\n\nUse this link to choose a new password:\n\n{link}\n\n"
        "This link expires in 1 hour and can be used once. If you did not request it, ignore this message.\n",
    )


def create_organization(db: DbSession, owner: User, name: str) -> Organization:
    org = Organization(name=name.strip(), slug=unique_slug(db, Organization, slugify(name)))
    db.add(org)
    db.flush()
    db.add(Membership(org_id=org.id, user_id=owner.id, role="owner"))
    db.add(Subscription(org_id=org.id, plan_key="free", status="active", updated_at=utcnow()))
    return org


def create_project(db: DbSession, org: Organization, name: str, description: str = "", *, is_demo: bool = False) -> Project:
    plan = effective_plan(db, org.id)
    count = db.scalar(
        select(func.count()).select_from(Project).where(Project.org_id == org.id, Project.archived_at.is_(None))
    )
    if plan.max_projects is not None and count >= plan.max_projects:
        raise HTTPException(
            status.HTTP_402_PAYMENT_REQUIRED,
            f"The {plan.name} plan allows {plan.max_projects} projects. Archive a project or upgrade the plan.",
        )
    project = Project(
        org_id=org.id,
        name=name.strip(),
        slug=unique_slug(db, Project, slugify(name), org_id=org.id),
        description=description,
        is_demo=is_demo,
    )
    db.add(project)
    db.flush()
    for env_name, kind in DEFAULT_ENVIRONMENTS:
        db.add(Environment(org_id=org.id, project_id=project.id, name=env_name, kind=kind))
    db.flush()
    return project
