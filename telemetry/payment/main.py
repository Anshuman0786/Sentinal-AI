"""
Demo payment microservice.
Validates payments, calls db-service to persist the ledger entry, and exposes fault toggles.
"""

import asyncio
import os
import time

import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from otel_setup import setup_telemetry

SERVICE_NAME = os.getenv("SERVICE_NAME", "payment")
DB_SERVICE_URL = os.getenv("DB_SERVICE_URL", "http://db-service:8003")

app = FastAPI(title="SentinelAI Demo - Payment Service", version="0.1.0")
tracer, meter, logger = setup_telemetry(app, SERVICE_NAME, instrument_httpx=True)

payment_counter = meter.create_counter(
    name="payments_processed_total",
    description="Total payment attempts by outcome",
)
payment_latency_ms = meter.create_histogram(
    name="payment_duration_ms",
    description="Payment endpoint latency in milliseconds",
)

# Runtime fault toggles
state = {
    "bad_deployment": False,
    "deployed_version": "v1.3.0",
    "extra_latency_ms": 0,
}


class PaymentRequest(BaseModel):
    order_id: str
    amount: float


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "service": SERVICE_NAME,
        "version": state["deployed_version"],
    }


@app.post("/pay")
async def process_payment(req: PaymentRequest):
    """Authorize payment and persist transaction via db-service."""
    start = time.perf_counter()

    with tracer.start_as_current_span("payment.authorize") as span:
        span.set_attribute("order.id", req.order_id)
        span.set_attribute("payment.amount", req.amount)
        span.set_attribute("service.version", state["deployed_version"])

        if state["extra_latency_ms"] > 0:
            await asyncio.sleep(state["extra_latency_ms"] / 1000.0)

        # Simulate a buggy release (e.g., bad schema / missing env config after deploy)
        if state["bad_deployment"]:
            logger.error(
                "DeploymentRegressionError in %s: KeyError 'currency_rate' for order_id=%s",
                state["deployed_version"],
                req.order_id,
            )
            payment_counter.add(1, {"status": "error", "reason": "bad_deployment"})
            raise HTTPException(
                status_code=500,
                detail=f"Bad deployment {state['deployed_version']}: KeyError 'currency_rate'",
            )

        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.post(
                    f"{DB_SERVICE_URL}/query",
                    json={
                        "operation": "insert_payment",
                        "order_id": req.order_id,
                        "amount": req.amount,
                    },
                )
                resp.raise_for_status()
        except httpx.HTTPError as exc:
            logger.error("Upstream db-service failure for order_id=%s: %s", req.order_id, exc)
            payment_counter.add(1, {"status": "error", "reason": "db_failure"})
            raise HTTPException(status_code=502, detail=f"DB service error: {exc}") from exc

        elapsed_ms = (time.perf_counter() - start) * 1000.0
        payment_counter.add(1, {"status": "ok"})
        payment_latency_ms.record(elapsed_ms)
        logger.info("Payment authorized for order_id=%s (%.1f ms)", req.order_id, elapsed_ms)
        return {
            "status": "authorized",
            "order_id": req.order_id,
            "version": state["deployed_version"],
            "duration_ms": round(elapsed_ms, 2),
        }


@app.post("/fault/bad-deployment")
async def toggle_bad_deployment(enabled: bool = True, version: str = "v1.4.0-broken"):
    state["bad_deployment"] = enabled
    state["deployed_version"] = version if enabled else "v1.3.0"
    logger.warning(
        "Fault toggle: bad_deployment=%s deployed_version=%s",
        enabled,
        state["deployed_version"],
    )
    return {"fault": "bad_deployment", "enabled": enabled, "version": state["deployed_version"]}


@app.post("/fault/high-latency")
async def toggle_high_latency(latency_ms: int = 2000):
    state["extra_latency_ms"] = max(0, latency_ms)
    logger.warning("Fault toggle: extra_latency_ms=%d", state["extra_latency_ms"])
    return {"fault": "high_latency", "latency_ms": state["extra_latency_ms"]}


@app.post("/fault/reset")
async def reset_faults():
    state["bad_deployment"] = False
    state["deployed_version"] = "v1.3.0"
    state["extra_latency_ms"] = 0
    logger.info("All faults reset on %s", SERVICE_NAME)
    return {"status": "reset", "service": SERVICE_NAME}
