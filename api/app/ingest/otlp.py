"""OTLP request parsing: content negotiation, decompression limits and item counting."""

import base64
import binascii
import gzip
import json
import zlib

from google.protobuf import json_format
from google.protobuf.message import DecodeError, Message
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest, ExportLogsServiceResponse
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import (
    ExportMetricsServiceRequest,
    ExportMetricsServiceResponse,
)
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest, ExportTraceServiceResponse

REQUEST_TYPES: dict[str, type[Message]] = {
    "traces": ExportTraceServiceRequest,
    "metrics": ExportMetricsServiceRequest,
    "logs": ExportLogsServiceRequest,
}
RESPONSE_TYPES: dict[str, type[Message]] = {
    "traces": ExportTraceServiceResponse,
    "metrics": ExportMetricsServiceResponse,
    "logs": ExportLogsServiceResponse,
}
_HEX_ID_FIELDS = {"traceId", "spanId", "parentSpanId", "trace_id", "span_id", "parent_span_id"}


class PayloadError(ValueError):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def decompress(body: bytes, encoding: str, max_bytes: int) -> bytes:
    """Inflate a request body without letting a small payload expand past `max_bytes`."""
    encoding = encoding.strip().lower()
    if encoding in ("", "identity"):
        return body
    if encoding not in ("gzip", "deflate"):
        raise PayloadError(f"Unsupported Content-Encoding: {encoding}", 415)
    try:
        inflater = zlib.decompressobj(16 + zlib.MAX_WBITS if encoding == "gzip" else zlib.MAX_WBITS)
        data = inflater.decompress(body, max_bytes + 1)
    except (zlib.error, gzip.BadGzipFile) as exc:
        raise PayloadError("Request body is not valid compressed data") from exc
    if len(data) > max_bytes or inflater.unconsumed_tail:
        raise PayloadError("Decompressed payload exceeds the size limit", 413)
    return data


def _hex_ids_to_base64(node):
    """OTLP/JSON encodes trace and span ids as hex; protobuf JSON expects base64."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key in _HEX_ID_FIELDS and isinstance(value, str) and value:
                try:
                    node[key] = base64.b64encode(binascii.unhexlify(value)).decode()
                except (binascii.Error, ValueError) as exc:
                    raise PayloadError(f"{key} is not a hex string") from exc
            else:
                _hex_ids_to_base64(value)
    elif isinstance(node, list):
        for item in node:
            _hex_ids_to_base64(item)
    return node


def parse(signal: str, body: bytes, content_type: str) -> Message:
    """Validate the payload against the OTLP schema and return the request message."""
    message = REQUEST_TYPES[signal]()
    media = content_type.split(";")[0].strip().lower()
    try:
        if media == "application/json":
            json_format.ParseDict(_hex_ids_to_base64(json.loads(body)), message, ignore_unknown_fields=True)
        elif media in ("application/x-protobuf", "application/protobuf", ""):
            message.ParseFromString(body)
        else:
            raise PayloadError(f"Unsupported Content-Type: {media}", 415)
    except (DecodeError, json_format.ParseError, json.JSONDecodeError, UnicodeDecodeError, RecursionError) as exc:
        raise PayloadError(f"Payload is not a valid OTLP {signal} request") from exc
    return message


def count_items(signal: str, message: Message) -> int:
    """Number of spans, log records or metric data points in a request."""
    if signal == "traces":
        return sum(len(ss.spans) for rs in message.resource_spans for ss in rs.scope_spans)
    if signal == "logs":
        return sum(len(sl.log_records) for rl in message.resource_logs for sl in rl.scope_logs)
    total = 0
    for rm in message.resource_metrics:
        for sm in rm.scope_metrics:
            for metric in sm.metrics:
                kind = metric.WhichOneof("data")
                if kind:
                    total += len(getattr(metric, kind).data_points)
    return total


def success_body(signal: str, content_type: str) -> tuple[bytes, str]:
    if content_type.split(";")[0].strip().lower() == "application/json":
        return b"{}", "application/json"
    return RESPONSE_TYPES[signal]().SerializeToString(), "application/x-protobuf"
