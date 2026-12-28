"""Redis access. Redis holds only caches, counters and rate-limit state; losing it loses no durable data."""

import logging
import time

import redis

from app.config import settings

logger = logging.getLogger(__name__)
_client: redis.Redis | None = None


def get_redis() -> redis.Redis:
    global _client
    if _client is None:
        _client = redis.Redis.from_url(
            settings.redis_url, decode_responses=True, socket_timeout=1.0, socket_connect_timeout=1.0
        )
    return _client


class RateLimiter:
    """Fixed-window counter in Redis, with a per-process fallback when Redis is unavailable."""

    def __init__(self) -> None:
        self._local: dict[str, tuple[int, int]] = {}

    def hit(self, key: str, limit: int, window_seconds: int, *, cost: int = 1) -> tuple[bool, int]:
        """Record `cost` hits. Returns (allowed, retry_after_seconds)."""
        window = int(time.time()) // window_seconds
        redis_key = f"rl:{key}:{window}"
        try:
            pipe = get_redis().pipeline()
            pipe.incrby(redis_key, cost)
            pipe.expire(redis_key, window_seconds + 1)
            count = int(pipe.execute()[0])
        except redis.RedisError:
            logger.warning("rate limiter falling back to in-process counters (redis unavailable)")
            prev_window, prev_count = self._local.get(key, (window, 0))
            count = (prev_count if prev_window == window else 0) + cost
            self._local[key] = (window, count)
            if len(self._local) > 50_000:
                self._local.clear()
        retry_after = window_seconds - int(time.time()) % window_seconds
        return count <= limit, retry_after

    def reset(self, key: str, window_seconds: int) -> None:
        try:
            get_redis().delete(f"rl:{key}:{int(time.time()) // window_seconds}")
        except redis.RedisError:
            self._local.pop(key, None)


rate_limiter = RateLimiter()
