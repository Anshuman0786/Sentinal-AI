# SentinelAI Streaming Pipeline

Kafka producer and consumer skeleton in Python.

## Topics
- `telemetry.metrics` — Service metrics (latency, error rate, DB pool saturation)
- `telemetry.logs` — Structured application logs
- `telemetry.traces` — Distributed trace span summaries

## How It Works
- `consumer.py` runs inside Docker (`docker compose up`) and consumes messages from Kafka, writing metrics/events to **TimescaleDB** and forwarding log events to **Loki**.
- `producer.py` can be run manually to push sample events into Kafka and verify end-to-end ingestion:

```bash
# Inside the streaming container or a local virtualenv:
python producer.py --once
```
