# Integration guide

This guide is for a developer who wants to send telemetry from an application to SentinelAI. SentinelAI accepts standard OpenTelemetry Protocol (OTLP) traces, metrics and logs. There is no SentinelAI SDK or agent: you configure the OpenTelemetry tooling you already use with an endpoint and a key.

The instructions here match what the dashboard shows on its Integrations page (`dashboard/src/lib/snippets.ts`) and the runnable applications in [`examples/`](examples/README.md).

Related documents: [API_DOCUMENTATION.md](API_DOCUMENTATION.md) (ingestion API reference), [DEPLOYMENT.md](DEPLOYMENT.md) (running SentinelAI), [SECURITY.md](SECURITY.md).

## What was actually run

Read this before relying on a language section.

| Path | Status |
| --- | --- |
| Python (`examples/python-fastapi`) | Run by the team. The example started under `opentelemetry-instrument` and exported traces, metrics and logs with the `x-sentinel-key` header. See the caveat below. |
| Node.js (`examples/node-express`) | Run by the team. The example started with `node --require ./tracing.js app.js` and exported traces, metrics and logs. See the caveat below. |
| OpenTelemetry Collector | The demo Collector configuration (`infra/otel/otel-collector-config.yaml`) forwards the bundled demo services' telemetry to the gateway with the same exporter settings. `examples/otel-collector/collector.yaml` passes the Collector's `validate` command. |
| Java, Go, .NET | **Not run.** These sections follow the standard OpenTelemetry configuration for each language. Treat them as a starting point. |

The Python and Node.js example apps were run against a live stack with a real ingestion key: their services, versions, traces, logs with trace ids and metrics appeared in SentinelAI (see [`examples/README.md`](examples/README.md)). Java, Go and .NET were not run.

## Concepts

| Term | Meaning |
| --- | --- |
| Organization | The tenant. Users, projects, incidents and plan limits belong to an organization. Your first organization is created when you register. |
| Project | One system you want to observe, for example "Shop API". A project is created with three environments. |
| Environment | A deployment stage of a project: `production`, `staging`, `development`, or one you add (up to 10 per project). Telemetry, service maps, baselines and incidents are separate per environment. |
| Ingestion key | A secret that starts with `snt_`. Each key belongs to exactly one project and environment. Whatever is sent with a key is stored in that environment; the payload cannot choose a different one. |
| Service | Whatever your telemetry reports as the `service.name` resource attribute. Services are discovered from telemetry; you do not register them. |

Ingestion keys are shown once, when created or rotated, and stored as a hash. If you lose one, rotate it or create a new one.

Roles matter for onboarding: creating projects and keys and running the connection test require the `developer` role or higher. A `viewer` can read the instructions but not create a key.

## Onboarding through the dashboard

1. **Register.** Open the dashboard (locally `http://localhost:3000`) and create an account. Registration creates your organization and opens the Integrations page.
2. **Create a project.** Enter a project name and select **Create project**. The environments `production`, `staging` and `development` are created with it.
3. **Pick the environment** you are about to instrument in the environment selector. The **Connection status** panel shows `Waiting for first event`.
4. **Create an ingestion key** with **Create key for …**. Copy the key now; it cannot be shown again. The configuration snippets on the page are filled in with it.
5. **Instrument your application** using the tab for your language. The same content is in the sections below.
6. **Confirm telemetry arrives.** Start the application and make a few requests. The status changes to `Receiving telemetry` when the first event is stored. **Run connection test** checks the ingestion path independently of your application.

Keys are managed afterwards on the API keys page: rotate (with a grace period during which the old key keeps working) or revoke.

## The five standard environment variables

Every language section uses the same standard OpenTelemetry variables. Replace the endpoint with the one shown on your Integrations page and `<INGEST_KEY>` with your key.

```bash
export OTEL_EXPORTER_OTLP_ENDPOINT="http://localhost:4318"
export OTEL_EXPORTER_OTLP_PROTOCOL="http/protobuf"
export OTEL_EXPORTER_OTLP_HEADERS="x-sentinel-key=<INGEST_KEY>"
export OTEL_SERVICE_NAME="my-service"
export OTEL_RESOURCE_ATTRIBUTES="service.version=1.0.0"
```

