"""Projects, environments, ingestion keys and onboarding status."""

import uuid
from datetime import datetime, timedelta

import redis
from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app import identity
from app.audit import audit
from app.cache import get_redis
from app.config import settings
from app.deps import Admin, Developer, Org
from app.models import ENVIRONMENT_KINDS, ApiKey, Environment, EnvironmentState, Project, Service, utcnow
from app.security.tokens import new_api_key

router = APIRouter(prefix="/orgs/{org_id}/projects", tags=["projects"])


class EnvironmentOut(BaseModel):
    id: uuid.UUID
    name: str
    kind: str
    first_event_at: datetime | None = None
    last_event_at: datetime | None = None
    connected: bool = False


class ProjectIn(BaseModel):
    name: str = Field(min_length=2, max_length=128)
    description: str = Field(default="", max_length=2000)
    is_demo: bool = Field(default=False, description="Marks the bundled demo system; required for fault-injection labels")


class ProjectPatch(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=128)
    description: str | None = Field(default=None, max_length=2000)
    settings: dict | None = None


class ProjectOut(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    description: str
    settings: dict
    is_demo: bool
    created_at: datetime
    environments: list[EnvironmentOut]


class EnvironmentIn(BaseModel):
    name: str = Field(min_length=2, max_length=64, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]*$")
    kind: str = Field(default="development")


class KeyIn(BaseModel):
    name: str = Field(min_length=1, max_length=96)
    env_id: uuid.UUID
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)


class KeyOut(BaseModel):
    id: uuid.UUID
    name: str
    prefix: str
    env_id: uuid.UUID
    env_name: str
    created_at: datetime
    last_used_at: datetime | None
    expires_at: datetime | None
    revoked_at: datetime | None
    key: str | None = None  # plaintext, present only in the create/rotate response


class OnboardingOut(BaseModel):
    ingest_http_url: str
    ingest_grpc_endpoint: str
    auth_header: str
    environments: list[EnvironmentOut]
    services_seen: int
    active_keys: int


ALLOWED_SETTINGS = {"sensitivity": (0.25, 4.0), "cooldown_buckets": (0, 240), "auto_resolve": (0, 1), "auto_resolve_seconds": (60, 86400)}


def _env_out(env: Environment, state: EnvironmentState | None) -> EnvironmentOut:
    last = state.last_event_at if state else None
    return EnvironmentOut(
        id=env.id, name=env.name, kind=env.kind,
        first_event_at=state.first_event_at if state else None,
        last_event_at=last,
        connected=bool(last and last > utcnow() - timedelta(minutes=5)),
    )


def _project_out(ctx, project: Project) -> ProjectOut:
    states = {
        s.env_id: s for s in ctx.db.scalars(select(EnvironmentState).where(EnvironmentState.project_id == project.id))
    }
    return ProjectOut(
        id=project.id, name=project.name, slug=project.slug, description=project.description,
        settings=project.settings, is_demo=project.is_demo, created_at=project.created_at,
        environments=[_env_out(e, states.get(e.id)) for e in project.environments],
    )


@router.get("", response_model=list[ProjectOut])
def list_projects(ctx: Org):
    projects = ctx.db.scalars(
        select(Project).where(Project.org_id == ctx.org.id, Project.archived_at.is_(None)).order_by(Project.created_at)
    ).all()
    return [_project_out(ctx, p) for p in projects]


