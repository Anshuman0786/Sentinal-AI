"""Account, session, verification, password reset and invitation-acceptance endpoints."""

import uuid
from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import select

from app import identity
from app.audit import audit
from app.billing.plans import effective_plan
from app.config import settings
from app.db import SessionLocal
from app.deps import CSRF_COOKIE, SESSION_COOKIE, Auth, Db, enforce_rate_limit
from app.models import Invitation, Membership, Organization, Session, User, utcnow
from app.notifications.email import flush_email_outbox
from app.security.passwords import hash_password, needs_rehash, password_problem, verify_password
from app.security.tokens import hash_token

router = APIRouter(prefix="/auth", tags=["auth"])


# ----------------------------------------------------------------- schemas
class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)
    full_name: str = Field(min_length=1, max_length=128)
    organization_name: str | None = Field(default=None, max_length=128)
    invitation_token: str | None = None
    issue_token: bool = False


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)
    issue_token: bool = False  # API clients: return a bearer token instead of setting cookies


class MembershipOut(BaseModel):
    org_id: uuid.UUID
    org_name: str
    org_slug: str
    role: str


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    email: str
    full_name: str
    email_verified: bool
    preferences: dict
    created_at: datetime


class SessionOut(BaseModel):
    user: UserOut
    memberships: list[MembershipOut]
    csrf_token: str
    token: str | None = None  # only when issue_token was requested
    expires_at: datetime


class TokenIn(BaseModel):
    token: str = Field(min_length=10, max_length=200)


class EmailIn(BaseModel):
    email: EmailStr


class ResetIn(TokenIn):
    password: str = Field(min_length=1, max_length=256)


class ChangePasswordIn(BaseModel):
    current_password: str
    new_password: str = Field(min_length=1, max_length=256)


class ProfileIn(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=128)
    preferences: dict | None = None


class SessionInfo(BaseModel):
    id: uuid.UUID
    ip: str | None
    user_agent: str | None
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    current: bool


# ----------------------------------------------------------------- helpers
def _user_out(user: User) -> UserOut:
    return UserOut(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        email_verified=user.email_verified_at is not None,
        preferences=user.preferences,
        created_at=user.created_at,
    )


def _memberships(db: Db, user: User) -> list[MembershipOut]:
    rows = db.execute(
        select(Membership, Organization)
        .join(Organization, Organization.id == Membership.org_id)
        .where(Membership.user_id == user.id)
        .order_by(Organization.created_at)
    ).all()
    return [MembershipOut(org_id=o.id, org_name=o.name, org_slug=o.slug, role=m.role) for m, o in rows]


def _set_cookies(response: Response, token: str, session: Session) -> None:
    max_age = settings.session_ttl_hours * 3600
    common = {"max_age": max_age, "secure": settings.cookies_secure, "samesite": "lax", "path": "/"}
    response.set_cookie(SESSION_COOKIE, token, httponly=True, **common)
    response.set_cookie(CSRF_COOKIE, session.csrf_token, httponly=False, **common)


def _session_response(db: Db, response: Response, user: User, session: Session, token: str, issue_token: bool) -> SessionOut:
    if not issue_token:
        _set_cookies(response, token, session)
    return SessionOut(
        user=_user_out(user),
        memberships=_memberships(db, user),
        csrf_token=session.csrf_token,
        token=token if issue_token else None,
        expires_at=session.expires_at,
    )


def _deliver_mail() -> None:
    """Best-effort immediate send; the pipeline worker retries anything left in the outbox."""
    with SessionLocal() as db:
        flush_email_outbox(db)


def _pending_invitation(db: Db, token: str) -> Invitation:
    inv = db.scalar(select(Invitation).where(Invitation.token_hash == hash_token(token)).with_for_update())
    if inv is None or inv.accepted_at or inv.revoked_at or inv.expires_at <= utcnow():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "This invitation is invalid or has expired")
    return inv


def _accept_invitation(db: Db, inv: Invitation, user: User, request: Request) -> None:
    if user.email.lower() != inv.email.lower():
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This invitation was sent to a different email address")
    existing = db.scalar(select(Membership).where(Membership.org_id == inv.org_id, Membership.user_id == user.id))
    if existing is None:
        plan = effective_plan(db, inv.org_id)
        count = len(db.scalars(select(Membership.id).where(Membership.org_id == inv.org_id)).all())
        if plan.max_members is not None and count >= plan.max_members:
            raise HTTPException(status.HTTP_402_PAYMENT_REQUIRED, "This organization has reached its member limit")
        db.add(Membership(org_id=inv.org_id, user_id=user.id, role=inv.role))
    inv.accepted_at = utcnow()
    # Receiving the invitation proves control of the mailbox.
    user.email_verified_at = user.email_verified_at or utcnow()
    audit(db, "invitation.accepted", request=request, user_id=user.id, org_id=inv.org_id, target_type="invitation", target_id=inv.id)