| Variable | Purpose |
| --- | --- |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | Base URL of the ingestion gateway. Do not append `/v1/traces`; exporters add the signal path. |
| `OTEL_EXPORTER_OTLP_PROTOCOL` | `http/protobuf`. OTLP/JSON and OTLP/gRPC are also accepted by the gateway. |
| `OTEL_EXPORTER_OTLP_HEADERS` | Carries the key as the `x-sentinel-key` header. `Authorization: Bearer <key>` is accepted as an alternative. |
| `OTEL_SERVICE_NAME` | The name the service appears under. Telemetry without a service name is stored as `unknown_service`. |
| `OTEL_RESOURCE_ATTRIBUTES` | Set `service.version` from your build (release tag or commit). A changed version is recorded as a deployment. |

From inside a container, `localhost` is the container itself. Use a host name that resolves to SentinelAI, for example `http://host.docker.internal:4318` (on Linux add `--add-host=host.docker.internal:host-gateway`).

## Python

Zero-code instrumentation for FastAPI, Flask, Django and most Python libraries. Traces, metrics and logs are exported.

Install:

```bash
pip install opentelemetry-distro opentelemetry-exporter-otlp opentelemetry-instrumentation-logging
opentelemetry-bootstrap -a install
```

Configure:

```bash
export OTEL_EXPORTER_OTLP_ENDPOINT="http://localhost:4318"
export OTEL_EXPORTER_OTLP_PROTOCOL="http/protobuf"
export OTEL_EXPORTER_OTLP_HEADERS="x-sentinel-key=<INGEST_KEY>"
export OTEL_SERVICE_NAME="my-service"
export OTEL_RESOURCE_ATTRIBUTES="service.version=1.0.0"
export OTEL_LOGS_EXPORTER="otlp"
```

Run:

```bash
opentelemetry-instrument uvicorn app:app --host 0.0.0.0 --port 8080
```

Notes:

- Traces and metrics are exported by default. `OTEL_LOGS_EXPORTER=otlp` adds standard-library `logging` records, which are captured by the `opentelemetry-instrumentation-logging` package. Records logged while a request is handled carry its trace and span ids.
- Do **not** set `OTEL_PYTHON_LOGGING_AUTO_INSTRUMENTATION_ENABLED` with current OpenTelemetry Python releases. With the versions pinned in `examples/python-fastapi/requirements.txt` the SDK reports it as no longer supported and no logs are exported.
- Do not use `uvicorn --reload` or `--workers` under `opentelemetry-instrument`; the instrumentation is not applied to the child processes they start.
- Runnable example with pinned versions: [`examples/python-fastapi/`](examples/python-fastapi/README.md) (run with Python 3.12).

## Node.js

Auto-instrumentation for Express, Fastify, `http`, `pg`, `redis` and more through the OpenTelemetry Node SDK.

Install:

```bash
npm install @opentelemetry/sdk-node @opentelemetry/auto-instrumentations-node \
  @opentelemetry/exporter-trace-otlp-proto @opentelemetry/exporter-metrics-otlp-proto \
  @opentelemetry/exporter-logs-otlp-proto
```

