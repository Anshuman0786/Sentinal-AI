"""Billing provider interface.

No real payment provider is wired in. `LocalTestProvider` lets a developer walk
through plan changes locally. To integrate a real provider, implement
`BillingProvider` (create a checkout, verify webhooks, map provider events to
`apply_plan`) and return it from `get_billing_provider()`.
"""

import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Protocol

from sqlalchemy.orm import Session

from app.billing.plans import PLANS
from app.config import settings
from app.models import Subscription, utcnow


@dataclass
class CheckoutResult:
    status: str  # "active" (applied immediately) or "pending" (customer must complete checkout)
    checkout_url: str | None = None
    reference: str | None = None


class BillingProvider(Protocol):
    name: str

    def change_plan(self, db: Session, org_id: uuid.UUID, plan_key: str) -> CheckoutResult: ...


def apply_plan(db: Session, org_id: uuid.UUID, plan_key: str, *, provider: str, reference: str | None = None) -> Subscription:
    """Record a plan change. Called by a provider once payment state is confirmed."""
    if plan_key not in PLANS:
        raise ValueError(f"Unknown plan: {plan_key}")
    sub = db.get(Subscription, org_id) or Subscription(org_id=org_id)
    sub.plan_key, sub.status, sub.provider, sub.provider_ref = plan_key, "active", provider, reference
    sub.current_period_start, sub.current_period_end, sub.updated_at = utcnow(), utcnow() + timedelta(days=30), utcnow()
    db.add(sub)
    return sub


class LocalTestProvider:
    """Applies plan changes immediately without charging anyone. Never available in production."""

    name = "local_test"

    def change_plan(self, db: Session, org_id: uuid.UUID, plan_key: str) -> CheckoutResult:
        reference = f"test_{uuid.uuid4().hex[:12]}"
        apply_plan(db, org_id, plan_key, provider=self.name, reference=reference)
        return CheckoutResult(status="active", reference=reference)


def get_billing_provider() -> BillingProvider | None:
    """Provider for self-service plan changes, or None when plans are managed by the operator."""
    return None if settings.is_production else LocalTestProvider()
