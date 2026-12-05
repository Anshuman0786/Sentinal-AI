"""
Kafka Consumer Skeleton for SentinelAI.

Consumes telemetry events from Kafka topics and writes them to storage:
- telemetry.metrics -> TimescaleDB (telemetry_metrics hypertable)
- telemetry.logs    -> TimescaleDB (telemetry_events) + Loki HTTP push API
- telemetry.traces  -> TimescaleDB (telemetry_events)
"""

import json
import logging
import os
import time
from datetime import datetime, timezone

import psycopg2
import requests
from kafka import KafkaConsumer
from kafka.errors import NoBrokersAvailable

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] streaming-consumer - %(message)s",
)
logger = logging.getLogger("streaming-consumer")

BOOTSTRAP_SERVERS = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "kafka:29092")
TIMESCALE_URL = os.getenv(
    "TIMESCALE_URL",
    "postgresql://timescale:timescale_pass@timescaledb:5432/sentinel_metrics",
)
LOKI_PUSH_URL = os.getenv("LOKI_PUSH_URL", "http://loki:3100/loki/api/v1/push")
TOPICS = ["telemetry.metrics", "telemetry.logs", "telemetry.traces"]


def connect_timescale():
    """Connect to TimescaleDB with simple retry logic."""
    while True:
        try:
            conn = psycopg2.connect(TIMESCALE_URL)
            conn.autocommit = True
            logger.info("Connected to TimescaleDB")
            return conn
        except psycopg2.OperationalError as exc:
            logger.warning("Waiting for TimescaleDB (%s)...", exc)
            time.sleep(3)


def connect_kafka() -> KafkaConsumer:
    """Create a KafkaConsumer with retry while broker/topics initialize."""
    while True:
        try:
            consumer = KafkaConsumer(
                *TOPICS,
                bootstrap_servers=BOOTSTRAP_SERVERS.split(","),
                group_id="sentinel-storage-consumers",
                auto_offset_reset="latest",
                value_deserializer=lambda raw: json.loads(raw.decode("utf-8")),
            )
            logger.info("Subscribed to Kafka topics: %s", TOPICS)
            return consumer
        except NoBrokersAvailable:
            logger.warning("Kafka broker not ready at %s, retrying in 3s...", BOOTSTRAP_SERVERS)
            time.sleep(3)


def push_to_loki(event: dict) -> None:
    """Forward a log event to Loki's HTTP push endpoint."""
    ts_ns = str(int(time.time() * 1_000_000_000))
    payload = {
        "streams": [
            {
                "stream": {
                    "service": event.get("service", "unknown"),
                    "severity": event.get("severity", "INFO"),
                    "source": "kafka-consumer",
                },
                "values": [[ts_ns, json.dumps(event)]],
            }
        ]
    }
    try:
        requests.post(LOKI_PUSH_URL, json=payload, timeout=2.0)
    except requests.RequestException as exc:
        logger.debug("Loki push skipped/failed: %s", exc)


def write_to_timescale(conn, topic: str, payload: dict) -> None:
    """Persist consumed telemetry records into TimescaleDB hypertables."""
    ts = payload.get("timestamp") or datetime.now(timezone.utc).isoformat()
    service = payload.get("service", "unknown")

    with conn.cursor() as cur:
        if topic == "telemetry.metrics":
            cur.execute(
                """
                INSERT INTO telemetry_metrics (time, service, metric_name, metric_value, labels)
                VALUES (%s, %s, %s, %s, %s::jsonb)
                """,
                (
                    ts,
                    service,
                    payload.get("metric_name", "unknown_metric"),
                    float(payload.get("metric_value", 0.0)),
                    json.dumps(payload.get("labels", {})),
                ),
            )
        else:
            signal_type = "log" if topic == "telemetry.logs" else "trace"
            message = payload.get("message") or payload.get("span_name") or topic
            cur.execute(
                """
                INSERT INTO telemetry_events (time, service, signal_type, severity, message, payload)
                VALUES (%s, %s, %s, %s, %s, %s::jsonb)
                """,
                (
                    ts,
                    service,
                    signal_type,
                    payload.get("severity", "INFO"),
                    message,
                    json.dumps(payload),
                ),
            )


def run() -> None:
    db_conn = connect_timescale()
    consumer = connect_kafka()

    for msg in consumer:
        try:
            write_to_timescale(db_conn, msg.topic, msg.value)
            if msg.topic == "telemetry.logs":
                push_to_loki(msg.value)
            logger.info("Stored event from topic=%s service=%s", msg.topic, msg.value.get("service"))
        except Exception as exc:
            logger.error("Failed to process message from %s: %s", msg.topic, exc)


if __name__ == "__main__":
    run()
