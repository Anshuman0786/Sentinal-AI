"""Structured JSON logging and Prometheus metrics shared by the API, gateway and workers."""

import json
import logging
import sys
import time
from datetime import UTC, datetime

from prometheus_client import Counter, Gauge, Histogram

from app.config import settings

_RESERVED = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {"message", "asctime"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        payload.update({k: v for k, v in record.__dict__.items() if k not in _RESERVED and not k.startswith("_")})
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(component: str) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(settings.log_level.upper())
    for noisy in ("uvicorn.access", "httpx", "httpx2", "httpcore", "fastembed", "huggingface_hub"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    logging.getLogger(__name__).info("logging configured", extra={"component": component, "env": settings.sentinel_env})


# --- API
HTTP_REQUESTS = Counter("sentinel_http_requests_total", "HTTP requests", ["component", "method", "route", "status"])
HTTP_LATENCY = Histogram(
    "sentinel_http_request_seconds", "HTTP request latency", ["component", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)
# --- ingestion gateway
INGEST_ACCEPTED = Counter("sentinel_ingest_items_total", "Telemetry items accepted", ["signal"])
INGEST_REJECTED = Counter("sentinel_ingest_rejected_total", "Ingest requests rejected", ["reason"])
INGEST_BYTES = Counter("sentinel_ingest_bytes_total", "Decompressed payload bytes accepted", ["signal"])
PRODUCER_QUEUE = Gauge("sentinel_producer_queue_messages", "Messages waiting in the Kafka producer queue")
# --- telemetry writer
WRITER_ROWS = Counter("sentinel_writer_rows_total", "Rows written to storage", ["table"])
WRITER_BATCH_SECONDS = Histogram("sentinel_writer_batch_seconds", "Batch persist time", buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10))
WRITER_FAILURES = Counter("sentinel_writer_failures_total", "Batch failures", ["kind"])
WRITER_DLQ = Counter("sentinel_writer_dlq_total", "Messages sent to the dead-letter topic", ["reason"])
WRITER_DROPPED = Counter("sentinel_writer_dropped_total", "Items dropped by limits", ["reason"])
CONSUMER_LAG = Gauge("sentinel_consumer_lag_messages", "Consumer lag", ["topic", "partition"])
PROCESSING_DELAY = Histogram(
    "sentinel_telemetry_processing_delay_seconds", "Gateway receive to storage commit",
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60),
)
# --- pipeline
PIPELINE_STAGE_SECONDS = Histogram("sentinel_pipeline_stage_seconds", "Pipeline stage duration", ["stage"], buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30))
PIPELINE_ERRORS = Counter("sentinel_pipeline_errors_total", "Pipeline stage errors", ["stage"])
ANOMALIES_OPENED = Counter("sentinel_anomalies_opened_total", "Anomalies opened", ["detector"])
INCIDENTS_OPENED = Counter("sentinel_incidents_opened_total", "Incidents opened", ["severity"])
INVESTIGATIONS = Counter("sentinel_investigations_total", "Investigation reports generated", ["generator", "outcome"])
NOTIFICATIONS_SENT = Counter("sentinel_notifications_total", "Notification deliveries", ["kind", "outcome"])
DB_POOL_IN_USE = Gauge("sentinel_db_pool_checked_out", "Database connections checked out", ["component"])


class Timer:
    def __enter__(self) -> "Timer":
        self.start = time.perf_counter()
        return self

    def __exit__(self, *exc) -> None:
        self.elapsed = time.perf_counter() - self.start
