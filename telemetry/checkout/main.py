"""Demo checkout service (entry point): takes payment, then reserves inventory.

Faults: temporary network issues on outgoing calls, plus the common latency
and error toggles.
"""

import asyncio
import os
import random

import httpx
from fastapi import Query
from opentelemetry import trace
from pydantic import BaseModel

from common import DemoService

PAYMENT_SERVICE_URL = os.getenv("PAYMENT_SERVICE_URL", "http://payment:8000")
INVENTORY_SERVICE_URL = os.getenv("INVENTORY_SERVICE_URL", "http://inventory:8000")

svc = DemoService(
    "SentinelAI Demo - Checkout Service", "checkout", instrument_httpx=True, network_issue_ratio=0.0
)
app = svc.app
logger = svc.logger


async def flaky_network(request: httpx.Request) -> None:
    """Fail or delay a share of outgoing calls, like an unstable network path."""
    if random.random() >= svc.faults["network_issue_ratio"]:
        return
    if random.random() < 0.5:
        raise httpx.ConnectError("[Errno 104] Connection reset by peer", request=request)
    await asyncio.sleep(random.uniform(0.3, 1.5))


class CheckoutRequest(BaseModel):
    order_id: str
    amount: float
    sku: str = "sku-1001"
    quantity: int = 1


@app.post("/checkout")
async def create_checkout(req: CheckoutRequest) -> dict[str, str]:
    """Process an order: charge it via payment, then reserve stock via inventory."""
    span = trace.get_current_span()
    span.set_attribute("order.id", req.order_id)
    span.set_attribute("order.amount", req.amount)

    await svc.apply_common_faults(req.order_id)
    await svc.call(
        "payment",
        f"{PAYMENT_SERVICE_URL}/pay",
        {"order_id": req.order_id, "amount": req.amount},
        before_send=flaky_network,
        timeout=6.0,
    )
    await svc.call(
        "inventory",
        f"{INVENTORY_SERVICE_URL}/reserve",
        {"order_id": req.order_id, "sku": req.sku, "quantity": req.quantity},
        before_send=flaky_network,
        timeout=6.0,
    )
    logger.info("Checkout completed for order_id=%s", req.order_id)
    return {"status": "completed", "order_id": req.order_id}


@svc.fault("network-issues")
async def set_network_issues(ratio: float = Query(0.4, ge=0.0, le=1.0)) -> dict:
    return svc.set_fault(network_issue_ratio=ratio)
