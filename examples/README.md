# Integration examples

Standalone applications that send telemetry to SentinelAI using only standard
OpenTelemetry packages. None of them import anything from this repository or
contain SentinelAI-specific code: the connection is configured entirely with
the standard environment variables.

```bash
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
OTEL_EXPORTER_OTLP_HEADERS=x-sentinel-key=<INGEST_KEY>
OTEL_SERVICE_NAME=<your-service-name>
OTEL_RESOURCE_ATTRIBUTES=service.version=<version>
```

An ingest key belongs to one project and environment. Create one in the
dashboard and use it in place of `<INGEST_KEY>`.

| Example | What it shows |
| --- | --- |
| [`python-fastapi/`](python-fastapi/) | FastAPI app with zero-code instrumentation (`opentelemetry-instrument`): traces, metrics, logs |
| [`node-express/`](node-express/) | Express app with the OpenTelemetry Node SDK and auto-instrumentations: traces, metrics, logs |
| [`otel-collector/`](otel-collector/) | Forwarding from an existing OpenTelemetry Collector with one `otlphttp` exporter |

Both applications expose the same endpoints (`POST /orders`, `GET /orders/{id}`,
`GET /stock/{sku}`, `GET /health`, and `GET /fail` to produce errors on purpose).

## Verification status

What was actually run, and what was not.

**python-fastapi** (Python 3.12, versions pinned in `requirements.txt`)

- Verified: the pinned requirements install into a clean virtualenv; the app
  starts under `opentelemetry-instrument`; with the five variables above plus
  `OTEL_LOGS_EXPORTER=otlp`, a local OTLP/HTTP test receiver got protobuf
  traces (server and client spans in one trace, `GET /fail` with status
  ERROR), metrics (including `orders_created_total`) and logs carrying trace
  ids, all with the `x-sentinel-key` header.
- Verified: against a closed port the app keeps serving and logs export warnings.
- Verified: against a running SentinelAI gateway with a made-up key, all three
  exporters received HTTP 401, so endpoint, paths and header reach the gateway.
- Verified: ingestion with a real key against a running SentinelAI stack. The service, its version, traces, error logs carrying trace ids and HTTP metrics appeared in the API.
- Not verified: the `Dockerfile` build.
- Note: `OTEL_PYTHON_LOGGING_AUTO_INSTRUMENTATION_ENABLED=true` does not work
  with these versions (see the example's README).

**node-express** (Node.js 26, npm 12, versions pinned in `package.json`)

- Verified: `npm install`; `node --check` on both files; the app starts with
  `node --require ./tracing.js app.js`; the same local test receiver got
  traces (server and `fetch` client spans in one trace), metrics and pino logs
  with trace ids, with the `x-sentinel-key` header; SIGTERM flushes and exits 0.
- Verified: against a closed port the app keeps serving and does not crash.
- Verified: against a running SentinelAI gateway with a made-up key, exports
  were rejected with 401 Unauthorized.
- Verified: ingestion with a real key against a running SentinelAI stack (Node.js 26). The service, its version, traces, INFO and ERROR logs carrying trace ids and runtime metrics appeared in the API.
- Not verified: Node.js versions other than 26.

**otel-collector** (`otel/opentelemetry-collector-contrib:0.109.0`)

- Verified: `collector.yaml` passes `validate`. The demo's Collector
  configuration (`infra/otel/otel-collector-config.yaml`), which uses the same
  exporter settings, forwarded traces, metrics and logs received over
  OTLP/gRPC to a local test receiver as gzip-compressed protobuf with the
  `x-sentinel-key` header.
- Verified indirectly: the bundled demo Collector (`infra/otel/otel-collector-config.yaml`, same exporter settings) forwards to the gateway with a real key in the demo profile.
- Not verified: this exact `collector.yaml` file running against a gateway with a real key.
