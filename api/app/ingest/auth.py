"""Ingestion key resolution, rate limiting and quota accounting for the gateway.

Lookups are cached in-process (a few seconds) and in Redis (tens of seconds) so
the hot path does not touch PostgreSQL. Revoking or rotating a key deletes the
Redis entry; the in-process copy bounds staleness to LOCAL_TTL seconds.
"""

import asyncio
import json
import logging
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

import redis.asyncio as aioredis
from redis.exceptions import RedisError
from sqlalchemy import select, update

from app.billing.plans import effective_plan
from app.config import settings
from app.db import SessionLocal
from app.models import ApiKey, Project, utcnow
from app.security.tokens import API_KEY_PREFIX, hash_token

logger = logging.getLogger(__name__)
LOCAL_TTL = 5.0
NEGATIVE_TTL = 10


@dataclass(frozen=True)
class KeyInfo:
    key_id: str
    org_id: str
    project_id: str
    env_id: str
    rate_per_second: int
    monthly_events: int | None
    max_series: int


class IngestDenied(Exception):
    def __init__(self, status: int, message: str, reason: str, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.status, self.message, self.reason, self.retry_after = status, message, reason, retry_after


def _lookup(key_hash: str) -> KeyInfo | None:
    with SessionLocal() as db:
        row = db.execute(
            select(ApiKey, Project.archived_at).join(Project, Project.id == ApiKey.project_id).where(ApiKey.key_hash == key_hash)
        ).first()
        if row is None:
            return None
        key, archived_at = row
        now = utcnow()
        if key.revoked_at or archived_at or (key.expires_at and key.expires_at <= now):
            return None
        plan = effective_plan(db, key.org_id)
        return KeyInfo(
            key_id=str(key.id), org_id=str(key.org_id), project_id=str(key.project_id), env_id=str(key.env_id),
            rate_per_second=min(plan.ingest_requests_per_second, settings.ingest_rate_limit_per_second * 10),
            monthly_events=plan.monthly_events, max_series=plan.max_series_per_env,
        )


def _touch(key_id: str) -> None:
    with SessionLocal() as db:
        db.execute(update(ApiKey).where(ApiKey.id == key_id).values(last_used_at=utcnow()))
        db.commit()


class KeyAuthenticator:
    def __init__(self) -> None:
        self.redis = aioredis.Redis.from_url(settings.redis_url, decode_responses=True, socket_timeout=0.5, socket_connect_timeout=0.5)
        self._local: dict[str, tuple[float, KeyInfo | None]] = {}

    @staticmethod
    def extract(authorization: str | None, sentinel_key: str | None) -> str:
        if sentinel_key:
            return sentinel_key.strip()
        if authorization and authorization.lower().startswith("bearer "):
            return authorization[7:].strip()
        return ""

    async def resolve(self, raw_key: str) -> KeyInfo:
        if not raw_key or not raw_key.startswith(API_KEY_PREFIX) or len(raw_key) > 128:
            raise IngestDenied(401, "Missing or malformed ingestion key", "unauthenticated")
        key_hash = hash_token(raw_key)
        now = time.monotonic()
        cached = self._local.get(key_hash)
        if cached and cached[0] > now:
            info = cached[1]
        else:
            info = await self._resolve_uncached(key_hash)
            if len(self._local) > 20_000:
                self._local.clear()
            self._local[key_hash] = (now + LOCAL_TTL, info)
        if info is None:
            raise IngestDenied(401, "Invalid, expired or revoked ingestion key", "unauthenticated")
        return info

    async def _resolve_uncached(self, key_hash: str) -> KeyInfo | None:
        cache_key = f"ingest:key:{key_hash}"
        try:
            raw = await self.redis.get(cache_key)
            if raw is not None:
                return KeyInfo(**json.loads(raw)) if raw != "-" else None
        except RedisError:
            pass  # fall through to the database
        info = await asyncio.to_thread(_lookup, key_hash)
        try:
            if info is None:
                await self.redis.set(cache_key, "-", ex=NEGATIVE_TTL)
            else:
                await self.redis.set(cache_key, json.dumps(asdict(info)), ex=settings.ingest_key_cache_seconds)
        except RedisError:
            pass
        return info

    async def check_limits(self, info: KeyInfo) -> None:
        """Per-key request rate and monthly event quota. Redis outages fail open:
        losing rate limiting briefly is preferable to dropping customer telemetry."""
        now = datetime.now(UTC)
        try:
            pipe = self.redis.pipeline()
            rate_key = f"rl:ingest:{info.key_id}:{int(now.timestamp())}"
            pipe.incr(rate_key)
            pipe.expire(rate_key, 2)
            pipe.get(f"usage:m:{info.org_id}:{now:%Y%m}")
            pipe.set(f"ingest:seen:{info.key_id}", "1", ex=60, nx=True)
            count, _, month_total, first_seen = await pipe.execute()
        except RedisError:
            logger.warning("redis unavailable; ingest limits not enforced")
            return
        if first_seen:
            asyncio.get_running_loop().run_in_executor(None, _touch, info.key_id)
        if int(count) > info.rate_per_second:
            raise IngestDenied(429, "Ingestion rate limit exceeded for this key", "rate_limited", retry_after=1)
        if info.monthly_events is not None and int(month_total or 0) >= info.monthly_events:
            raise IngestDenied(429, "Monthly telemetry quota exceeded for this organization", "quota_exceeded", retry_after=3600)

    async def record_usage(self, info: KeyInfo, signal: str, items: int, nbytes: int) -> None:
        now = datetime.now(UTC)
        day = f"usage:d:{info.org_id}:{info.project_id}:{now:%Y%m%d}"
        try:
            pipe = self.redis.pipeline()
            pipe.incrby(f"usage:m:{info.org_id}:{now:%Y%m}", items)
            pipe.expire(f"usage:m:{info.org_id}:{now:%Y%m}", 40 * 86400)
            pipe.hincrby(day, signal, items)
            pipe.hincrby(day, "bytes", nbytes)
            pipe.expire(day, 3 * 86400)
            await pipe.execute()
        except RedisError:
            logger.warning("redis unavailable; usage not recorded for this request")

    async def close(self) -> None:
        await self.redis.aclose()