@router.post("", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
def create_project(body: ProjectIn, ctx: Developer, request: Request):
    if body.is_demo and not settings.allow_fault_injection:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Demo projects are disabled on this deployment (ALLOW_FAULT_INJECTION=false)")
    project = identity.create_project(ctx.db, ctx.org, body.name, body.description, is_demo=body.is_demo)
    audit(ctx.db, "project.created", request=request, user_id=ctx.user.id, org_id=ctx.org.id, target_type="project", target_id=project.id, data={"name": project.name})
    ctx.db.commit()
    return _project_out(ctx, project)


@router.get("/{project_id}", response_model=ProjectOut)
def get_project(project_id: uuid.UUID, ctx: Org):
    return _project_out(ctx, ctx.project(project_id))


@router.patch("/{project_id}", response_model=ProjectOut)
def update_project(project_id: uuid.UUID, body: ProjectPatch, ctx: Developer, request: Request):
    project = ctx.project(project_id)
    if body.name is not None:
        project.name = body.name.strip()
    if body.description is not None:
        project.description = body.description
    if body.settings is not None:
        clean = dict(project.settings)
        for key, value in body.settings.items():
            if key not in ALLOWED_SETTINGS or not isinstance(value, (int, float, bool)):
                raise HTTPException(422, f"Unknown or invalid setting: {key}")
            low, high = ALLOWED_SETTINGS[key]
            if not low <= float(value) <= high:
                raise HTTPException(422, f"{key} must be between {low} and {high}")
            clean[key] = value
        project.settings = clean
    audit(ctx.db, "project.updated", request=request, user_id=ctx.user.id, org_id=ctx.org.id, target_type="project", target_id=project.id)
    ctx.db.commit()
    return _project_out(ctx, project)


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def archive_project(project_id: uuid.UUID, ctx: Admin, request: Request):
    """Archives the project and revokes its keys. Stored telemetry ages out through retention."""
    project = ctx.project(project_id)
    project.archived_at = utcnow()
    for key in ctx.db.scalars(select(ApiKey).where(ApiKey.project_id == project.id, ApiKey.revoked_at.is_(None))):
        _revoke(key)
    audit(ctx.db, "project.archived", request=request, user_id=ctx.user.id, org_id=ctx.org.id, target_type="project", target_id=project.id)
    ctx.db.commit()


# ------------------------------------------------------------- environments
@router.post("/{project_id}/environments", response_model=EnvironmentOut, status_code=status.HTTP_201_CREATED)
def create_environment(project_id: uuid.UUID, body: EnvironmentIn, ctx: Developer, request: Request):
    project = ctx.project(project_id)
    if body.kind not in ENVIRONMENT_KINDS or body.kind == "demo":
        raise HTTPException(422, "kind must be development, staging or production")
    if any(e.name.lower() == body.name.lower() for e in project.environments):
        raise HTTPException(status.HTTP_409_CONFLICT, "An environment with this name already exists")
    if len(project.environments) >= 10:
        raise HTTPException(status.HTTP_409_CONFLICT, "A project can have at most 10 environments")
    env = Environment(org_id=ctx.org.id, project_id=project.id, name=body.name, kind=body.kind)
    ctx.db.add(env)
    audit(ctx.db, "environment.created", request=request, user_id=ctx.user.id, org_id=ctx.org.id, target_type="environment", target_id=env.id)
    ctx.db.commit()
    return _env_out(env, None)


# --------------------------------------------------------------------- keys
def _invalidate_cache(key: ApiKey) -> None:
    """Drop the gateway's cached lookup so a change applies now rather than after the cache TTL."""
    try:
        get_redis().delete(f"ingest:key:{key.key_hash}")
    except redis.RedisError:
        pass  # best-effort: the cache TTL bounds staleness


def _revoke(key: ApiKey) -> None:
    key.revoked_at = key.revoked_at or utcnow()
    _invalidate_cache(key)


def _key_out(key: ApiKey, env_name: str, plaintext: str | None = None) -> KeyOut:
    return KeyOut(
        id=key.id, name=key.name, prefix=key.prefix, env_id=key.env_id, env_name=env_name,
        created_at=key.created_at, last_used_at=key.last_used_at, expires_at=key.expires_at,
        revoked_at=key.revoked_at, key=plaintext,
    )


def _project_env(ctx, project: Project, env_id: uuid.UUID) -> Environment:
    env = next((e for e in project.environments if e.id == env_id), None)
    if env is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Environment not found")
    return env


@router.get("/{project_id}/keys", response_model=list[KeyOut])
def list_keys(project_id: uuid.UUID, ctx: Developer):
    project = ctx.project(project_id)
    names = {e.id: e.name for e in project.environments}
    keys = ctx.db.scalars(select(ApiKey).where(ApiKey.project_id == project.id, ApiKey.org_id == ctx.org.id).order_by(ApiKey.created_at.desc())).all()
    return [_key_out(k, names.get(k.env_id, "?")) for k in keys]


@router.post("/{project_id}/keys", response_model=KeyOut, status_code=status.HTTP_201_CREATED)
def create_key(project_id: uuid.UUID, body: KeyIn, ctx: Developer, request: Request):
    project = ctx.project(project_id)
    env = _project_env(ctx, project, body.env_id)
    active = ctx.db.scalar(select(func.count()).select_from(ApiKey).where(ApiKey.project_id == project.id, ApiKey.revoked_at.is_(None)))
    if active >= 50:
        raise HTTPException(status.HTTP_409_CONFLICT, "A project can have at most 50 active keys")
    plaintext, prefix, key_hash = new_api_key()
    key = ApiKey(
        org_id=ctx.org.id, project_id=project.id, env_id=env.id, name=body.name.strip(), prefix=prefix,
        key_hash=key_hash, created_by=ctx.user.id,
        expires_at=utcnow() + timedelta(days=body.expires_in_days) if body.expires_in_days else None,
    )
    ctx.db.add(key)
    ctx.db.flush()
    audit(ctx.db, "api_key.created", request=request, user_id=ctx.user.id, org_id=ctx.org.id, target_type="api_key", target_id=key.id, data={"prefix": prefix, "environment": env.name})
    ctx.db.commit()
    return _key_out(key, env.name, plaintext)


@router.post("/{project_id}/keys/{key_id}/rotate", response_model=KeyOut, status_code=status.HTTP_201_CREATED)
def rotate_key(project_id: uuid.UUID, key_id: uuid.UUID, ctx: Developer, request: Request, grace_hours: int = 24):
    """Issue a replacement key. The old key keeps working for `grace_hours` (0 = revoke now)."""
    project = ctx.project(project_id)
    old = ctx.get(ApiKey, key_id, "API key")
    if old.project_id != project.id or old.revoked_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "API key not found")
    env = _project_env(ctx, project, old.env_id)
    grace_hours = max(0, min(grace_hours, 24 * 30))
    plaintext, prefix, key_hash = new_api_key()
    new = ApiKey(
        org_id=ctx.org.id, project_id=project.id, env_id=old.env_id, name=old.name, prefix=prefix,
        key_hash=key_hash, created_by=ctx.user.id, rotated_from_id=old.id,
    )
    ctx.db.add(new)
    if grace_hours == 0:
        _revoke(old)
    else:
        old.expires_at = min(old.expires_at or utcnow() + timedelta(days=36500), utcnow() + timedelta(hours=grace_hours))
        _invalidate_cache(old)
    ctx.db.flush()
    audit(ctx.db, "api_key.rotated", request=request, user_id=ctx.user.id, org_id=ctx.org.id, target_type="api_key", target_id=new.id, data={"replaces": str(old.id), "grace_hours": grace_hours})
    ctx.db.commit()
    return _key_out(new, env.name, plaintext)


