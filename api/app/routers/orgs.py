"""Organizations, members, invitations and audit log."""

import uuid
from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select

from app import identity
from app.audit import audit
from app.billing.plans import effective_plan
from app.config import settings
from app.deps import Admin, Auth, Db, Org, Owner, enforce_rate_limit
from app.models import ROLE_RANK, ROLES, AuditLog, Invitation, Membership, Organization, User, utcnow
from app.notifications.email import queue_email
from app.routers.auth import _deliver_mail
from app.security.tokens import hash_token, new_token

router = APIRouter(prefix="/orgs", tags=["organizations"])
ASSIGNABLE_ROLES = tuple(r for r in ROLES if r != "owner")


class OrgIn(BaseModel):
    name: str = Field(min_length=2, max_length=128)


class OrgOut(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    role: str
    created_at: datetime


class MemberOut(BaseModel):
    user_id: uuid.UUID
    email: str
    full_name: str
    role: str
    joined_at: datetime


class RoleIn(BaseModel):
    role: str = Field(pattern="^(owner|admin|developer|viewer)$")


class InviteIn(BaseModel):
    email: EmailStr
    role: str = Field(default="developer", pattern="^(admin|developer|viewer)$")


class InviteOut(BaseModel):
    id: uuid.UUID
    email: str
    role: str
    expires_at: datetime
    created_at: datetime
    # Returned once at creation so an admin can share the link when email is not configured.
    accept_url: str | None = None


class AuditOut(BaseModel):
    id: uuid.UUID
    action: str
    user_email: str | None
    target_type: str | None
    target_id: str | None
    ip: str | None
    data: dict
    created_at: datetime


class Page(BaseModel):
    total: int
    limit: int
    offset: int


class AuditPage(Page):
    items: list[AuditOut]


def _org_out(org: Organization, role: str) -> OrgOut:
    return OrgOut(id=org.id, name=org.name, slug=org.slug, role=role, created_at=org.created_at)


@router.get("", response_model=list[OrgOut])
def list_orgs(auth: Auth, db: Db):
    rows = db.execute(
        select(Organization, Membership.role)
        .join(Membership, Membership.org_id == Organization.id)
        .where(Membership.user_id == auth.user.id)
        .order_by(Organization.created_at)
    ).all()
    return [_org_out(org, role) for org, role in rows]


@router.post("", response_model=OrgOut, status_code=status.HTTP_201_CREATED)
def create_org(body: OrgIn, auth: Auth, request: Request, db: Db):
    enforce_rate_limit(request, "org-create", 10, 3600, subject=str(auth.user.id))
    org = identity.create_organization(db, auth.user, body.name)
    audit(db, "organization.created", request=request, user_id=auth.user.id, org_id=org.id, target_type="organization", target_id=org.id)
    db.commit()
    return _org_out(org, "owner")


@router.get("/{org_id}", response_model=OrgOut)
def get_org(ctx: Org):
    return _org_out(ctx.org, ctx.role)


@router.patch("/{org_id}", response_model=OrgOut)
def update_org(body: OrgIn, ctx: Admin, request: Request):
    ctx.org.name = body.name.strip()
    audit(ctx.db, "organization.updated", request=request, user_id=ctx.user.id, org_id=ctx.org.id, data={"name": ctx.org.name})
    ctx.db.commit()
    return _org_out(ctx.org, ctx.role)


@router.delete("/{org_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_org(ctx: Owner, confirm: str = Query(description="Must equal the organization slug")):
    """Permanently deletes the organization and all of its data."""
    if confirm != ctx.org.slug:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Confirmation does not match the organization slug")
    ctx.db.delete(ctx.org)
    ctx.db.commit()


# ------------------------------------------------------------------ members
@router.get("/{org_id}/members", response_model=list[MemberOut])
def list_members(ctx: Org):
    rows = ctx.db.execute(
        select(Membership, User).join(User, User.id == Membership.user_id)
        .where(Membership.org_id == ctx.org.id).order_by(Membership.created_at)
    ).all()
    return [MemberOut(user_id=u.id, email=u.email, full_name=u.full_name, role=m.role, joined_at=m.created_at) for m, u in rows]


def _membership(ctx, user_id: uuid.UUID) -> Membership:
    membership = ctx.db.scalar(select(Membership).where(Membership.org_id == ctx.org.id, Membership.user_id == user_id))
    if membership is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found")
    return membership


def _owner_count(ctx) -> int:
    return ctx.db.scalar(select(func.count()).select_from(Membership).where(Membership.org_id == ctx.org.id, Membership.role == "owner"))


@router.patch("/{org_id}/members/{user_id}", response_model=MemberOut)
def change_role(user_id: uuid.UUID, body: RoleIn, ctx: Admin, request: Request):
    membership = _membership(ctx, user_id)
    # Only owners may grant or remove ownership, and nobody may outrank themselves.
    if (body.role == "owner" or membership.role == "owner") and ctx.role != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only an owner can change ownership")
    if ROLE_RANK[body.role] > ROLE_RANK[ctx.role]:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You cannot grant a role higher than your own")
    if membership.role == "owner" and body.role != "owner" and _owner_count(ctx) <= 1:
        raise HTTPException(status.HTTP_409_CONFLICT, "An organization must keep at least one owner")
    old, membership.role = membership.role, body.role
    audit(ctx.db, "member.role_changed", request=request, user_id=ctx.user.id, org_id=ctx.org.id, target_type="user", target_id=user_id, data={"from": old, "to": body.role})
    ctx.db.commit()
    user = ctx.db.get(User, user_id)
    return MemberOut(user_id=user.id, email=user.email, full_name=user.full_name, role=membership.role, joined_at=membership.created_at)


@router.delete("/{org_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_member(user_id: uuid.UUID, ctx: Org, request: Request):
    """Admins remove others; any member may remove themselves (leave)."""
    if user_id != ctx.user.id:
        ctx.require("admin")
    membership = _membership(ctx, user_id)
    if membership.role == "owner":
        if ctx.role != "owner":
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Only an owner can remove an owner")
        if _owner_count(ctx) <= 1:
            raise HTTPException(status.HTTP_409_CONFLICT, "An organization must keep at least one owner")
    ctx.db.delete(membership)
    audit(ctx.db, "member.removed", request=request, user_id=ctx.user.id, org_id=ctx.org.id, target_type="user", target_id=user_id)
    ctx.db.commit()


# -------------------------------------------------------------- invitations
@router.get("/{org_id}/invitations", response_model=list[InviteOut])
def list_invitations(ctx: Admin):
    rows = ctx.db.scalars(
        select(Invitation).where(
            Invitation.org_id == ctx.org.id, Invitation.accepted_at.is_(None),
            Invitation.revoked_at.is_(None), Invitation.expires_at > utcnow(),
        ).order_by(Invitation.created_at.desc())
    ).all()
    return [InviteOut(id=i.id, email=i.email, role=i.role, expires_at=i.expires_at, created_at=i.created_at) for i in rows]


@router.post("/{org_id}/invitations", response_model=InviteOut, status_code=status.HTTP_201_CREATED)
def invite(body: InviteIn, ctx: Admin, request: Request, background: BackgroundTasks):
    enforce_rate_limit(request, "invite", 50, 3600, subject=str(ctx.org.id))
    db = ctx.db
    already = db.scalar(
        select(Membership.id).join(User, User.id == Membership.user_id)
        .where(Membership.org_id == ctx.org.id, User.email == body.email)
    )
    if already:
        raise HTTPException(status.HTTP_409_CONFLICT, "This person is already a member")
    plan = effective_plan(db, ctx.org.id)
    members = db.scalar(select(func.count()).select_from(Membership).where(Membership.org_id == ctx.org.id))
    pending = db.scalar(
        select(func.count()).select_from(Invitation).where(
            Invitation.org_id == ctx.org.id, Invitation.accepted_at.is_(None),
            Invitation.revoked_at.is_(None), Invitation.expires_at > utcnow(), Invitation.email != body.email,
        )
    )
    if plan.max_members is not None and members + pending >= plan.max_members:
        raise HTTPException(status.HTTP_402_PAYMENT_REQUIRED, f"The {plan.name} plan allows {plan.max_members} members")
    # Re-inviting replaces any outstanding invitation for the same address.
    for old in db.scalars(select(Invitation).where(Invitation.org_id == ctx.org.id, Invitation.email == body.email, Invitation.accepted_at.is_(None), Invitation.revoked_at.is_(None))):
        old.revoked_at = utcnow()
    token = new_token()
    inv = Invitation(
        org_id=ctx.org.id, email=body.email.lower(), role=body.role, token_hash=hash_token(token),
        invited_by=ctx.user.id, expires_at=utcnow() + identity.INVITE_TTL,
    )
    db.add(inv)
    db.flush()
    url = f"{settings.public_app_url}/accept-invite?token={token}"
    queue_email(
        db, inv.email, f"You have been invited to {ctx.org.name} on SentinelAI",
        f"{ctx.user.full_name} invited you to join {ctx.org.name} on SentinelAI as {inv.role}.\n\n"
        f"Accept the invitation:\n\n{url}\n\nThis link expires in 7 days.\n",
    )
    audit(db, "invitation.created", request=request, user_id=ctx.user.id, org_id=ctx.org.id, target_type="invitation", target_id=inv.id, data={"email": inv.email, "role": inv.role})
    db.commit()
    background.add_task(_deliver_mail)
    return InviteOut(id=inv.id, email=inv.email, role=inv.role, expires_at=inv.expires_at, created_at=inv.created_at, accept_url=url)


@router.delete("/{org_id}/invitations/{invitation_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_invitation(invitation_id: uuid.UUID, ctx: Admin, request: Request):
    inv = ctx.get(Invitation, invitation_id, "Invitation")
    inv.revoked_at = inv.revoked_at or utcnow()
    audit(ctx.db, "invitation.revoked", request=request, user_id=ctx.user.id, org_id=ctx.org.id, target_type="invitation", target_id=inv.id)
    ctx.db.commit()


# ---------------------------------------------------------------- audit log
@router.get("/{org_id}/audit-logs", response_model=AuditPage)
def audit_logs(ctx: Admin, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), action: str | None = None):
    where = [AuditLog.org_id == ctx.org.id]
    if action:
        where.append(AuditLog.action.startswith(action))
    total = ctx.db.scalar(select(func.count()).select_from(AuditLog).where(*where))
    rows = ctx.db.execute(
        select(AuditLog, User.email).outerjoin(User, User.id == AuditLog.user_id)
        .where(*where).order_by(AuditLog.created_at.desc()).limit(limit).offset(offset)
    ).all()
    items = [
        AuditOut(id=a.id, action=a.action, user_email=email, target_type=a.target_type, target_id=a.target_id, ip=a.ip, data=a.data, created_at=a.created_at)
        for a, email in rows
    ]
    return AuditPage(total=total, limit=limit, offset=offset, items=items)
