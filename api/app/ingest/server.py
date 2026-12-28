"""Authenticated OTLP ingestion gateway (HTTP :4318 and gRPC :4317).

This is the only public entry point for customer telemetry. It authenticates the
project key, enforces limits, validates the payload and hands it to Kafka. It
never talks to the analysis pipeline, so downstream failures do not block ingest
as long as Kafka accepts writes.
"""

import asyncio
import json
import logging
import time
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import grpc
import uvicorn
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from google.protobuf.message import Message
from opentelemetry.proto.collector.logs.v1 import logs_service_pb2_grpc
from opentelemetry.proto.collector.metrics.v1 import metrics_service_pb2_grpc
from opentelemetry.proto.collector.trace.v1 import trace_service_pb2_grpc
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field, ValidationError

from app.config import settings
from app.ingest import otlp
from app.ingest.auth import IngestDenied, KeyAuthenticator, KeyInfo
from app.models.base import EVENT_KINDS
from app.observability import HTTP_REQUESTS, INGEST_ACCEPTED, INGEST_BYTES, INGEST_REJECTED, configure_logging
from app.streaming import topics
from app.streaming.producer import AckProducer, Backpressure

logger = logging.getLogger("sentinel.ingest")


class Gateway:
    """Shared ingest path for the HTTP and gRPC front ends."""

    def __init__(self) -> None:
        self.auth = KeyAuthenticator()
        self.producer = AckProducer()

    async def authorize(self, raw_key: str) -> KeyInfo:
        info = await self.auth.resolve(raw_key)
        await self.auth.check_limits(info)
        return info

    async def publish(self, info: KeyInfo, signal: str, payload: bytes, items: int) -> None:
        headers = topics.encode_headers(
            schema=topics.SCHEMA, signal=signal, org_id=info.org_id, project_id=info.project_id,
            env_id=info.env_id, max_series=info.max_series, received_ms=int(time.time() * 1000),
            request_id=uuid.uuid4().hex,
        )
        try:
            await self.producer.send(topics.SIGNAL_TOPICS[signal], info.project_id, payload, headers)
        except Backpressure as exc:
            INGEST_REJECTED.labels("backpressure").inc()
            raise IngestDenied(503, "Ingestion is temporarily overloaded; retry with backoff", "backpressure", retry_after=5) from exc
        INGEST_ACCEPTED.labels(signal).inc(items)
        INGEST_BYTES.labels(signal).inc(len(payload))
        await self.auth.record_usage(info, signal, items, len(payload))

    async def export(self, raw_key: str, signal: str, message: Message) -> int:
        info = await self.authorize(raw_key)
        items = otlp.count_items(signal, message)
        if items:
            await self.publish(info, signal, message.SerializeToString(), items)
        return items

    async def close(self) -> None:
        await asyncio.to_thread(self.producer.close)
        await self.auth.close()


gateway: Gateway | None = None


# ------------------------------------------------------------------- gRPC
class _GrpcService:
    signal = ""
    response_type: type[Message]

    async def Export(self, request, context: grpc.aio.ServicerContext):  # noqa: N802 - gRPC method name
        metadata = dict(context.invocation_metadata())
        raw_key = KeyAuthenticator.extract(metadata.get("authorization"), metadata.get("x-sentinel-key"))
        try:
            await gateway.export(raw_key, self.signal, request)
        except IngestDenied as exc:
            INGEST_REJECTED.labels(exc.reason).inc()
            code = {401: grpc.StatusCode.UNAUTHENTICATED, 429: grpc.StatusCode.RESOURCE_EXHAUSTED}.get(exc.status, grpc.StatusCode.UNAVAILABLE)
            await context.abort(code, exc.message)
        return otlp.RESPONSE_TYPES[self.signal]()


class _TraceService(_GrpcService, trace_service_pb2_grpc.TraceServiceServicer):
    signal = "traces"


class _MetricsService(_GrpcService, metrics_service_pb2_grpc.MetricsServiceServicer):
    signal = "metrics"


class _LogsService(_GrpcService, logs_service_pb2_grpc.LogsServiceServicer):
    signal = "logs"


def build_grpc_server() -> grpc.aio.Server:
    server = grpc.aio.server(
        options=[
            ("grpc.max_receive_message_length", settings.ingest_max_decompressed_bytes),
            ("grpc.max_concurrent_streams", 256),
        ],
        compression=grpc.Compression.Gzip,
    )
    trace_service_pb2_grpc.add_TraceServiceServicer_to_server(_TraceService(), server)
    metrics_service_pb2_grpc.add_MetricsServiceServicer_to_server(_MetricsService(), server)
    logs_service_pb2_grpc.add_LogsServiceServicer_to_server(_LogsService(), server)
    server.add_insecure_port(f"0.0.0.0:{settings.ingest_grpc_port}")  # TLS terminates at the reverse proxy
    return server