@router.delete("/{project_id}/keys/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_key(project_id: uuid.UUID, key_id: uuid.UUID, ctx: Developer, request: Request):
    project = ctx.project(project_id)
    key = ctx.get(ApiKey, key_id, "API key")
    if key.project_id != project.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "API key not found")
    _revoke(key)
    audit(ctx.db, "api_key.revoked", request=request, user_id=ctx.user.id, org_id=ctx.org.id, target_type="api_key", target_id=key.id)
    ctx.db.commit()


# --------------------------------------------------------------- onboarding
@router.get("/{project_id}/onboarding", response_model=OnboardingOut)
def onboarding(project_id: uuid.UUID, ctx: Org):
    """Endpoint details and live connection status for the integration screen."""
    project = ctx.project(project_id)
    out = _project_out(ctx, project)
    return OnboardingOut(
        ingest_http_url=settings.public_ingest_url,
        ingest_grpc_endpoint=settings.public_ingest_grpc,
        auth_header="x-sentinel-key: <INGEST_KEY>",
        environments=out.environments,
        services_seen=ctx.db.scalar(select(func.count()).select_from(Service).where(Service.project_id == project.id)),
        active_keys=ctx.db.scalar(select(func.count()).select_from(ApiKey).where(ApiKey.project_id == project.id, ApiKey.revoked_at.is_(None))),
    )