# --------------------------------------------------------------- endpoints
@router.post("/register", response_model=SessionOut, status_code=status.HTTP_201_CREATED)
def register(body: RegisterIn, request: Request, response: Response, background: BackgroundTasks, db: Db):
    if not settings.registration_enabled and not body.invitation_token:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Registration is disabled")
    enforce_rate_limit(request, "register", 20, 3600)
    problem = password_problem(body.password, email=body.email)
    if problem:
        raise HTTPException(422, problem)
    if db.scalar(select(User.id).where(User.email == body.email)):
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this email already exists")

    user = User(email=body.email.lower(), password_hash=hash_password(body.password), full_name=body.full_name.strip())
    db.add(user)
    db.flush()
    if body.invitation_token:
        _accept_invitation(db, _pending_invitation(db, body.invitation_token), user, request)
    else:
        org_name = (body.organization_name or "").strip() or f"{user.full_name}'s organization"
        org = identity.create_organization(db, user, org_name)
        audit(db, "organization.created", request=request, user_id=user.id, org_id=org.id, target_type="organization", target_id=org.id)
    if user.email_verified_at is None:
        identity.send_verification_email(db, user)
    session, token = identity.create_session(db, user, request)
    audit(db, "user.registered", request=request, user_id=user.id, target_type="user", target_id=user.id)
    db.commit()
    background.add_task(_deliver_mail)
    return _session_response(db, response, user, session, token, body.issue_token)


@router.post("/login", response_model=SessionOut)
def login(body: LoginIn, request: Request, response: Response, db: Db):
    enforce_rate_limit(request, "login", settings.login_rate_limit, 300, subject=body.email.lower())
    user = db.scalar(select(User).where(User.email == body.email))
    valid = verify_password(body.password, user.password_hash if user else None)
    if not valid or user is None or not user.is_active:
        audit(db, "login.failed", request=request, user_id=user.id if user else None, data={"email": body.email.lower()})
        db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")
    if settings.email_verification_required and user.email_verified_at is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Verify your email address before signing in")
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(body.password)
    session, token = identity.create_session(db, user, request)
    audit(db, "login.succeeded", request=request, user_id=user.id, target_type="session", target_id=session.id)
    db.commit()
    return _session_response(db, response, user, session, token, body.issue_token)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(auth: Auth, request: Request, response: Response, db: Db):
    auth.session.revoked_at = utcnow()
    audit(db, "logout", request=request, user_id=auth.user.id, target_type="session", target_id=auth.session.id)
    db.commit()
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")


@router.get("/me", response_model=SessionOut)
def me(auth: Auth, db: Db):
    return SessionOut(
        user=_user_out(auth.user),
        memberships=_memberships(db, auth.user),
        csrf_token=auth.session.csrf_token,
        expires_at=auth.session.expires_at,
    )


@router.patch("/me", response_model=UserOut)
def update_profile(body: ProfileIn, auth: Auth, db: Db):
    if body.full_name is not None:
        auth.user.full_name = body.full_name.strip()
    if body.preferences is not None:
        allowed = {"in_app_min_severity", "email_incidents", "email_min_severity", "default_time_range"}
        auth.user.preferences = {**auth.user.preferences, **{k: v for k, v in body.preferences.items() if k in allowed}}
    db.commit()
    return _user_out(auth.user)


@router.post("/verify-email", status_code=status.HTTP_204_NO_CONTENT)
def verify_email(body: TokenIn, request: Request, db: Db):
    enforce_rate_limit(request, "verify", 30, 3600)
    user = identity.consume_auth_token(db, body.token, "verify_email")
    user.email_verified_at = user.email_verified_at or utcnow()
    audit(db, "email.verified", request=request, user_id=user.id)
    db.commit()


@router.post("/resend-verification", status_code=status.HTTP_204_NO_CONTENT)
def resend_verification(auth: Auth, request: Request, background: BackgroundTasks, db: Db):
    enforce_rate_limit(request, "resend-verify", 5, 3600, subject=str(auth.user.id))
    if auth.user.email_verified_at is None:
        identity.send_verification_email(db, auth.user)
        db.commit()
        background.add_task(_deliver_mail)


