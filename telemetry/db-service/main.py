"""
Demo db-service microservice.
Simulates a PostgreSQL database proxy with a bounded connection pool and fault-injection hooks.
"""

import asyncio
import os
import random
import time

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from otel_setup import setup_telemetry

SERVICE_NAME = os.getenv("SERVICE_NAME", "db-service")
MAX_POOL_SIZE = int(os.getenv("DB_MAX_POOL_SIZE", "10"))

app = FastAPI(title="SentinelAI Demo - DB Service", version="0.1.0")
tracer, meter, logger = setup_telemetry(app, SERVICE_NAME)

# Custom OTel metrics
query_counter = meter.create_counter(
    name="db_queries_total",
    description="Total number of database queries processed",
)
query_latency_ms = meter.create_histogram(
    name="db_query_duration_ms",
    description="Database query latency in milliseconds",
)
active_connections = meter.create_up_down_counter(
    name="db_pool_active_connections",
    description="Current active connections in the simulated pool",
)

# Runtime state for fault injection
state = {
    "active_conns": 0,
    "pool_exhausted": False,
    "extra_latency_ms": 0,
}


class QueryRequest(BaseModel):
    operation: str = "insert_payment"
    order_id: str
    amount: float


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "service": SERVICE_NAME,
        "active_connections": state["active_conns"],
        "max_pool_size": MAX_POOL_SIZE,
    }


@app.post("/query")
async def execute_query(req: QueryRequest):
    """Simulate acquiring a DB connection and running a query."""
    start = time.perf_counter()

    with tracer.start_as_current_span("db.acquire_connection") as span:
        span.set_attribute("db.system", "postgresql")
        span.set_attribute("db.operation", req.operation)
        span.set_attribute("order.id", req.order_id)

        # Simulate pool exhaustion when fault is active or pool is full
        if state["pool_exhausted"] or state["active_conns"] >= MAX_POOL_SIZE:
            logger.error(
                "PoolExhaustedError: Timeout waiting for DB connection (active=%d/%d, order_id=%s)",
                MAX_POOL_SIZE if state["pool_exhausted"] else state["active_conns"],
                MAX_POOL_SIZE,
                req.order_id,
            )
            query_counter.add(1, {"status": "error", "reason": "pool_exhausted"})
            raise HTTPException(
                status_code=503,
                detail="PoolExhaustedError: No available database connections",
            )

        state["active_conns"] += 1
        active_connections.add(1)
        try:
            base_ms = random.uniform(12, 45)
            total_delay_s = (base_ms + state["extra_latency_ms"]) / 1000.0
            await asyncio.sleep(total_delay_s)

            elapsed_ms = (time.perf_counter() - start) * 1000.0
            query_counter.add(1, {"status": "ok", "operation": req.operation})
            query_latency_ms.record(elapsed_ms, {"operation": req.operation})
            logger.info(
                "Executed %s for order_id=%s in %.1f ms",
                req.operation,
                req.order_id,
                elapsed_ms,
            )
            return {"status": "committed", "order_id": req.order_id, "duration_ms": round(elapsed_ms, 2)}
        finally:
            state["active_conns"] = max(0, state["active_conns"] - 1)
            active_connections.add(-1)


@app.post("/fault/pool-exhaustion")
async def toggle_pool_exhaustion(enabled: bool = True):
    state["pool_exhausted"] = enabled
    logger.warning("Fault toggle: pool_exhausted=%s", enabled)
    return {"fault": "pool_exhaustion", "enabled": enabled}


@app.post("/fault/high-latency")
async def toggle_high_latency(latency_ms: int = 2000):
    state["extra_latency_ms"] = max(0, latency_ms)
    logger.warning("Fault toggle: extra_latency_ms=%d", state["extra_latency_ms"])
    return {"fault": "high_latency", "latency_ms": state["extra_latency_ms"]}


@app.post("/fault/reset")
async def reset_faults():
    state["pool_exhausted"] = False
    state["extra_latency_ms"] = 0
    logger.info("All faults reset on %s", SERVICE_NAME)
    return {"status": "reset", "service": SERVICE_NAME}
