"""
Demo checkout microservice (entry point).
Receives customer checkout requests, delegates payment to the payment service,
and emits OpenTelemetry traces, metrics, and logs.
"""

import asyncio
import os
import time

import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from otel_setup import setup_telemetry

SERVICE_NAME = os.getenv("SERVICE_NAME", "checkout")
PAYMENT_SERVICE_URL = os.getenv("PAYMENT_SERVICE_URL", "http://payment:8002")

app = FastAPI(title="SentinelAI Demo - Checkout Service", version="0.1.0")
tracer, meter, logger = setup_telemetry(app, SERVICE_NAME, instrument_httpx=True)

checkout_counter = meter.create_counter(
    name="checkout_requests_total",
    description="Total checkout requests by status",
)
checkout_latency_ms = meter.create_histogram(
    name="checkout_duration_ms",
    description="End-to-end checkout request duration in milliseconds",
)

state = {"extra_latency_ms": 0}


class CheckoutRequest(BaseModel):
    order_id: str
    amount: float


@app.get("/health")
async def health():
    return {"status": "ok", "service": SERVICE_NAME}


@app.post("/checkout")
async def create_checkout(req: CheckoutRequest):
    """Process an order checkout by calling the downstream payment service."""
    start = time.perf_counter()

    with tracer.start_as_current_span("checkout.process_order") as span:
        span.set_attribute("order.id", req.order_id)
        span.set_attribute("order.amount", req.amount)

        if state["extra_latency_ms"] > 0:
            await asyncio.sleep(state["extra_latency_ms"] / 1000.0)

        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                resp = await client.post(
                    f"{PAYMENT_SERVICE_URL}/pay",
                    json={"order_id": req.order_id, "amount": req.amount},
                )
                resp.raise_for_status()
                payment_result = resp.json()
        except httpx.TimeoutException as exc:
            logger.error("Checkout timeout calling payment for order_id=%s: %s", req.order_id, exc)
            checkout_counter.add(1, {"status": "timeout"})
            raise HTTPException(status_code=504, detail="Payment service timed out") from exc
        except httpx.HTTPError as exc:
            logger.error("Checkout failed calling payment for order_id=%s: %s", req.order_id, exc)
            checkout_counter.add(1, {"status": "error"})
            raise HTTPException(status_code=502, detail=f"Payment service failed: {exc}") from exc

        elapsed_ms = (time.perf_counter() - start) * 1000.0
        checkout_counter.add(1, {"status": "ok"})
        checkout_latency_ms.record(elapsed_ms)
        logger.info("Checkout succeeded for order_id=%s (%.1f ms)", req.order_id, elapsed_ms)
        return {
            "status": "completed",
            "order_id": req.order_id,
            "payment": payment_result,
            "duration_ms": round(elapsed_ms, 2),
        }


@app.post("/fault/high-latency")
async def toggle_high_latency(latency_ms: int = 2000):
    state["extra_latency_ms"] = max(0, latency_ms)
    logger.warning("Fault toggle: extra_latency_ms=%d", state["extra_latency_ms"])
    return {"fault": "high_latency", "latency_ms": state["extra_latency_ms"]}


@app.post("/fault/reset")
async def reset_faults():
    state["extra_latency_ms"] = 0
    logger.info("All faults reset on %s", SERVICE_NAME)
    return {"status": "reset", "service": SERVICE_NAME}
