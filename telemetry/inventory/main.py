"""Demo inventory service: reserves stock for an order through db-service.

Faults: memory pressure and dependency failure, plus the common latency and
error toggles.
"""

import asyncio
import os

import httpx
from fastapi import Query
from opentelemetry import trace
from pydantic import BaseModel

from common import DemoService

DB_SERVICE_URL = os.getenv("DB_SERVICE_URL", "http://db-service:8000")
# The container limit is 192 MB and an idle service uses roughly 80 MB, so the
# leak is capped below the point where the kernel would kill the process.
MAX_LEAK_MB = 90
LEAK_STEP_MB = 10
LEAK_STEP_INTERVAL_S = 1.0
# Stands in for GC and paging overhead as the heap fills up.
LATENCY_PER_LEAKED_MB_S = 0.002

svc = DemoService(
    "SentinelAI Demo - Inventory Service",
    "inventory",
    instrument_httpx=True,
    memory_pressure_mb=0,
    dependency_failure=False,
)
app = svc.app
logger = svc.logger

leaked: list[bytes] = []
leak_task: dict[str, asyncio.Task | None] = {"task": None}


def leaked_mb() -> int:
    return len(leaked) * LEAK_STEP_MB


def release_memory() -> None:
    """Stop any running leak and give the held memory back."""
    if leak_task["task"] is not None:
        leak_task["task"].cancel()
        leak_task["task"] = None
    leaked.clear()


svc.on_reset(release_memory)
svc.gauge("cache_held_memory_mb", leaked_mb, "Memory held by the reservation cache in MB")


async def leak_until(target_mb: int) -> None:
    """Allocate and hold memory one step at a time until the target is reached."""
    while leaked_mb() < target_mb:
        # Non-zero fill so the pages are really resident, not lazily mapped.
        leaked.append(b"\x01" * (LEAK_STEP_MB * 1_048_576))
        logger.warning(
            "Reservation cache growing: holding %d MB (target %d MB)", leaked_mb(), target_mb
        )
        await asyncio.sleep(LEAK_STEP_INTERVAL_S)


async def before_db_call(request: httpx.Request) -> None:
    if svc.faults["dependency_failure"]:
        raise httpx.ConnectError("All connection attempts failed", request=request)


class ReserveRequest(BaseModel):
    order_id: str
    sku: str = "sku-1001"
    quantity: int = 1


@app.post("/reserve")
async def reserve_stock(req: ReserveRequest) -> dict[str, str]:
    """Reserve stock for an order and persist the reservation via db-service."""
    span = trace.get_current_span()
    span.set_attribute("order.id", req.order_id)
    span.set_attribute("inventory.sku", req.sku)

    await svc.apply_common_faults(req.order_id)
    if leaked:
        await asyncio.sleep(leaked_mb() * LATENCY_PER_LEAKED_MB_S)

    await svc.call(
        "db-service",
        f"{DB_SERVICE_URL}/query",
        {"operation": "reserve_stock", "order_id": req.order_id},
        before_send=before_db_call,
    )
    logger.info("Reserved %d x %s for order_id=%s", req.quantity, req.sku, req.order_id)
    return {"status": "reserved", "order_id": req.order_id}


@svc.fault("memory-pressure")
async def set_memory_pressure(mb: int = Query(MAX_LEAK_MB, ge=0, le=MAX_LEAK_MB)) -> dict:
    release_memory()
    if mb > 0:
        leak_task["task"] = asyncio.create_task(leak_until(mb))
    return svc.set_fault(memory_pressure_mb=mb)


@svc.fault("dependency-failure")
async def set_dependency_failure(enabled: bool = True) -> dict:
    return svc.set_fault(dependency_failure=enabled)
