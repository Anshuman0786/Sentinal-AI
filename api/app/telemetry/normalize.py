"""Convert OTLP protobuf requests into rows for storage.

This is where schema limits, timestamp normalization and redaction are applied,
so nothing unbounded or sensitive-looking reaches the database.
"""

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from opentelemetry.proto.common.v1.common_pb2 import AnyValue, KeyValue

from app.config import settings
from app.security.redaction import redact_attributes, redact_text
from app.telemetry.signatures import signature_of

UNKNOWN_SERVICE = "unknown_service"
SEVERITY_NAMES = ((21, "FATAL"), (17, "ERROR"), (13, "WARN"), (9, "INFO"), (5, "DEBUG"), (1, "TRACE"))
SEVERITY_BY_TEXT = {"TRACE": 1, "DEBUG": 5, "INFO": 9, "NOTICE": 10, "WARN": 13, "WARNING": 13, "ERROR": 17, "CRITICAL": 21, "FATAL": 21}
SPAN_KIND_SERVER, SPAN_KIND_CONSUMER = 2, 5
STATUS_ERROR = 2
MAX_SPAN_EVENTS = 8
MAX_SERIES_ATTRIBUTES = 12


@dataclass
class Scope:
    """Tenant scope taken from Kafka headers (set by the gateway, never by the payload)."""

    org_id: str
    project_id: str
    env_id: str
    max_series: int = 2000


@dataclass
class Batch:
    spans: list[dict] = field(default_factory=list)
    logs: list[dict] = field(default_factory=list)
    points: list[dict] = field(default_factory=list)  # carry a `series` descriptor until ids are resolved
    events: list[dict] = field(default_factory=list)
    services: dict[tuple[str, str], dict] = field(default_factory=dict)  # (env_id, name) -> info
    signatures: dict[tuple[str, str], dict] = field(default_factory=dict)  # (env_id, hash) -> info
    env_times: dict[str, dict] = field(default_factory=dict)  # env_id -> scope ids + min/max event time
    dropped: dict[str, int] = field(default_factory=dict)

    def drop(self, reason: str, n: int = 1) -> None:
        self.dropped[reason] = self.dropped.get(reason, 0) + n

    def __len__(self) -> int:
        return len(self.spans) + len(self.logs) + len(self.points) + len(self.events)


def _any_value(value: AnyValue, depth: int = 0):
    kind = value.WhichOneof("value")
    if kind is None:
        return None
    if kind == "string_value":
        return value.string_value[: settings.max_attribute_value_length]
    if kind in ("bool_value", "int_value", "double_value"):
        return getattr(value, kind)
    if kind == "bytes_value":
        return f"<{len(value.bytes_value)} bytes>"
    if depth >= 3:
        return "<nested>"
    if kind == "array_value":
        return [_any_value(v, depth + 1) for v in value.array_value.values[:32]]
    return {kv.key: _any_value(kv.value, depth + 1) for kv in value.kvlist_value.values[:32]}


def attributes_to_dict(attrs, limit: int | None = None) -> dict:
    limit = limit or settings.max_attribute_count
    out: dict = {}
    for kv in attrs:
        if len(out) >= limit:
            break
        if isinstance(kv, KeyValue) and kv.key:
            out[kv.key[:128]] = _any_value(kv.value)
    return redact_attributes(out)


def _body_text(value: AnyValue) -> str:
    converted = _any_value(value)
    if converted is None:
        return ""
    text = converted if isinstance(converted, str) else json.dumps(converted, default=str)
    return text[: settings.max_log_body_length]


