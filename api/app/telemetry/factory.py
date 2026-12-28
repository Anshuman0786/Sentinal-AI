"""Builders for OTLP requests.

Used by the dashboard connection test, the test-suite and the benchmark load
generator. Customer applications use real OpenTelemetry SDKs instead.
"""

import os
import time

from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import ExportMetricsServiceRequest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from opentelemetry.proto.common.v1.common_pb2 import AnyValue, KeyValue


def _kv(key: str, value) -> KeyValue:
    if isinstance(value, bool):
        return KeyValue(key=key, value=AnyValue(bool_value=value))
    if isinstance(value, int):
        return KeyValue(key=key, value=AnyValue(int_value=value))
    if isinstance(value, float):
        return KeyValue(key=key, value=AnyValue(double_value=value))
    return KeyValue(key=key, value=AnyValue(string_value=str(value)))


def _set_resource(resource, service: str, version: str | None) -> None:
    resource.attributes.append(_kv("service.name", service))
    if version:
        resource.attributes.append(_kv("service.version", version))


def now_ns() -> int:
    return time.time_ns()


def new_trace_id() -> bytes:
    return os.urandom(16)


def new_span_id() -> bytes:
    return os.urandom(8)


def add_span(
    request: ExportTraceServiceRequest,
    service: str,
    name: str,
    *,
    trace_id: bytes | None = None,
    span_id: bytes | None = None,
    parent_span_id: bytes | None = None,
    start_ns: int | None = None,
    duration_ms: float = 20.0,
    kind: int = 2,
    error: bool = False,
    http_status: int | None = None,
    attributes: dict | None = None,
    version: str | None = None,
    status_message: str = "",
) -> tuple[bytes, bytes]:
    """Append a span under a resource for `service`. Returns (trace_id, span_id)."""
    rs = next((r for r in request.resource_spans if any(a.key == "service.name" and a.value.string_value == service for a in r.resource.attributes)), None)
    if rs is None:
        rs = request.resource_spans.add()
        _set_resource(rs.resource, service, version)
        rs.scope_spans.add()
    span = rs.scope_spans[0].spans.add()
    span.trace_id = trace_id or new_trace_id()
    span.span_id = span_id or new_span_id()
    if parent_span_id:
        span.parent_span_id = parent_span_id
    span.name, span.kind = name, kind
    span.start_time_unix_nano = start_ns or now_ns()
    span.end_time_unix_nano = span.start_time_unix_nano + int(duration_ms * 1e6)
    if error:
        span.status.code = 2
        span.status.message = status_message
    if http_status is not None:
        span.attributes.append(_kv("http.response.status_code", http_status))
    for key, value in (attributes or {}).items():
        span.attributes.append(_kv(key, value))
    return span.trace_id, span.span_id


def add_log(
    request: ExportLogsServiceRequest,
    service: str,
    body: str,
    *,
    severity_number: int = 9,
    ts_ns: int | None = None,
    trace_id: bytes | None = None,
    span_id: bytes | None = None,
    attributes: dict | None = None,
) -> None:
    rl = next((r for r in request.resource_logs if any(a.key == "service.name" and a.value.string_value == service for a in r.resource.attributes)), None)
    if rl is None:
        rl = request.resource_logs.add()
        _set_resource(rl.resource, service, None)
        rl.scope_logs.add()
    record = rl.scope_logs[0].log_records.add()
    record.time_unix_nano = ts_ns or now_ns()
    record.severity_number = severity_number
    record.body.string_value = body
    if trace_id:
        record.trace_id = trace_id
    if span_id:
        record.span_id = span_id
    for key, value in (attributes or {}).items():
        record.attributes.append(_kv(key, value))


def add_gauge(
    request: ExportMetricsServiceRequest,
    service: str,
    name: str,
    value: float,
    *,
    ts_ns: int | None = None,
    unit: str = "",
    attributes: dict | None = None,
) -> None:
    rm = next((r for r in request.resource_metrics if any(a.key == "service.name" and a.value.string_value == service for a in r.resource.attributes)), None)
    if rm is None:
        rm = request.resource_metrics.add()
        _set_resource(rm.resource, service, None)
        rm.scope_metrics.add()
    metric = rm.scope_metrics[0].metrics.add()
    metric.name, metric.unit = name, unit
    point = metric.gauge.data_points.add()
    point.time_unix_nano = ts_ns or now_ns()
    point.as_double = float(value)
    for key, val in (attributes or {}).items():
        point.attributes.append(_kv(key, val))
