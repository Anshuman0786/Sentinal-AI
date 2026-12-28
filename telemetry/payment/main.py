"""Demo payment service: authorizes a payment and records it through db-service.

Faults: CPU saturation, bad deployment, dependency failure and queue backlog,
plus the common latency and error toggles.
"""

import asyncio
import os
import time

import httpx
from fastapi import HTTPException, Query
from opentelemetry import trace
from pydantic import BaseModel

from common import DemoService

DB_SERVICE_URL = os.getenv("DB_SERVICE_URL", "http://db-service:8000")
MAX_CPU_BURN_MS = 150
BAD_VERSION = "1.4.0"
# Backlog fault: the queue grows steadily and every request waits behind it.
BACKLOG_GROWTH_PER_S = 4
MAX_BACKLOG = 250
WAIT_PER_QUEUED_ITEM_S = 0.008

svc = DemoService(
    "SentinelAI Demo - Payment Service",
    "payment",
    instrument_httpx=True,
    cpu_burn_ms=0,
    bad_deployment=False,
    deployed_version=None,
    dependency_failure=False,
    backlog_started_at=None,
)
app = svc.app
logger = svc.logger

in_flight = {"count": 0}
# What a healthy release reads its conversion rate from; 1.4.0 "renamed" the key.
PRICING_CONFIG = {"fx_rate": 1.0}


def queue_depth() -> int:
    """Requests being processed plus the injected backlog."""
    started = svc.faults["backlog_started_at"]
    backlog = 0
    if started is not None:
        backlog = min(MAX_BACKLOG, int((time.monotonic() - started) * BACKLOG_GROWTH_PER_S))
    return in_flight["count"] + backlog


svc.gauge("work_queue_depth", queue_depth, "Payments waiting to be processed")


async def before_db_call(request: httpx.Request) -> None:
    if svc.faults["dependency_failure"]:
        raise httpx.ConnectError("All connection attempts failed", request=request)


def burn_cpu(milliseconds: int) -> None:
    """Spin for a bounded time, blocking the event loop like real CPU-bound work."""
    deadline = time.perf_counter() + milliseconds / 1000.0
    while time.perf_counter() < deadline:
        pass


class PaymentRequest(BaseModel):
    order_id: str
    amount: float


@app.post("/pay")
async def process_payment(req: PaymentRequest) -> dict[str, str]:
    """Authorize a payment and persist the ledger entry via db-service."""
    version = svc.faults["deployed_version"] or svc.version
    span = trace.get_current_span()
    span.set_attribute("order.id", req.order_id)
    span.set_attribute("service.version", version)

    in_flight["count"] += 1
    try:
        await svc.apply_common_faults(req.order_id)
        if svc.faults["backlog_started_at"] is not None:
            await asyncio.sleep(queue_depth() * WAIT_PER_QUEUED_ITEM_S)
        if svc.faults["cpu_burn_ms"] > 0:
            burn_cpu(svc.faults["cpu_burn_ms"])

        try:
            rate = PRICING_CONFIG["currency_rate" if svc.faults["bad_deployment"] else "fx_rate"]
        except KeyError as exc:
            span.record_exception(exc)
            logger.error(
                "KeyError: 'currency_rate' while pricing payment (version=%s, order_id=%s)",
                version,
                req.order_id,
            )
            raise HTTPException(status_code=500, detail="KeyError: 'currency_rate'") from exc

        await svc.call(
            "db-service",
            f"{DB_SERVICE_URL}/query",
            {"operation": "insert_payment", "order_id": req.order_id},
            before_send=before_db_call,
        )
        logger.info(
            "Payment authorized for order_id=%s amount=%.2f (version=%s)",
            req.order_id,
            req.amount * rate,
            version,
        )
        return {"status": "authorized", "order_id": req.order_id, "version": version}
    finally:
        in_flight["count"] -= 1


@svc.fault("cpu-saturation")
async def set_cpu_saturation(burn_ms: int = Query(120, ge=0, le=MAX_CPU_BURN_MS)) -> dict:
    return svc.set_fault(cpu_burn_ms=burn_ms)


@svc.fault("bad-deployment")
async def set_bad_deployment(enabled: bool = True) -> dict:
    return svc.set_fault(bad_deployment=enabled, deployed_version=BAD_VERSION if enabled else None)


@svc.fault("dependency-failure")
async def set_dependency_failure(enabled: bool = True) -> dict:
    return svc.set_fault(dependency_failure=enabled)


@svc.fault("queue-backlog")
async def set_queue_backlog(enabled: bool = True) -> dict:
    return svc.set_fault(backlog_started_at=time.monotonic() if enabled else None)