def _normalize_time(nanos: int, received: datetime, batch: Batch) -> datetime | None:
    """Missing or far-future timestamps become the receive time; very old data is dropped."""
    if not nanos:
        return received
    try:
        ts = datetime.fromtimestamp(nanos / 1e9, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return received
    if ts > received + timedelta(seconds=settings.max_future_skew_seconds):
        return received
    if ts < received - timedelta(hours=settings.max_ingest_lag_hours):
        batch.drop("too_old")
        return None
    return ts


def _resource(resource, scope: Scope, batch: Batch, seen: datetime) -> tuple[str, dict]:
    attrs = attributes_to_dict(resource.attributes)
    service = str(attrs.get("service.name") or UNKNOWN_SERVICE)[:128]
    key = (scope.env_id, service)
    info = batch.services.setdefault(key, {**_scope_ids(scope), "name": service, "version": None, "attributes": {}, "seen": seen})
    info["seen"] = max(info["seen"], seen)
    if attrs.get("service.version"):
        info["version"] = str(attrs["service.version"])[:64]
    info["attributes"] = {k: v for k, v in attrs.items() if k.startswith(("service.", "deployment.", "telemetry.sdk.", "host.name", "k8s."))}
    return service, attrs


def _scope_ids(scope: Scope) -> dict:
    return {"org_id": scope.org_id, "project_id": scope.project_id, "env_id": scope.env_id}


def _mark_env(batch: Batch, scope: Scope, ts: datetime) -> None:
    state = batch.env_times.setdefault(scope.env_id, {**_scope_ids(scope), "first": ts, "last": ts})
    state["first"], state["last"] = min(state["first"], ts), max(state["last"], ts)


def normalize_traces(request, scope: Scope, received: datetime, batch: Batch) -> None:
    for rs in request.resource_spans:
        service, resource_attrs = _resource(rs.resource, scope, batch, received)
        for ss in rs.scope_spans:
            for span in ss.spans:
                if len(span.trace_id) != 16 or len(span.span_id) != 8:
                    batch.drop("invalid_span_id")
                    continue
                start = _normalize_time(span.start_time_unix_nano, received, batch)
                if start is None:
                    continue
                duration_ms = max(0.0, (span.end_time_unix_nano - span.start_time_unix_nano) / 1e6) if span.end_time_unix_nano and span.start_time_unix_nano else 0.0
                attrs = attributes_to_dict(span.attributes)
                http_status = attrs.get("http.response.status_code", attrs.get("http.status_code"))
                http_status = int(http_status) if isinstance(http_status, (int, float)) or (isinstance(http_status, str) and http_status.isdigit()) else None
                is_error = span.status.code == STATUS_ERROR or (http_status is not None and http_status >= 500)
                if resource_attrs.get("service.version"):
                    attrs.setdefault("service.version", resource_attrs["service.version"])
                events = [
                    {"name": e.name[:128], "attributes": attributes_to_dict(e.attributes, 12)}
                    for e in span.events[:MAX_SPAN_EVENTS]
                ]
                batch.spans.append(
                    {
                        **_scope_ids(scope),
                        "trace_id": span.trace_id.hex(),
                        "span_id": span.span_id.hex(),
                        "parent_span_id": span.parent_span_id.hex() if span.parent_span_id else None,
                        "service": service,
                        "name": redact_text(span.name)[:255] or "unnamed",
                        "kind": span.kind,
                        "start_time": start,
                        "end_time": start + timedelta(milliseconds=duration_ms),
                        "duration_ms": duration_ms,
                        "status": span.status.code,
                        "status_message": redact_text(span.status.message)[:1000] or None,
                        "http_status": http_status,
                        "is_error": is_error,
                        "attributes": attrs,
                        "events": events or None,
                    }
                )
                _mark_env(batch, scope, start)


def normalize_logs(request, scope: Scope, received: datetime, batch: Batch) -> None:
    for rl in request.resource_logs:
        service, _ = _resource(rl.resource, scope, batch, received)
        for sl in rl.scope_logs:
            for record in sl.log_records:
                ts = _normalize_time(record.time_unix_nano or record.observed_time_unix_nano, received, batch)
                if ts is None:
                    continue
                number = record.severity_number or SEVERITY_BY_TEXT.get(record.severity_text.upper(), 9)
                severity = next(name for floor, name in SEVERITY_NAMES if number >= floor)
                body = redact_text(_body_text(record.body))
                attrs = attributes_to_dict(record.attributes)
                trace_id = record.trace_id.hex() if len(record.trace_id) == 16 else None
                span_id = record.span_id.hex() if len(record.span_id) == 8 else None
                signature_hash = None
                if number >= 13:  # WARN and above get a template signature
                    signature_hash, template = signature_of(service, body)
                    sig = batch.signatures.setdefault(
                        (scope.env_id, signature_hash),
                        {**_scope_ids(scope), "service": service, "signature_hash": signature_hash, "template": template,
                         "sample": body[:1000], "severity": severity, "first": ts, "last": ts},
                    )
                    sig["first"], sig["last"] = min(sig["first"], ts), max(sig["last"], ts)
                # Deterministic id: a redelivered record hashes to the same row.
                digest = hashlib.blake2b(
                    "\x00".join((scope.env_id, service, str(record.time_unix_nano or record.observed_time_unix_nano), str(number), body, trace_id or "", span_id or "", json.dumps(attrs, sort_keys=True, default=str))).encode(),
                    digest_size=16,
                ).digest()
                batch.logs.append(
                    {
                        **_scope_ids(scope),
                        "log_id": uuid.UUID(bytes=digest),
                        "ts": ts,
                        "service": service,
                        "severity_number": number,
                        "severity": severity,
                        "body": body,
                        "trace_id": trace_id,
                        "span_id": span_id,
                        "signature_hash": signature_hash,
                        "attributes": attrs,
                    }
                )
                _mark_env(batch, scope, ts)


def _series(scope: Scope, service: str, metric, kind: str, attrs: dict, *, monotonic: bool = False, cumulative: bool = False) -> dict:
    attrs = {k: (v if isinstance(v, (str, int, float, bool)) else json.dumps(v, default=str)) for k, v in list(attrs.items())[:MAX_SERIES_ATTRIBUTES]}
    attrs_hash = hashlib.md5(json.dumps(attrs, sort_keys=True, default=str).encode(), usedforsecurity=False).hexdigest()
    return {
        **_scope_ids(scope), "service": service, "name": metric.name[:255], "kind": kind, "unit": metric.unit[:32],
        "monotonic": monotonic, "cumulative": cumulative, "attributes": attrs, "attrs_hash": attrs_hash,
        "max_series": scope.max_series,
    }


def normalize_metrics(request, scope: Scope, received: datetime, batch: Batch) -> None:
    for rm in request.resource_metrics:
        service, _ = _resource(rm.resource, scope, batch, received)
        for sm in rm.scope_metrics:
            for metric in sm.metrics:
                kind = metric.WhichOneof("data")
                if not kind or not metric.name:
                    continue
                data = getattr(metric, kind)
                cumulative = getattr(data, "aggregation_temporality", 0) == 2
                for point in data.data_points:
                    ts = _normalize_time(point.time_unix_nano, received, batch)
                    if ts is None:
                        continue
                    attrs = attributes_to_dict(point.attributes, MAX_SERIES_ATTRIBUTES)
                    row = {"env_id": scope.env_id, "ts": ts, "count": None, "sum": None, "buckets": None}
                    if kind in ("gauge", "sum"):
                        value_kind = point.WhichOneof("value")
                        if value_kind is None:
                            continue
                        row["value"] = float(getattr(point, value_kind))
                        row["series"] = _series(scope, service, metric, kind, attrs, monotonic=kind == "sum" and data.is_monotonic, cumulative=kind == "sum" and cumulative)
                    elif kind in ("histogram", "exponential_histogram", "summary"):
                        count, total = int(point.count), float(point.sum)
                        row.update(value=total / count if count else 0.0, count=count, sum=total)
                        if kind == "histogram" and point.bucket_counts:
                            row["buckets"] = {"bounds": list(point.explicit_bounds), "counts": [int(c) for c in point.bucket_counts]}
                        row["series"] = _series(scope, service, metric, "histogram", attrs, cumulative=cumulative)
                    else:
                        continue
                    if row["value"] != row["value"] or row["value"] in (float("inf"), float("-inf")):
                        batch.drop("non_finite_value")
                        continue
                    batch.points.append(row)
                    _mark_env(batch, scope, ts)


def normalize_event(payload: dict, scope: Scope, received: datetime, batch: Batch) -> None:
    occurred = datetime.fromisoformat(payload["occurred_at"]) if payload.get("occurred_at") else received
    if occurred.tzinfo is None:
        occurred = occurred.replace(tzinfo=UTC)
    dedupe = payload.get("idempotency_key") or hashlib.md5(
        json.dumps([payload.get("kind"), payload.get("service"), payload.get("version"), occurred.isoformat()], default=str).encode(),
        usedforsecurity=False,
    ).hexdigest()
    batch.events.append(
        {
            **_scope_ids(scope), "id": uuid.uuid4(), "kind": payload["kind"], "service": payload.get("service"),
            "version": payload.get("version"), "description": redact_text(payload.get("description") or ""),
            "attributes": redact_attributes(payload.get("attributes") or {}), "source": "api",
            "dedupe_key": str(dedupe)[:96], "occurred_at": occurred,
        }
    )
    _mark_env(batch, scope, received)
