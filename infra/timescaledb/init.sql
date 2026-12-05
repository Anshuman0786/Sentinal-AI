-- Initialize TimescaleDB extension and starter telemetry tables
CREATE EXTENSION IF NOT EXISTS timescaledb;

CREATE TABLE IF NOT EXISTS telemetry_metrics (
    time TIMESTAMPTZ NOT NULL,
    service TEXT NOT NULL,
    metric_name TEXT NOT NULL,
    metric_value DOUBLE PRECISION NOT NULL,
    labels JSONB DEFAULT '{}'::jsonb
);

SELECT create_hypertable('telemetry_metrics', 'time', if_not_exists => TRUE);

CREATE TABLE IF NOT EXISTS telemetry_events (
    time TIMESTAMPTZ NOT NULL,
    service TEXT NOT NULL,
    signal_type TEXT NOT NULL,
    severity TEXT DEFAULT 'INFO',
    message TEXT NOT NULL,
    payload JSONB DEFAULT '{}'::jsonb
);

SELECT create_hypertable('telemetry_events', 'time', if_not_exists => TRUE);
