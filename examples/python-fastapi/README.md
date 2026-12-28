# Python / FastAPI example

A small orders API instrumented with OpenTelemetry **zero-code instrumentation**.
`app.py` contains no telemetry setup and nothing specific to SentinelAI: the
`opentelemetry-instrument` launcher reads the standard `OTEL_*` environment
variables and exports traces, metrics and logs over OTLP/HTTP.

## Run

Verified with Python 3.12.

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

export OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
export OTEL_EXPORTER_OTLP_HEADERS=x-sentinel-key=<INGEST_KEY>
export OTEL_SERVICE_NAME=orders-api
export OTEL_RESOURCE_ATTRIBUTES=service.version=1.0.0
export OTEL_LOGS_EXPORTER=otlp        # also export Python `logging` records

opentelemetry-instrument uvicorn app:app --port 8080
```

Traces and metrics are exported by default; `OTEL_LOGS_EXPORTER=otlp` adds
logs. Records logged while a request is being handled carry that request's
trace and span ids.

> **Logs and SDK versions.** With the versions pinned here, standard-library
> logs are captured by the `opentelemetry-instrumentation-logging` package, and
> `OTEL_PYTHON_LOGGING_AUTO_INSTRUMENTATION_ENABLED` must **not** be set (the SDK
> prints "no longer supported" and no logs are exported if it is). On older
> OpenTelemetry Python releases that predate this change, set
> `OTEL_PYTHON_LOGGING_AUTO_INSTRUMENTATION_ENABLED=true` instead.

Do not use `uvicorn --reload` or `--workers` under `opentelemetry-instrument`;
the instrumentation is not applied to the child processes they spawn.

## Generate some telemetry

```bash
curl -X POST localhost:8080/orders -H 'content-type: application/json' -d '{"sku":"widget","quantity":2}'
curl -X POST localhost:8080/orders -H 'content-type: application/json' -d '{"sku":"gizmo"}'   # 409 + WARNING log
curl localhost:8080/orders/<id>
curl localhost:8080/fail                                                                       # 500 + ERROR log
```

| Endpoint | What it produces |
| --- | --- |
| `POST /orders` | server span, an outbound `httpx` client span to `GET /stock/{sku}` on the same process, the `orders_created_total` counter, an INFO log |
| `GET /orders/{id}` | server span |
| `GET /fail` | server span with status ERROR and HTTP 500, an ERROR log |
| `GET /health` | server span |

If the app listens on a port other than 8080, set `PORT` to match so the
stock lookup reaches it.

## Docker

```bash
docker build -t orders-api .
docker run --rm -p 8080:8080 \
  -e OTEL_EXPORTER_OTLP_ENDPOINT=http://host.docker.internal:4318 \
  -e OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf \
  -e OTEL_EXPORTER_OTLP_HEADERS=x-sentinel-key=<INGEST_KEY> \
  -e OTEL_SERVICE_NAME=orders-api \
  -e OTEL_RESOURCE_ATTRIBUTES=service.version=1.0.0 \
  --add-host=host.docker.internal:host-gateway \
  orders-api
```

## Deployments

A new value of `service.version` in `OTEL_RESOURCE_ATTRIBUTES` is picked up as
a deployment automatically. Set it from your build (a release tag or commit).
