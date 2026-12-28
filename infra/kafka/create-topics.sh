#!/bin/bash
# Creates SentinelAI topics idempotently. Topic names are versioned: a breaking
# payload change gets a new suffix instead of mutating an existing topic.
set -euo pipefail
BIN=/opt/kafka/bin/kafka-topics.sh
P="${TELEMETRY_PARTITIONS:-6}"

create() {
  "$BIN" --bootstrap-server "$BOOTSTRAP" --create --if-not-exists \
    --topic "$1" --partitions "$2" --replication-factor 1 \
    --config retention.ms="$3" --config max.message.bytes=6291456
}

create sentinel.otlp.traces.v1  "$P" 86400000
create sentinel.otlp.metrics.v1 "$P" 86400000
create sentinel.otlp.logs.v1    "$P" 86400000
create sentinel.events.v1       3    86400000
create sentinel.telemetry.dlq.v1 1   604800000
"$BIN" --bootstrap-server "$BOOTSTRAP" --list
