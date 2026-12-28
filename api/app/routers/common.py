"""Shared request/response helpers for routers."""

from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import HTTPException, Query
from pydantic import BaseModel

from app.config import settings
from app.models import utcnow

MAX_RANGE = timedelta(days=31)


class Page(BaseModel):
    total: int
    limit: int
    offset: int


class TimeRange:
    """`minutes` (relative to now) or explicit `start`/`end` ISO timestamps."""

    def __init__(
        self,
        minutes: Annotated[int | None, Query(ge=1, le=60 * 24 * 31)] = None,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> None:
        now = utcnow()
        if start is not None:
            self.start = start if start.tzinfo else start.replace(tzinfo=UTC)
            self.end = (end if end.tzinfo else end.replace(tzinfo=UTC)) if end else now
        else:
            self.end = now
            self.start = now - timedelta(minutes=minutes or 60)
        if self.end <= self.start:
            raise HTTPException(422, "end must be after start")
        if self.end - self.start > MAX_RANGE:
            raise HTTPException(422, "time range may not exceed 31 days")

    @property
    def step_seconds(self) -> int:
        """Chart resolution: a multiple of the rollup bucket giving at most ~120 points."""
        base = settings.agg_bucket_seconds
        span = (self.end - self.start).total_seconds()
        step = base
        while span / step > 120:
            step *= 2
        return step


def iso(ts: datetime | None) -> str | None:
    return ts.isoformat() if ts else None
