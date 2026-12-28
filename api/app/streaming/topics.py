"""Kafka topic names and message contract.

Message contract (schema version 1):
  key      project id (keeps one project's telemetry ordered within a partition)
  value    OTLP protobuf `Export*ServiceRequest` bytes, or UTF-8 JSON for events
  headers  schema, signal, org_id, project_id, env_id, received_ms, request_id

A breaking change to this contract gets a new topic suffix (`.v2`) and a new
SCHEMA string; consumers reject schemas they do not understand to the DLQ.
"""

from app.config import settings

SCHEMA = "sentinel.otlp/1"

_P = settings.kafka_topic_prefix
TRACES = f"{_P}.otlp.traces.v1"
METRICS = f"{_P}.otlp.metrics.v1"
LOGS = f"{_P}.otlp.logs.v1"
EVENTS = f"{_P}.events.v1"
DLQ = f"{_P}.telemetry.dlq.v1"

SIGNAL_TOPICS = {"traces": TRACES, "metrics": METRICS, "logs": LOGS, "events": EVENTS}
TOPIC_SIGNALS = {v: k for k, v in SIGNAL_TOPICS.items()}
WRITER_GROUP = f"{_P}-telemetry-writer"


def client_config(**overrides) -> dict:
    """Base librdkafka configuration shared by every producer, consumer and admin client."""
    return {
        "bootstrap.servers": settings.kafka_bootstrap_servers,
        # `localhost` resolves to ::1 first on many hosts while brokers listen on IPv4 only.
        "broker.address.family": "v4",
        "socket.keepalive.enable": True,
        **overrides,
    }


def encode_headers(**headers: str) -> list[tuple[str, bytes]]:
    return [(k, str(v).encode()) for k, v in headers.items()]


def decode_headers(raw: list[tuple[str, bytes]] | None) -> dict[str, str]:
    return {k: (v.decode("utf-8", "replace") if v is not None else "") for k, v in (raw or [])}
