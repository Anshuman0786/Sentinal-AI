"""Orders API: a small FastAPI service to try OpenTelemetry zero-code instrumentation.

Nothing in this file configures telemetry. Run it with `opentelemetry-instrument`
and the standard OTEL_* environment variables (see README.md); traces, metrics
and logs are then exported over OTLP.
"""

import logging
import os
import uuid

import httpx
from fastapi import FastAPI, HTTPException
from opentelemetry import metrics
from pydantic import BaseModel, Field

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("orders")
logger.setLevel(logging.INFO)

PORT = int(os.getenv("PORT", "8080"))
# The stock lookup goes over HTTP to this same process, so every order
# produces a client span and a second server span in the same trace.
STOCK_URL = os.getenv("STOCK_URL", f"http://127.0.0.1:{PORT}")

# The API is a no-op without an SDK, so the app also runs uninstrumented.
orders_created = metrics.get_meter("orders").create_counter(
    "orders_created_total", description="Orders accepted, by SKU"
)

app = FastAPI(title="Orders API")
orders: dict[str, dict] = {}
stock = {"widget": 100_000, "gadget": 100_000, "gizmo": 0}


class OrderRequest(BaseModel):
    sku: str
    quantity: int = Field(default=1, ge=1)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/stock/{sku}")
async def get_stock(sku: str) -> dict[str, int | str]:
    if sku not in stock:
        raise HTTPException(status_code=404, detail=f"unknown sku {sku}")
    return {"sku": sku, "available": stock[sku]}


@app.post("/orders", status_code=201)
async def create_order(req: OrderRequest) -> dict:
    async with httpx.AsyncClient(timeout=5.0) as client:
        response = await client.get(f"{STOCK_URL}/stock/{req.sku}")
    if response.status_code == 404:
        raise HTTPException(status_code=404, detail=f"unknown sku {req.sku}")
    response.raise_for_status()

    if response.json()["available"] < req.quantity:
        logger.warning("Order rejected: insufficient stock for sku=%s quantity=%d", req.sku, req.quantity)
        raise HTTPException(status_code=409, detail="insufficient stock")

    stock[req.sku] -= req.quantity
    order = {"id": uuid.uuid4().hex[:12], "sku": req.sku, "quantity": req.quantity}
    orders[order["id"]] = order
    orders_created.add(1, {"sku": req.sku})
    logger.info("Order created id=%s sku=%s quantity=%d", order["id"], req.sku, req.quantity)
    return order


@app.get("/orders/{order_id}")
async def get_order(order_id: str) -> dict:
    if order_id not in orders:
        raise HTTPException(status_code=404, detail="order not found")
    return orders[order_id]


@app.get("/fail")
async def fail() -> None:
    """Always raises, to produce an error span and an error log on purpose."""
    logger.error("PaymentGatewayError: upstream declined request (code=%s)", "E1042")
    raise RuntimeError("PaymentGatewayError: upstream declined request")
