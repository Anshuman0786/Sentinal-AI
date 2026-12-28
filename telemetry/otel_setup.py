"""Configure OpenTelemetry traces, metrics, and logs over OTLP gRPC for a demo service."""

import logging
import os
import socket

from fastapi import FastAPI
from opentelemetry import metrics, trace
from opentelemetry._logs import set_logger_provider
from opentelemetry.exporter.otlp.proto.grpc._log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor, RequestInfo
from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

SERVICE_VERSION = os.getenv("SERVICE_VERSION", "1.3.0")
METRIC_EXPORT_INTERVAL_MS = int(os.getenv("METRIC_EXPORT_INTERVAL_MS", "5000"))


async def _name_callee(span: trace.Span, request: RequestInfo) -> None:
    """Name the callee on the client span, so a call that never connects still maps to a dependency."""
    host = request.url.host
    span.set_attribute("server.address", host)
    span.set_attribute("peer.service", host)


def setup_telemetry(
    app: FastAPI, service_name: str, *, instrument_httpx: bool = False
) -> tuple[trace.Tracer, metrics.Meter, logging.Logger]:
    """Initialize OTel tracing, metrics, and logging for a FastAPI app.

    The returned logger ships records through the OTel logging handler, so
    anything logged inside a span carries that span's trace and span ids.
    """
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://demo-collector:4317")
    resource = Resource.create(
        {
            "service.name": service_name,
            "service.version": SERVICE_VERSION,
            "service.instance.id": socket.gethostname(),
            "deployment.environment": os.getenv("ENVIRONMENT", "demo"),
        }
    )

    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint, insecure=True))
    )
    trace.set_tracer_provider(tracer_provider)

    metric_reader = PeriodicExportingMetricReader(
        OTLPMetricExporter(endpoint=endpoint, insecure=True),
        export_interval_millis=METRIC_EXPORT_INTERVAL_MS,
    )
    metrics.set_meter_provider(MeterProvider(resource=resource, metric_readers=[metric_reader]))

    logger_provider = LoggerProvider(resource=resource)
    logger_provider.add_log_record_processor(
        BatchLogRecordProcessor(OTLPLogExporter(endpoint=endpoint, insecure=True))
    )
    set_logger_provider(logger_provider)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
    )
    # httpx logs every request at INFO; the client spans already cover that.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logger = logging.getLogger(service_name)
    logger.addHandler(LoggingHandler(level=logging.INFO, logger_provider=logger_provider))

    FastAPIInstrumentor.instrument_app(app, excluded_urls="/health$,/fault")
    if instrument_httpx:
        # Propagates W3C traceparent on outgoing calls, which is what links
        # the services into one trace and one dependency graph.
        HTTPXClientInstrumentor().instrument(async_request_hook=_name_callee)

    return trace.get_tracer(service_name), metrics.get_meter(service_name), logger
