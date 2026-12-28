# Node.js / Express example

A small orders API instrumented with the OpenTelemetry Node SDK.

- `tracing.js` starts the SDK with auto-instrumentations and OTLP (protobuf
  over HTTP) exporters for traces, metrics and logs. It holds no endpoint, key
  or service name: the exporters read the standard `OTEL_*` environment
  variables.
- `app.js` is a plain Express app. It uses `pino` for logs (the pino
  instrumentation forwards each record and adds `trace_id` / `span_id`) and the
  OpenTelemetry API for one custom counter.

Nothing here is specific to SentinelAI.

## Run

Verified with Node.js 26 and npm 12; `package.json` asks for Node.js 20 or newer.

```bash
npm install

export OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
export OTEL_EXPORTER_OTLP_HEADERS=x-sentinel-key=<INGEST_KEY>
export OTEL_SERVICE_NAME=orders-api
export OTEL_RESOURCE_ATTRIBUTES=service.version=1.0.0

npm start            # node --require ./tracing.js app.js
```

`tracing.js` must be loaded with `--require` (before `app.js`) so that Express,
`http`, `fetch` and `pino` are patched before the app loads them.

If the endpoint is unreachable the app keeps serving and telemetry is dropped
silently. Set `OTEL_LOG_LEVEL=debug` to see export errors.

## Generate some telemetry

```bash
curl -X POST localhost:8080/orders -H 'content-type: application/json' -d '{"sku":"widget","quantity":2}'
curl -X POST localhost:8080/orders -H 'content-type: application/json' -d '{"sku":"gizmo"}'   # 409 + warn log
curl localhost:8080/orders/<id>
curl localhost:8080/fail                                                                       # 500 + error log
```

| Endpoint | What it produces |
| --- | --- |
| `POST /orders` | server span, an outbound `fetch` client span to `GET /stock/:sku` on the same process, the `orders_created_total` counter, an info log |
| `GET /orders/:id` | server span |
| `GET /fail` | server span with status ERROR and HTTP 500, an error log |
| `GET /health` | server span |

Set `PORT` to listen on a port other than 8080.

## Deployments

A new value of `service.version` in `OTEL_RESOURCE_ATTRIBUTES` is picked up as
a deployment automatically. Set it from your build (a release tag or commit).
