"""Demo db-service: a simulated PostgreSQL proxy with a bounded connection pool.

Faults: pool exhaustion (`/fault/pool-exhaustion`), plus the common latency
and error toggles.
"""

import asyncio
import os
import random

from fastapi import HTTPException
from pydantic import BaseModel

from common import DemoService

MAX_POOL_SIZE = int(os.getenv("DB_MAX_POOL_SIZE", "10"))

svc = DemoService("SentinelAI Demo - DB Service", "db-service", pool_exhausted=False)
app = svc.app
logger = svc.logger

pool = {"active": 0}


def active_connections() -> int:
    """Connections in use; pinned at the maximum while the pool is exhausted."""
    return MAX_POOL_SIZE if svc.faults["pool_exhausted"] else pool["active"]


svc.gauge("db_pool_active_connections", active_connections, "Connections in use in the pool")
svc.gauge("db_pool_max_connections", lambda: MAX_POOL_SIZE, "Configured pool size")


class QueryRequest(BaseModel):
    operation: str
    order_id: str


@app.post("/query")
async def execute_query(req: QueryRequest) -> dict[str, str]:
    """Acquire a pooled connection and run one simulated query."""
    with svc.tracer.start_as_current_span("db.query") as span:
        span.set_attribute("db.system", "postgresql")
        span.set_attribute("db.operation", req.operation)
        span.set_attribute("order.id", req.order_id)

        if active_connections() >= MAX_POOL_SIZE:
            logger.error(
                "PoolExhaustedError: timeout waiting for connection (active=%d/%d, order_id=%s)",
                active_connections(),
                MAX_POOL_SIZE,
                req.order_id,
            )
            raise HTTPException(status_code=503, detail="PoolExhaustedError: no connection available")

        pool["active"] += 1
        try:
            await svc.apply_common_faults(req.order_id)
            await asyncio.sleep(random.uniform(0.010, 0.040))
            logger.info("Executed %s for order_id=%s", req.operation, req.order_id)
            return {"status": "committed", "order_id": req.order_id}
        finally:
            pool["active"] -= 1


@svc.fault("pool-exhaustion")
async def set_pool_exhaustion(enabled: bool = True) -> dict:
    return svc.set_fault(pool_exhausted=enabled)
