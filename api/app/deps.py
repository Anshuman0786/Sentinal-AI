"""Request dependencies: authentication, CSRF, tenant context and role checks.

Tenant isolation rule: handlers never load a tenant-owned row by id alone. They
go through `OrgContext`, whose helpers always add `org_id == ctx.org.id`, so a
guessed id from another organization yields 404.
"""

import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated, TypeVar

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from app.cache import rate_limiter
from app.config import settings
from app.db import get_db
from app.models import ROLE_RANK, Environment, Membership, Organization, Project, Session, User, utcnow
from app.security.tokens import constant_time_equals, hash_token

SESSION_COOKIE = "sentinel_session"
CSRF_COOKIE = "sentinel_csrf"
CSRF_HEADER = "x-csrf-token"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

Db = Annotated[DbSession, Depends(get_db)]
T = TypeVar("T")


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def not_found(what: str = "Resource") -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, f"{what} not found")


@dataclass
class AuthContext:
    user: User
    session: Session


def authenticate(request: Request, db: Db) -> AuthContext:
    """Resolve the session from the cookie (browser) or bearer header (API client)."""
    header = request.headers.get("authorization", "")
    from_cookie = False
    if header.lower().startswith("bearer "):
        token = header[7:].strip()
    else:
        token = request.cookies.get(SESSION_COOKIE, "")
        from_cookie = True
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Authentication required")

    session = db.scalar(select(Session).where(Session.token_hash == hash_token(token)))
    now = utcnow()
    if (
        session is None
        or session.revoked_at is not None
        or session.expires_at <= now
        or session.last_seen_at < now - timedelta(minutes=settings.session_idle_minutes)
    ):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session is invalid or expired")
    user = db.get(User, session.user_id)
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session is invalid or expired")

    # Cookies are sent automatically by browsers, so unsafe methods need the CSRF token.
    if from_cookie and request.method not in SAFE_METHODS:
        supplied = request.headers.get(CSRF_HEADER, "")
        if not supplied or not constant_time_equals(supplied, session.csrf_token):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Missing or invalid CSRF token")

    allowed, retry = rate_limiter.hit(f"api:{user.id}", settings.api_rate_limit_per_minute, 60)
    if not allowed:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Rate limit exceeded", headers={"Retry-After": str(retry)})

    if session.last_seen_at < now - timedelta(seconds=60):
        session.last_seen_at = now
        db.commit()
    request.state.user_id = str(user.id)
    return AuthContext(user=user, session=session)


Auth = Annotated[AuthContext, Depends(authenticate)]


@dataclass
class OrgContext:
    """The authenticated user's membership in the organization named in the path."""

    db: DbSession
    user: User
    org: Organization
    role: str

    def require(self, minimum: str) -> None:
        if ROLE_RANK[self.role] < ROLE_RANK[minimum]:
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Requires the {minimum} role or higher")

    def get(self, model: type[T], obj_id: uuid.UUID, what: str = "Resource") -> T:
        """Load a tenant-owned row, 404 if it is missing or belongs to another organization."""
        obj = self.db.scalar(select(model).where(model.id == obj_id, model.org_id == self.org.id))
        if obj is None:
            raise not_found(what)
        return obj

    def project(self, project_id: uuid.UUID) -> Project:
        project = self.get(Project, project_id, "Project")
        if project.archived_at is not None:
            raise not_found("Project")
        return project

    def environment(self, env_id: uuid.UUID) -> Environment:
        return self.get(Environment, env_id, "Environment")


def org_context(org_id: uuid.UUID, auth: Auth, db: Db) -> OrgContext:
    row = db.execute(
        select(Membership, Organization)
        .join(Organization, Organization.id == Membership.org_id)
        .where(Membership.org_id == org_id, Membership.user_id == auth.user.id)
    ).first()
    if row is None:
        # Same response whether the organization exists or not.
        raise not_found("Organization")
    membership, org = row
    return OrgContext(db=db, user=auth.user, org=org, role=membership.role)


Org = Annotated[OrgContext, Depends(org_context)]


def require_role(minimum: str):
    def checker(ctx: Org) -> OrgContext:
        ctx.require(minimum)
        return ctx

    return checker


Viewer = Org
Developer = Annotated[OrgContext, Depends(require_role("developer"))]
Admin = Annotated[OrgContext, Depends(require_role("admin"))]
Owner = Annotated[OrgContext, Depends(require_role("owner"))]


def enforce_rate_limit(request: Request, bucket: str, limit: int, window_seconds: int, *, subject: str = "") -> None:
    allowed, retry = rate_limiter.hit(f"{bucket}:{client_ip(request)}:{subject}", limit, window_seconds)
    if not allowed:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "Too many attempts. Try again later.", headers={"Retry-After": str(retry)}
        )
