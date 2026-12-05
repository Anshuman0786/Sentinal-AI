# `ml/anomaly/` — Anomaly Detection (Placeholder)

> **Status:** Not implemented yet (scaffold only).

## Planned Responsibilities
- Read windowed metrics from TimescaleDB and log/trace features from Kafka (`telemetry.metrics`, `telemetry.logs`, `telemetry.traces`).
- Detect anomalous spikes, error bursts, and latency shifts (e.g., Z-score, EWMA, Isolation Forest).
- Group correlated anomalies into candidate incidents matching the `Incident` schema in [`docs/data-contracts.md`](../../docs/data-contracts.md).
