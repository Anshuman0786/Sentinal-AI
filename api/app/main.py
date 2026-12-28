"""SentinelAI REST API (dashboard and API clients)."""

import logging
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy.exc import DBAPIError, OperationalError

from app import db as database
from app.cache import get_redis
from app.config import settings
from app.observability import DB_POOL_IN_USE, HTTP_LATENCY, HTTP_REQUESTS, configure_logging
from app.retrieval.embeddings import enable_background_loading
from app.routers import ROUTERS

logger = logging.getLogger("sentinel.api")

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    # The API serves JSON only; nothing it returns should ever be rendered or framed.
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    configure_logging("api")
    enable_background_loading()
    yield
    database.engine.dispose()


app = FastAPI(
    title="SentinelAI API",
    description="Multi-tenant AIOps: telemetry, anomalies, incidents, root-cause ranking and investigations.",
    version="1.0.0-rc1",
    lifespan=lifespan,
    docs_url=None if settings.is_production else "/api/docs",
    redoc_url=None,
    openapi_url=None if settings.is_production else "/api/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
    allow_headers=["authorization", "content-type", "x-csrf-token"],
    max_age=600,
)


@app.middleware("http")
async def request_context(request: Request, call_next):
    request_id = request.headers.get("x-request-id", "")[:64] or uuid.uuid4().hex
    started = time.perf_counter()
    try:
        response: Response = await call_next(request)
    except Exception:
        logger.exception("unhandled error", extra={"request_id": request_id, "path": request.url.path})
        response = JSONResponse({"detail": "Internal server error", "request_id": request_id}, status_code=500)
    elapsed = time.perf_counter() - started
    route = getattr(request.scope.get("route"), "path", "unmatched")
    HTTP_REQUESTS.labels("api", request.method, route, response.status_code).inc()
    HTTP_LATENCY.labels("api", route).observe(elapsed)
    response.headers["X-Request-ID"] = request_id
    for header, value in SECURITY_HEADERS.items():
        response.headers.setdefault(header, value)
    if settings.is_production:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    if route not in ("/healthz", "/readyz", "/metrics"):
        logger.info(
            "request",
            extra={
                "request_id": request_id, "method": request.method, "route": route,
                "status": response.status_code, "duration_ms": round(elapsed * 1000, 1),
                "user_id": getattr(request.state, "user_id", None),
            },
        )
    return response


@app.exception_handler(OperationalError)
@app.exception_handler(DBAPIError)
async def database_error(_request: Request, exc: Exception):
    # Never leak SQL or connection details to clients.
    logger.error("database error", extra={"error": type(exc).__name__, "detail": str(exc)[:300]})
    return JSONResponse({"detail": "The service is temporarily unavailable"}, status_code=503, headers={"Retry-After": "5"})


@app.exception_handler(RequestValidationError)
async def validation_error(_request: Request, exc: RequestValidationError):
    errors = [{"field": ".".join(str(p) for p in e["loc"][1:]), "message": e["msg"]} for e in exc.errors()]
    return JSONResponse({"detail": "Invalid request", "errors": errors}, status_code=422)


for router in ROUTERS:
    app.include_router(router, prefix="/api/v1")


@app.get("/healthz", include_in_schema=False)
def healthz():
    """Liveness: the process is running."""
    return {"status": "ok"}


@app.get("/readyz", include_in_schema=False)
def readyz():
    """Readiness: dependencies needed to serve requests are reachable."""
    checks = {}
    try:
        database.ping()
        checks["database"] = "ok"
    except Exception:  # noqa: BLE001 - any failure means not ready
        checks["database"] = "unavailable"
    try:
        get_redis().ping()
        checks["redis"] = "ok"
    except Exception:  # noqa: BLE001
        checks["redis"] = "unavailable"  # degraded: rate limiting falls back to in-process
    ready = checks["database"] == "ok"
    return JSONResponse({"status": "ready" if ready else "not_ready", "checks": checks}, status_code=200 if ready else 503)


@app.get("/metrics", include_in_schema=False)
def metrics(request: Request):
    # Scraped over the internal network; the reverse proxy does not route this path.
    if settings.is_production and request.headers.get("x-forwarded-for"):
        raise HTTPException(404)
    DB_POOL_IN_USE.labels("api").set(database.engine.pool.checkedout())
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