Configure with the [five variables](#the-five-standard-environment-variables).

Run:

```bash
node --require ./tracing.js app.js
```

`tracing.js` starts the SDK with OTLP exporters for traces, metrics and logs and must be loaded with `--require` before the application, so that libraries are patched before they are first loaded. Copy it from [`examples/node-express/tracing.js`](examples/node-express/tracing.js); it contains no endpoint, key or service name, because the exporters read the environment variables.

Notes:

- If the endpoint is unreachable the application keeps serving and telemetry is dropped. Set `OTEL_LOG_LEVEL=debug` to see export errors.
- The example uses `pino` for logging; the pino instrumentation forwards each record and adds trace ids.
- Runnable example: [`examples/node-express/`](examples/node-express/README.md) (run with Node.js 26; `package.json` asks for Node.js 20 or newer).

## Java

Not run by the team. The OpenTelemetry Java agent instruments Spring Boot and most JVM frameworks without code changes.

Download:

```bash
curl -L -o opentelemetry-javaagent.jar \
  https://github.com/open-telemetry/opentelemetry-java-instrumentation/releases/latest/download/opentelemetry-javaagent.jar
```

Configure with the [five variables](#the-five-standard-environment-variables).

Run:

```bash
java -javaagent:./opentelemetry-javaagent.jar -jar app.jar
```

## Go

Not run by the team. Go needs explicit SDK setup. Use the OTLP/HTTP exporters; they read the standard environment variables.

Install:

```bash
go get go.opentelemetry.io/otel \
  go.opentelemetry.io/otel/sdk \
  go.opentelemetry.io/otel/exporters/otlp/otlptrace/otlptracehttp \
  go.opentelemetry.io/otel/exporters/otlp/otlpmetric/otlpmetrichttp \
  go.opentelemetry.io/contrib/instrumentation/net/http/otelhttp
```

Configure with the [five variables](#the-five-standard-environment-variables).

Code:

```go
exporter, err := otlptracehttp.New(ctx) // endpoint, headers and protocol come from the environment
tp := sdktrace.NewTracerProvider(sdktrace.WithBatcher(exporter))
otel.SetTracerProvider(tp)
handler := otelhttp.NewHandler(mux, "http.server")
```

This fragment sets up traces only. Use `otelhttp` on outgoing HTTP clients as well so that trace context is propagated; without it the dependency map cannot connect your services.

## .NET

Not run by the team. OpenTelemetry for ASP.NET Core.

Install:

```bash
dotnet add package OpenTelemetry.Extensions.Hosting
dotnet add package OpenTelemetry.Exporter.OpenTelemetryProtocol
dotnet add package OpenTelemetry.Instrumentation.AspNetCore
dotnet add package OpenTelemetry.Instrumentation.Http
```

Configure with the [five variables](#the-five-standard-environment-variables).

Code:

```csharp
builder.Services.AddOpenTelemetry()
    .WithTracing(t => t.AddAspNetCoreInstrumentation().AddHttpClientInstrumentation().AddOtlpExporter())
    .WithMetrics(m => m.AddAspNetCoreInstrumentation().AddOtlpExporter());
builder.Logging.AddOpenTelemetry(o => o.AddOtlpExporter());
```

## Existing OpenTelemetry Collector

If you already run a Collector, add SentinelAI as an exporter. Applications keep sending OTLP to the Collector and need no changes and no key. Any OTLP-compatible source works this way.

```yaml
exporters:
  otlphttp/sentinel:
    endpoint: http://localhost:4318
    compression: gzip
    headers:
      x-sentinel-key: <INGEST_KEY>

service:
  pipelines:
    traces:  { receivers: [otlp], processors: [batch], exporters: [otlphttp/sentinel] }
    metrics: { receivers: [otlp], processors: [batch], exporters: [otlphttp/sentinel] }
    logs:    { receivers: [otlp], processors: [batch], exporters: [otlphttp/sentinel] }
```

gRPC alternative (use the gRPC endpoint shown on the Integrations page; locally `localhost:4317`):

```yaml
exporters:
  otlp/sentinel:
    endpoint: localhost:4317
    headers:
      x-sentinel-key: <INGEST_KEY>
```

Notes:

- The local gateway does not use TLS. The Collector's `otlp` gRPC exporter expects TLS by default, so a plaintext local endpoint needs `tls: { insecure: true }` in that exporter. This is standard Collector behaviour and was not exercised by the team; the demo uses the `otlphttp` exporter.
- A key is bound to one project and environment. If one Collector serves several environments, define one exporter per key and route to them from separate pipelines.
- A complete configuration with memory limiting, batching, retry and a bounded queue is in [`examples/otel-collector/collector.yaml`](examples/otel-collector/README.md).

## Reporting deployments

Deployments and configuration changes are weighed during root-cause analysis. There are two ways to report them.

**Automatically.** When the `service.version` resource attribute of a service changes, SentinelAI records a `deployment` event for that service. The first version seen for a new service is not an event.

**Explicitly, from CI/CD:**

```bash
curl -X POST http://localhost:4318/v1/events \
  -H "x-sentinel-key: <INGEST_KEY>" \
  -H "Content-Type: application/json" \
  -d '{"kind": "deployment", "service": "my-service", "version": "1.4.0",
       "description": "Release 1.4.0", "idempotency_key": "deploy-1.4.0"}'
```

`kind` is one of `deployment`, `config_change`, `restart`, `infra_change`, `rollback`. Use `idempotency_key` so that a retried CI job does not record the event twice. The full field list is in [API_DOCUMENTATION.md](API_DOCUMENTATION.md#deployment-and-change-events).

## What SentinelAI derives from your telemetry

Telemetry is aggregated into fixed time buckets (`AGG_BUCKET_SECONDS`: 15 seconds in the local Compose stack, 60 seconds in the production overlay). Detection runs on closed buckets.

### Requests

A span counts as a handled request if its kind is `SERVER` or `CONSUMER`, or if it is a root span (it has no parent). Per service and bucket, SentinelAI computes request count, error count and p50, p95 and p99 duration from those spans.

Client and internal spans are stored and shown in trace views but do not count as requests.

### Errors

A span is an error if either is true:

- its status code is `ERROR`;
- its HTTP status attribute (`http.response.status_code`, or the older `http.status_code`) is 500 or higher.

HTTP 4xx responses are not errors unless the span status says so.

A log record counts as an error log when its severity number is 17 (`ERROR`) or higher. If a record has no severity number, the severity text is mapped (`WARN`/`WARNING`, `ERROR`, `CRITICAL`/`FATAL`, and so on); a record with neither is treated as `INFO`.

Log records of severity `WARN` and above are also reduced to a template (numbers, ids, timestamps and quoted strings are masked) so that repeated messages share one signature. A new `ERROR` or `FATAL` signature that appears at least 5 times within the detection window on a service that already has history is reported as an anomaly.

### Dependency map

Edges come from traces.

| Edge type | How it is found | Shown as |
| --- | --- | --- |
| Observed | A span whose parent span, in the same trace, belongs to a different service | Solid edge between two instrumented services |
| Inferred | A `CLIENT` span that has no child span in another service. The target is named from the first of these attributes that is present: `peer.service`, `db.system.name`, `db.system`, `messaging.system`, `server.address`, `net.peer.name`, `http.host`. | Unobserved dependency (databases, third-party APIs, or a service that is down or not instrumented) |

If the inferred target's host name equals the name of a service that is instrumented, the edge is merged into that service instead of appearing as a separate node.

Observed edges require trace context to propagate between your services. Use OpenTelemetry HTTP and messaging client instrumentation so the `traceparent` header is forwarded.

### Anomalies

Each signal is compared with a rolling baseline of the service's own recent history (by default the previous 120 buckets) using the median and a robust spread estimate. A deviation must persist for 2 consecutive buckets (`ANOMALY_PERSISTENCE_BUCKETS`) before an anomaly opens.

| Signal | Source | Can open an incident on its own |
| --- | --- | --- |
| `error_rate` | Request spans. Needs at least 3 requests in a bucket to compute a rate, and at least 2 errors in each evaluated bucket to fire. | Yes |
| `latency_p95` | Request spans | Yes |
| `log_error_rate` | Error logs per bucket | Yes |
| `traffic_drop` | Request volume falls to 10% or less of a steady baseline | Yes |
| `traffic_spike` | Request volume at least doubles and is far above baseline | No. Labelled as load, not failure. Higher latency during a spike with no errors is also labelled as load. |
| `log_signature:<hash>` | New error message template (see above) | Yes |
| `rule:<id>` | An alert rule you defined | Yes |
| `multivariate` | Isolation Forest over request rate, error rate, p50, p95 and error-log rate. Used only once a model has been trained and promoted for the service. | Yes |
| `metric:<name>` | Your own metrics (see below) | No. Attached to a related incident as supporting evidence. |

Until a service has 20 buckets of history (`MIN_BASELINE_BUCKETS`), static cold-start thresholds are used instead of the baseline: an error rate of 25% or more, or a p95 of 5000 ms or more, for 2 consecutive buckets. With 15-second buckets that is about 5 minutes of traffic before baselines apply; with 60-second buckets, about 20 minutes.

### Metrics watched for anomalies

All metrics you send are stored and can be charted. Only metrics whose **name** contains one of the following fragments (case-insensitive) are evaluated for anomalies:

```text
cpu  mem  heap  pool  connection  queue  lag  backlog  depth  disk  gc  thread
saturat  utiliz  usage  error  fail  exception  timeout  reject  retry
latency  duration  wait
```

At most 200 distinct (service, metric name) pairs per environment are evaluated. Series of one metric with different attribute sets are combined per service before evaluation. A metric anomaly needs a deviation of at least 5 robust standard deviations and a value at least 1.25 times the baseline.

How metric types are interpreted per bucket:

| OTLP type | Per-bucket value |
| --- | --- |
| Gauge, non-monotonic sum | Average |
| Monotonic sum, cumulative | Increase during the bucket (counter resets are handled) |
| Monotonic sum, delta | Total during the bucket |
| Histogram, cumulative | Mean of the observations recorded during the bucket |
| Exponential histogram, summary | Stored as count and sum; evaluated by mean |

To alert on a metric that does not match the name list, or to use a fixed threshold, create an alert rule with signal `metric:<name>`.

### Incidents and root cause

Anomalies in one environment that start within the correlation window (`CORRELATION_WINDOW_SECONDS`, default 600) are grouped into one incident when they are on the same service, on services within two hops of each other in the dependency map, share an error signature, or share failing traces. Candidate root-cause services are ranked on explainable factors: where failing traces originate, position in the dependency graph, which service's own processing time grew, recent deployments, onset order, deviation size, resource metrics, error-log share and confirmed causes of similar past incidents. Ranking scores order candidates; they are not calibrated probabilities. The quality of the ranking depends directly on trace coverage: without traces that connect the affected services, the incident is marked uncertain.

## Limits and normalisation

Values are defaults. An operator can change them; see [DEPLOYMENT.md](DEPLOYMENT.md#environment-variables).

### Request limits

| Limit | Default |
| --- | --- |
| Export size as sent | 4 MiB |
| Export size after decompression | 16 MiB |
| Encodings | OTLP protobuf or JSON; `gzip` or `deflate` compression |
| Requests per second per key | By plan: Free 100, Pro 500, Enterprise 2000 |
| Telemetry items per month per organization | By plan: Free 3,000,000; Pro 200,000,000; Enterprise unlimited |

### Content limits

Content over a limit is truncated or dropped silently; the export still succeeds. Operators can see drop counts in the `sentinel_writer_dropped_total` metric.

| Item | Rule |
| --- | --- |
| Attributes per span, log record or resource | First 48 kept |
| Attribute key | Truncated to 128 characters |
| String attribute value | Truncated to 512 characters |
| Array or map attribute value | First 32 elements; nesting deeper than 3 levels becomes `<nested>` |
| Bytes attribute value | Replaced by `<N bytes>` |
| Span events | First 8 per span, 12 attributes each |
| Span name | 255 characters |
| Span status message | 1000 characters |
| Log body | 8192 characters; a structured body is stored as JSON text |
| Service name / version | 128 / 64 characters |
| Metric name / unit | 255 / 32 characters |
| Attributes per metric series | First 12 kept |
| Span with a trace id that is not 16 bytes or a span id that is not 8 bytes | Dropped |
| Metric point with a non-finite value (NaN, ±Inf) | Dropped |

### Timestamps

| Case | Handling |
| --- | --- |
| Timestamp missing or zero | The time the gateway received the request is used |
| More than 300 seconds in the future | Replaced by the receive time |
| More than 48 hours in the past | The item is dropped |
| Log record without `time_unix_nano` | `observed_time_unix_nano` is used |
| Span without an end time | Duration is stored as 0 |

Keep host clocks synchronised. Aggregates for the most recent 4 buckets are recomputed on every pipeline pass, so data that arrives a little late is still counted; data that arrives later than that is stored and visible in logs and traces but does not change earlier aggregates.

### Metric series cardinality

A metric series is the combination of service, metric name and attribute set. Each environment may hold a limited number of series, set by the plan: Free 2,000; Pro 20,000; Enterprise 100,000. When the limit is reached, new series are not created and their data points are dropped; existing series keep working. Avoid unbounded attribute values such as user ids or request ids on metrics.

### De-duplication

Delivery inside SentinelAI is at-least-once, and stored telemetry is de-duplicated so that a redelivery or an exporter retry does not create duplicates.

| Signal | Identity |
| --- | --- |
| Span | Environment, trace id, span id and start time |
| Log record | A hash of environment, service, timestamp, severity, body, trace and span id, and attributes |
| Metric point | Series and timestamp |
| Event | `idempotency_key`, or `kind` + `service` + `version` + `occurred_at` when no key is given |

One consequence: two log records that are identical in every one of those fields, including the timestamp, are stored once.

## Sensitive data

SentinelAI redacts common secret and personal-data patterns before telemetry is stored. **Redaction is best-effort pattern matching. It reduces accidental exposure; it is not a guarantee.** The responsibility for not sending sensitive data stays with the sender.

### Do not send

- Passwords, API keys, session tokens or `Authorization` header values
- Payment card numbers, bank details, government identifiers
- Personal data you are not permitted to process (names, emails, addresses, health data)
- Request or response bodies that may contain any of the above

Configure your instrumentation not to capture request and response bodies or sensitive headers.

### What is redacted

Redaction is applied to attribute values (resource, span, span event, log and event attributes), log bodies, span names, span status messages and event descriptions.

| Match | Replacement |
| --- | --- |
| Attribute whose **key** contains (case-insensitive) `password`, `passwd`, `passphrase`, `pwd`, `secret`, `token`, `authorization`, `api_key`/`api-key`/`apikey`, `cookie`, `credential`, `private_key`, `session_id`, `ssn`, `credit_card`, `card_number`, `cvv` or `x-sentinel-key`. The match is a substring match, so unrelated keys such as `passenger_count` are also redacted. | The whole value becomes `[REDACTED]` |
| `Bearer`, `Basic` or `Token` followed by a credential | The credential becomes `[REDACTED]` |
| JSON Web Tokens | `[REDACTED]` |
| `password=…`, `secret: …`, `token=…`, `api_key=…`, `access_key=…`, `auth=…` in free text and query strings | The value becomes `[REDACTED]` |
| Credentials embedded in a URL (`scheme://user:pass@host`) | `scheme://[REDACTED]@host` |
| AWS access key ids, `sk_live_…`/`pk_test_…`-style keys, SentinelAI keys (`snt_…`), GitHub tokens (`ghp_…` and similar) | `[REDACTED]` |
| Email addresses | `[EMAIL]` |
| US social security numbers in `NNN-NN-NNNN` form | `[SSN]` |
| 13 to 19 digit sequences that pass the Luhn check | `[CARD]` |

### What is not redacted

- Attribute keys, service names, metric names and units are stored as sent.
- Non-string attribute values (numbers, booleans) are stored as sent unless the key matches.
- Names, postal addresses, phone numbers, free-form identifiers and any secret that does not match a pattern above.

## Verifying the connection

**Connection status panel** (Integrations page). Shows `Waiting for first event`, `Receiving telemetry` or `No recent telemetry` for the selected environment, with first and last event times. `Receiving telemetry` means something was stored within the last 5 minutes. The page refreshes every few seconds.

**Connection test** (Integrations page, `developer` role). Sends a real OTLP log record through the ingestion gateway using a temporary key and reports three stages:

| Stage | Meaning when it fails |
| --- | --- |
| `key_issued` | A temporary key could not be created |
| `gateway_accepted` | The API could not reach the ingestion gateway, or the gateway rejected the request |
| `stored` | The gateway accepted the record but it was not stored within 15 seconds; the telemetry writer or Kafka is not working |

The test exercises SentinelAI's own path. It does not prove that your application can reach the endpoint or that its key is correct.

**From your application.** After a few requests, check the Services page for your service name, the Traces page for a request, and the Logs page for a log line. The Live telemetry page shows the most recent spans and logs.

**From the command line.** A quick way to test endpoint and key without an SDK is the `curl` example in [API_DOCUMENTATION.md](API_DOCUMENTATION.md#5-send-a-trace-as-otlpjson).

## Troubleshooting

### By HTTP status from the ingestion endpoint

| Status | Cause | Fix |
| --- | --- | --- |
| `401` | The key is missing, mistyped, expired or revoked, or its project was archived | Send the key as the `x-sentinel-key` header (or `Authorization: Bearer`). Each key works for one project and environment. Check that `OTEL_EXPORTER_OTLP_HEADERS` has the form `x-sentinel-key=<key>` with no quotes inside the value. |
| `400` | The body is not a valid OTLP request for that path | Check that traces go to `/v1/traces`, metrics to `/v1/metrics`, logs to `/v1/logs`, and that the `Content-Type` matches the encoding |
| `413` | A single export is larger than 4 MiB as sent or 16 MiB decompressed | Lower the exporter's batch size |
| `415` | The payload is not OTLP protobuf or JSON, or uses an unsupported compression | Use `http/protobuf`, optionally with gzip |
| `429` | The per-key request rate or the organization's monthly telemetry quota was exceeded | Exporters retry rate limits automatically. For the quota, check the Usage & plan page. |
| `503` | SentinelAI could not accept the data (its Kafka broker did not acknowledge) | Exporters retry automatically. If it persists, it is an operator issue. |

### By symptom

| Symptom | Likely cause and fix |
| --- | --- |
| Connection refused or timeout | The exporter cannot reach the ingestion endpoint. From containers, `localhost` points at the container itself; use the host or service name that resolves to SentinelAI. |
| Requests succeed but nothing appears | Check that the environment selected in the dashboard is the key's environment, that timestamps are not older than 48 hours, and that the System status page shows the telemetry writer running. |
| Services appear but there is no dependency map | Trace context is not propagating between services. Use OpenTelemetry HTTP client instrumentation so the `traceparent` header is forwarded. |
| Everything shows as `unknown_service` | `OTEL_SERVICE_NAME` (or the `service.name` resource attribute) is not set. |
| Traces and metrics arrive but no logs (Python) | Set `OTEL_LOGS_EXPORTER=otlp`, install `opentelemetry-instrumentation-logging`, and make sure `OTEL_PYTHON_LOGGING_AUTO_INSTRUMENTATION_ENABLED` is not set. |
| No telemetry from a Python app run with `--reload` or `--workers` | The instrumentation is not applied to child processes. Run a single process under `opentelemetry-instrument`. |
| A metric is charted but never produces anomalies | Its name does not match the [watched list](#metrics-watched-for-anomalies), or it has too little history. Add an alert rule with signal `metric:<name>`. |
| Some metric series are missing | The environment reached its series limit. Remove high-cardinality attributes. |
| No anomalies during the first minutes | Baselines need 20 buckets of history. Before that only the cold-start thresholds apply. |
| A value shows as `[REDACTED]`, `[EMAIL]` or `[CARD]` | It matched a redaction pattern. This is expected; see [Sensitive data](#sensitive-data). |
| Deployment not shown | `service.version` did not change, or it is the first version seen for that service. Report it explicitly with `POST /v1/events`. |
