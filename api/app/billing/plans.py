"""Subscription plan definitions and quota resolution.

Limits are configuration, not pricing: no prices are defined here. Override the
defaults by pointing PLANS_FILE at a JSON file with the same structure.
"""

import json
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from sqlalchemy.orm import Session

from app.config import settings
from app.models import Subscription


@dataclass(frozen=True)
class Plan:
    key: str
    name: str
    description: str
    max_projects: int | None
    max_members: int | None
    monthly_events: int | None  # spans + log records + metric points accepted per month
    retention_days: int
    monthly_investigations: int | None  # LLM-generated reports; deterministic reports are not metered
    max_series_per_env: int
    ingest_requests_per_second: int

    def to_dict(self) -> dict:
        return asdict(self)


_DEFAULT_PLANS = [
    Plan("free", "Free", "For evaluation and small projects.", 2, 3, 3_000_000, 3, 20, 2_000, 100),
    Plan("pro", "Pro", "For teams running production services.", 20, 25, 200_000_000, 30, 1_000, 20_000, 500),
    Plan("enterprise", "Enterprise", "Custom limits, retention and support.", None, None, None, 90, None, 100_000, 2_000),
]


def _load_plans() -> dict[str, Plan]:
    plans = {p.key: p for p in _DEFAULT_PLANS}
    if settings.plans_file and Path(settings.plans_file).is_file():
        for raw in json.loads(Path(settings.plans_file).read_text()):
            plans[raw["key"]] = Plan(**raw)
    return plans


PLANS = _load_plans()
_QUOTA_FIELDS = {f.name for f in fields(Plan)} - {"key", "name", "description"}


def effective_plan(db: Session, org_id) -> Plan:
    """Plan for an organization with any per-organization overrides applied."""
    sub = db.get(Subscription, org_id)
    plan = PLANS.get(sub.plan_key if sub and sub.status == "active" else "free", PLANS["free"])
    overrides = {k: v for k, v in (sub.overrides if sub else {}).items() if k in _QUOTA_FIELDS}
    return Plan(**{**plan.to_dict(), **overrides}) if overrides else plan