# ------------------------------------------------------------------- HTTP
@asynccontextmanager
async def lifespan(_app: FastAPI):
    global gateway
    configure_logging("ingest")
    gateway = Gateway()
    grpc_server = build_grpc_server()
    await grpc_server.start()
    logger.info("ingest gateway started", extra={"http_port": settings.ingest_http_port, "grpc_port": settings.ingest_grpc_port})
    yield
    await grpc_server.stop(grace=10)  # finish in-flight exports
    await gateway.close()


app = FastAPI(title="SentinelAI Ingest", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)


def _deny(exc: IngestDenied) -> JSONResponse:
    INGEST_REJECTED.labels(exc.reason).inc()
    headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else {}
    return JSONResponse({"code": exc.status, "message": exc.message}, status_code=exc.status, headers=headers)


async def _read_body(request: Request) -> bytes:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > settings.ingest_max_body_bytes:
        raise otlp.PayloadError("Request body exceeds the size limit", 413)
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > settings.ingest_max_body_bytes:
            raise otlp.PayloadError("Request body exceeds the size limit", 413)
        chunks.append(chunk)
    return otlp.decompress(b"".join(chunks), request.headers.get("content-encoding", ""), settings.ingest_max_decompressed_bytes)


def _key(request: Request) -> str:
    return KeyAuthenticator.extract(request.headers.get("authorization"), request.headers.get("x-sentinel-key"))


async def _export_http(signal: str, request: Request) -> Response:
    content_type = request.headers.get("content-type", "application/x-protobuf")
    try:
        # Authenticate before reading the body so unauthenticated clients cannot make us buffer data.
        info = await gateway.authorize(_key(request))
        message = otlp.parse(signal, await _read_body(request), content_type)
        items = otlp.count_items(signal, message)
        if items:
            await gateway.publish(info, signal, message.SerializeToString(), items)
    except IngestDenied as exc:
        return _deny(exc)
    except otlp.PayloadError as exc:
        INGEST_REJECTED.labels("invalid_payload" if exc.status == 400 else "too_large").inc()
        return JSONResponse({"code": exc.status, "message": str(exc)}, status_code=exc.status)
    HTTP_REQUESTS.labels("ingest", "POST", f"/v1/{signal}", 200).inc()
    body, media = otlp.success_body(signal, content_type)
    return Response(body, media_type=media)


@app.post("/v1/traces")
async def export_traces(request: Request):
    return await _export_http("traces", request)


@app.post("/v1/metrics")
async def export_metrics(request: Request):
    return await _export_http("metrics", request)


@app.post("/v1/logs")
async def export_logs(request: Request):
    return await _export_http("logs", request)


class EventIn(BaseModel):
    """Deployment or operational change reported by CI/CD or an operator."""

    kind: str = Field(pattern="^(" + "|".join(EVENT_KINDS) + ")$")
    service: str | None = Field(default=None, max_length=128)
    version: str | None = Field(default=None, max_length=64)
    description: str = Field(default="", max_length=2000)
    attributes: dict[str, str | int | float | bool] = Field(default_factory=dict, max_length=32)
    occurred_at: datetime | None = None
    idempotency_key: str | None = Field(default=None, max_length=80)


@app.post("/v1/events")
async def report_event(request: Request):
    try:
        info = await gateway.authorize(_key(request))
        event = EventIn.model_validate_json(await _read_body(request))
        occurred = (event.occurred_at or datetime.now(UTC)).astimezone(UTC)
        payload = {**event.model_dump(exclude={"occurred_at"}), "occurred_at": occurred.isoformat()}
        await gateway.publish(info, "events", json.dumps(payload).encode(), 1)
    except IngestDenied as exc:
        return _deny(exc)
    except otlp.PayloadError as exc:
        return JSONResponse({"code": exc.status, "message": str(exc)}, status_code=exc.status)
    except ValidationError as exc:
        return JSONResponse({"code": 400, "message": "Invalid event", "errors": [f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()]}, status_code=400)
    return JSONResponse({"accepted": True}, status_code=202)


@app.get("/healthz")
async def healthz():
    return {"status": "ok"}


@app.get("/readyz")
async def readyz():
    kafka_ok = await asyncio.to_thread(gateway.producer.healthy)
    return JSONResponse({"status": "ready" if kafka_ok else "not_ready", "checks": {"kafka": "ok" if kafka_ok else "unavailable"}}, status_code=200 if kafka_ok else 503)


@app.get("/metrics")
async def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


def main() -> None:
    uvicorn.run(
        app, host="0.0.0.0", port=settings.ingest_http_port, log_config=None, access_log=False,
        timeout_graceful_shutdown=15, proxy_headers=True, forwarded_allow_ips="*",
    )


if __name__ == "__main__":
    main()
