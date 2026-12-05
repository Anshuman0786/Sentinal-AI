"""
Kafka Producer Skeleton for SentinelAI.

Publishes sample telemetry events (metrics, logs, traces) into Kafka topics.
In production, the OpenTelemetry Collector or a dedicated agent feeds these topics.
"""

import argparse
import json
import os
import time
from datetime import datetime, timezone

from kafka import KafkaProducer

BOOTSTRAP_SERVERS = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "localhost:9092")


def build_sample_events() -> list[tuple[str, dict]]:
    """Return a batch of realistic sample telemetry payloads keyed by Kafka topic."""
    now = datetime.now(timezone.utc).isoformat()
    return [
        (
            "telemetry.metrics",
            {
                "timestamp": now,
                "service": "db-service",
                "metric_name": "db_pool_active_connections",
                "metric_value": 18.0,
                "labels": {"env": "demo", "pool": "primary"},
            },
        ),
        (
            "telemetry.logs",
            {
                "timestamp": now,
                "service": "payment",
                "severity": "WARN",
                "message": "Slow response from db-service (latency_ms=1420)",
                "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736",
            },
        ),
        (
            "telemetry.traces",
            {
                "timestamp": now,
                "service": "checkout",
                "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736",
                "span_name": "POST /checkout",
                "duration_ms": 1485.3,
                "status": "OK",
            },
        ),
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description="SentinelAI Kafka Telemetry Producer")
    parser.add_argument("--once", action="store_true", help="Publish one batch and exit")
    parser.add_argument("--interval", type=float, default=5.0, help="Seconds between batches")
    args = parser.parse_args()

    producer = KafkaProducer(
        bootstrap_servers=BOOTSTRAP_SERVERS.split(","),
        value_serializer=lambda v: json.dumps(v).encode("utf-8"),
    )
    print(f"Connected Kafka producer to {BOOTSTRAP_SERVERS}")

    try:
        while True:
            for topic, payload in build_sample_events():
                producer.send(topic, value=payload)
                print(f"[producer] sent to {topic}: {payload}")
            producer.flush()
            if args.once:
                break
            time.sleep(args.interval)
    finally:
        producer.close()


if __name__ == "__main__":
    main()