@router.post("/forgot-password", status_code=status.HTTP_204_NO_CONTENT)
def forgot_password(body: EmailIn, request: Request, background: BackgroundTasks, db: Db):
    """Always 204, whether or not the address has an account."""
    enforce_rate_limit(request, "forgot", 5, 3600, subject=body.email.lower())
    user = db.scalar(select(User).where(User.email == body.email, User.is_active))
    if user:
        identity.send_password_reset_email(db, user)
        audit(db, "password.reset_requested", request=request, user_id=user.id)
        db.commit()
        background.add_task(_deliver_mail)


@router.post("/reset-password", status_code=status.HTTP_204_NO_CONTENT)
def reset_password(body: ResetIn, request: Request, db: Db):
    enforce_rate_limit(request, "reset", 20, 3600)
    user = identity.consume_auth_token(db, body.token, "reset_password")
    problem = password_problem(body.password, email=user.email)
    if problem:
        db.rollback()  # leave the token usable for another attempt
        raise HTTPException(422, problem)
    user.password_hash = hash_password(body.password)
    user.email_verified_at = user.email_verified_at or utcnow()
    identity.revoke_sessions(db, user.id)
    audit(db, "password.reset", request=request, user_id=user.id)
    db.commit()


@router.post("/change-password", status_code=status.HTTP_204_NO_CONTENT)
def change_password(body: ChangePasswordIn, auth: Auth, request: Request, db: Db):
    enforce_rate_limit(request, "change-password", 10, 3600, subject=str(auth.user.id))
    if not verify_password(body.current_password, auth.user.password_hash):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Current password is incorrect")
    problem = password_problem(body.new_password, email=auth.user.email)
    if problem:
        raise HTTPException(422, problem)
    auth.user.password_hash = hash_password(body.new_password)
    identity.revoke_sessions(db, auth.user.id, except_id=auth.session.id)
    audit(db, "password.changed", request=request, user_id=auth.user.id)
    db.commit()


@router.get("/sessions", response_model=list[SessionInfo])
def list_sessions(auth: Auth, db: Db):
    rows = db.scalars(
        select(Session)
        .where(Session.user_id == auth.user.id, Session.revoked_at.is_(None), Session.expires_at > utcnow())
        .order_by(Session.last_seen_at.desc())
    ).all()
    return [
        SessionInfo(
            id=s.id, ip=s.ip, user_agent=s.user_agent, created_at=s.created_at,
            last_seen_at=s.last_seen_at, expires_at=s.expires_at, current=s.id == auth.session.id,
        )
        for s in rows
    ]


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_session(session_id: uuid.UUID, auth: Auth, request: Request, db: Db):
    session = db.scalar(select(Session).where(Session.id == session_id, Session.user_id == auth.user.id))
    if session is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Session not found")
    session.revoked_at = session.revoked_at or utcnow()
    audit(db, "session.revoked", request=request, user_id=auth.user.id, target_type="session", target_id=session.id)
    db.commit()


@router.post("/sessions/revoke-others", status_code=status.HTTP_204_NO_CONTENT)
def revoke_other_sessions(auth: Auth, request: Request, db: Db):
    count = identity.revoke_sessions(db, auth.user.id, except_id=auth.session.id)
    audit(db, "session.revoked_others", request=request, user_id=auth.user.id, data={"count": count})
    db.commit()


class InvitationPreview(BaseModel):
    organization_name: str
    email: str
    role: str
    account_exists: bool


@router.get("/invitations/{token}", response_model=InvitationPreview)
def preview_invitation(token: str, request: Request, db: Db):
    enforce_rate_limit(request, "invite-preview", 60, 3600)
    inv = db.scalar(select(Invitation).where(Invitation.token_hash == hash_token(token)))
    if inv is None or inv.accepted_at or inv.revoked_at or inv.expires_at <= utcnow():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This invitation is invalid or has expired")
    return InvitationPreview(
        organization_name=inv.organization.name,
        email=inv.email,
        role=inv.role,
        account_exists=db.scalar(select(User.id).where(User.email == inv.email)) is not None,
    )


@router.post("/invitations/accept", response_model=list[MembershipOut])
def accept_invitation(body: TokenIn, auth: Auth, request: Request, db: Db):
    _accept_invitation(db, _pending_invitation(db, body.token), auth.user, request)
    db.commit()
    return _memberships(db, auth.user)
