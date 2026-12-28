# SentinelAI architecture

This document describes how SentinelAI is built, what each component guarantees, and
the methods used for detection, correlation, ranking and reporting. Decision records
with alternatives considered are in [IMPLEMENTATION_PLAN.md](./IMPLEMENTATION_PLAN.md).

## 1. Components

| Component | Process | Responsibility | Scales by |
|---|---|---|---|
| Ingestion gateway | `python -m app.ingest.server` | OTLP/HTTP (4318) and OTLP/gRPC (4317), key authentication, limits, payload validation, publish to Kafka | Adding instances behind the proxy |
| Kafka | `apache/kafka` (KRaft) | Durable buffer between ingestion and storage | Partitions / brokers |
| Telemetry writer | `python -m app.workers.telemetry_writer` | Decode, normalize, redact, idempotent write to PostgreSQL | Adding instances (one consumer group) |
| Pipeline worker | `python -m app.workers.pipeline` | Rollups, detection, correlation, ranking, evidence, reports, notifications, training, retention | Adding instances (advisory and row locks) |
| REST API | `uvicorn app.main:app` | Dashboard and API clients | Adding instances |
| Dashboard | nginx serving the built SPA, proxying `/api` | User interface | Static |
| PostgreSQL + pgvector | `pgvector/pgvector:pg16` | All durable state | Vertical; see section 12 |
| Redis | `redis:7` | Key cache, rate limits, usage counters (no durable data) | — |

The API, gateway and both workers are one Docker image started with different commands.

## 2. Data flow

```mermaid
sequenceDiagram
    participant App as Customer app (OTel SDK)
    participant GW as Ingestion gateway
    participant K as Kafka
    participant W as Telemetry writer
    participant PG as PostgreSQL
    participant P as Pipeline worker
    participant UI as API + dashboard

    App->>GW: OTLP export + x-sentinel-key
    GW->>GW: authenticate key (cache), rate limit, quota, size limits, parse OTLP
    GW->>K: produce (acks=all), key = project id
    K-->>GW: broker acknowledgement
    GW-->>App: 200 (only after the acknowledgement)
    W->>K: poll batch
    W->>W: decode, normalize timestamps, apply limits, redact
    W->>PG: upserts / ON CONFLICT DO NOTHING (one transaction)
    W->>K: commit offsets (after the database commit)
    loop every tick (5 s)
        P->>PG: recompute rollups for recent closed buckets
        P->>PG: detect on the newest closed bucket, reconcile anomalies
        P->>PG: correlate anomalies into incidents, update lifecycle
        P->>PG: rank causes, collect evidence, write report
        P->>PG: enqueue and deliver notifications
    end
    UI->>PG: tenant-scoped queries
```

### Trust boundary

Tenant identity comes only from the ingestion key. The gateway resolves the key to
`(organization, project, environment)` and writes those ids into Kafka message headers.
The writer takes scope from the headers and never from the payload, so a client cannot
address another tenant by forging resource attributes.

The OpenTelemetry Collector is on the customer side of this boundary. It cannot
authenticate dynamically issued per-tenant keys, so it is supported as a client (customers
may forward through their own Collector) rather than as SentinelAI's entry point. The
bundled demo uses a Collector in exactly that role.

## 3. Kafka

| Topic | Value | Key | Retention |
|---|---|---|---|
| `sentinel.otlp.traces.v1` | OTLP `ExportTraceServiceRequest` protobuf | project id | 24 h |
| `sentinel.otlp.metrics.v1` | OTLP `ExportMetricsServiceRequest` protobuf | project id | 24 h |
| `sentinel.otlp.logs.v1` | OTLP `ExportLogsServiceRequest` protobuf | project id | 24 h |
| `sentinel.events.v1` | JSON deployment / operational event | project id | 24 h |
| `sentinel.telemetry.dlq.v1` | Original message + `dlq_*` headers | original | 7 days |

Headers carry `schema` (`sentinel.otlp/1`), `signal`, `org_id`, `project_id`, `env_id`,
`max_series`, `received_ms`, `request_id`. A breaking contract change gets a new topic
suffix and schema string; the writer dead-letters schemas it does not know.

**Partitioning.** Keyed by project id: one project's telemetry stays ordered within a
partition and load spreads across projects. A single very large project is bounded by one
partition's throughput (documented limitation).

**Delivery semantics: at-least-once.** The gateway answers 200 only after the broker
acknowledged the message. The writer commits offsets only after its database transaction
commits. A crash between the two redelivers the batch; every write is an upsert or
`ON CONFLICT DO NOTHING` on a natural key, so redelivery changes nothing. SentinelAI does
not claim exactly-once processing.

| Failure | Behaviour |
|---|---|
| Undecodable payload or unknown schema | Sent to the dead-letter topic (flushed before offsets are committed); the rest of the batch is stored |
| Database unavailable, deadlock, serialization failure | Batch kept in memory, partitions paused, retried with exponential backoff up to 30 s, indefinitely; nothing is dead-lettered |
| Batch rejected by the database for another reason | Retried message by message to isolate the poison message, which is dead-lettered |
| Kafka not acknowledging | Gateway returns 503 with `Retry-After`; OTLP clients retry with backoff (backpressure reaches the client instead of an unbounded queue) |
| Writer shutdown (SIGTERM) | Finishes the current batch, commits, leaves the group cleanly |
| Redis unavailable | Gateway keeps accepting telemetry; rate limits and quotas are not enforced until it returns (fail-open by design, logged) |

Consumer lag, batch time, failures and dead letters are exported as Prometheus metrics and
shown on the System status page.

## 4. Storage

One PostgreSQL database holds everything durable. Schema changes go through Alembic
(`api/alembic/`); the partitioned telemetry tables are created with SQL from
`app/telemetry/schema.py`.

### Telemetry (range-partitioned by day)

| Table | Natural key (idempotency) | Notes |
|---|---|---|
| `spans` | `(env_id, trace_id, span_id, start_time)` | Kind, status, HTTP status, `is_error`, attributes, events |
| `logs` | `(env_id, log_id, ts)`; `log_id` is a hash of the record | GIN full-text index on the body; `signature_hash` for WARN and above |
| `metric_points` | `(series_id, ts)` | Value, and count/sum/buckets for histograms |
| `metric_series` | `(env_id, service, name, attrs_hash)` | Capped per environment by plan (cardinality limit) |

Daily partitions are created ahead of time and dropped after `MAX_RETENTION_DAYS`;
shorter per-plan retention is applied with bounded deletes. A default partition catches
out-of-range timestamps. The pipeline refreshes planner statistics periodically because
freshly created partitions have none (without them the span self-joins take seconds
instead of milliseconds).

### Derived (recomputed idempotently)

| Table | Contents |
|---|---|
| `service_stats` | Per service and bucket: requests, errors, p50/p95/p99, log and error-log counts |
| `service_edges` | Per caller → callee and bucket: calls, errors, duration |
| `metric_rollups` | Per series and bucket: count, avg, min, max, last, and a per-bucket `value` (increase for cumulative counters, mean of new observations for cumulative histograms) |
| `log_signatures` | Distinct WARN/ERROR message templates per service |

Each tick deletes and recomputes the last few closed buckets, so late-arriving data is
absorbed and reprocessing produces identical rows.

### Relational

Identity (`users`, `sessions`, `auth_tokens`, `organizations`, `memberships`,
`invitations`, `audit_logs`), tenancy (`projects`, `environments`, `environment_state`,
`services`, `api_keys`, `operational_events`), analysis (`anomalies`, `incidents`,
`incident_events`, `root_cause_candidates`, `evidence`, `investigation_reports`,
`feedback`, `runbooks`, `search_documents`, `fault_labels`), platform (`alert_rules`,
`notification_channels`, `notification_rules`, `notifications`,
`notification_deliveries`, `email_outbox`, `subscriptions`, `usage_records`,
`model_versions`, `worker_heartbeats`).

Every tenant-owned table carries `org_id`. Notable constraints: one open anomaly per
`(env_id, fingerprint)` (partial unique index), `(org_id, number)` unique for incidents,
`(incident_id, key)` unique for evidence, `(channel_id, dedupe_key)` unique for
deliveries, `(incident_id, dedupe_key)` unique for timeline entries.

## 5. Multi-tenancy

- Every REST route for tenant data is under `/api/v1/orgs/{org_id}/…`. The `OrgContext`
  dependency loads the caller's membership for that organization; a non-member gets the
  same 404 as for an organization that does not exist.
- Handlers never load a tenant row by id alone. `ctx.get(Model, id)` always adds
  `org_id = ctx.org.id`, so a guessed id from another tenant is a 404.
- Telemetry queries are bound to an environment that was verified to belong to the
  organization, and filter on `org_id` again in SQL.
- Hybrid search always filters by organization in SQL; there is no cross-organization
  search path.
- Roles (owner > admin > developer > viewer) are enforced by dependencies on the server.
- Tests create two organizations and attempt every read and write across them, both
  through the victim's path and through the attacker's own path with the victim's ids.

PostgreSQL row-level security is not used; it is listed as defence-in-depth future work.

## 6. Ingestion rules

| Rule | Value (default) |
|---|---|
| Request body | 4 MB; 16 MB after decompression (gzip/deflate; bounded inflate) |
| Formats | OTLP protobuf or OTLP JSON |
| Rate limit | Per key, requests per second, from the plan |
| Quota | Events per organization per month, from the plan |
| Attributes | 48 per span/log, values truncated at 512 characters, nesting depth 3 |
| Log body | 8,192 characters |
| Timestamps | Missing or more than 5 minutes in the future → receive time; older than 48 hours → dropped |
| Duplicates | Collapsed by natural key (see section 4) |
| Metric series | New series beyond the plan's per-environment limit are not created; their points are dropped and counted |
| Redaction | Sensitive attribute keys and secret/PII patterns in values and messages are replaced before storage (`app/security/redaction.py`) |

A changed `service.version` resource attribute is recorded as a deployment event.
Deployments, configuration changes, restarts, infrastructure changes and rollbacks can
also be reported to `POST /v1/events`.

## 7. Anomaly detection

Detection runs on closed buckets of `AGG_BUCKET_SECONDS`. A signal must breach for
`ANOMALY_PERSISTENCE_BUCKETS` consecutive buckets (default 2) to open an anomaly and stays
open, with hysteresis at half the threshold, until it has been normal for the cooldown.

| Detector | Signals | Method |
|---|---|---|
| Robust rolling baseline | error rate, p95 latency, error-log rate | Median and MAD over the previous `BASELINE_BUCKETS`; z-score threshold (4 ÷ sensitivity) plus a minimum absolute change and ratio. Buckets inside an already-open anomaly are excluded from the baseline so a long incident does not become normal |
| Cold-start thresholds | error rate ≥ 25 %, p95 ≥ 5 s | Used while a service has fewer than `MIN_BASELINE_BUCKETS` of history; labelled `cold_start_threshold` |
| Traffic baseline | request volume | Drop to ≤ 10 % of a steady baseline; spike ≥ 2× and 5σ |
| Metric baseline | Customer metrics whose names indicate resources, errors or waits | Same robust z-score, and the value must exceed everything in the baseline window. Supporting signals only |
| Alert rules | Any service signal or `metric:<name>` | User thresholds over N buckets |
| New error signature | WARN/ERROR log templates | A template first seen in the evaluated buckets that repeats |
| Isolation Forest | request rate, error rate, p50, p95, error-log rate | Per service, trained on that service's history excluding anomalous buckets; used only when no univariate signal fires |

Classification of what is *not* a failure:

- A traffic surge with proportionate latency and no errors is recorded as load
  (`traffic_spike`), as are resource metrics that rise with it.
- A service that stops receiving traffic because its callers are failing before they reach
  it is `upstream_starved`, unless the callers' requests *to it* are the ones failing.

Only failure anomalies on primary signals open incidents. Metric anomalies attach to an
ongoing incident as context; they never open, prolong or reopen one.

**False positives.** An engineer can mark an anomaly as a false positive, which closes it,
mutes that signal for a chosen time, and re-ranks the incident. Sensitivity and cooldown
are per-project settings.

**Why no LSTM/TCN.** A temporal neural model needs representative labelled history.
None exists yet, and training one on simulator output would only demonstrate fitting the
simulator. The registry, feature pipeline and promotion gate are in place for when real
data justifies it.

### Model lifecycle

Models are joblib artifacts on a volume with lifecycle state in `model_versions`
(`candidate → production → archived`, or `rejected`).

- **Isolation Forest (per service, automatic).** Trained on the service's own clean
  history with a fixed seed. The most recent 20 % is held out; a candidate that flags more
  than 5 % of it is rejected. It replaces a production model only if its hold-out flag rate
  is not worse, or the production model has drifted (population stability index above 0.25
  on current data).
- **Learned root-cause ranker (manual).** Built from stored candidate factor vectors
  labelled by fault-injection ground truth and engineer feedback, split by incident,
  gradient-boosted trees. It is registered as a candidate only if the blended ranking is
  not worse than the weighted baseline on held-out incidents, and is used only after a
  person promotes it. Rollback restores the previous model.

Dataset versions are content hashes; training is seeded.

## 8. Dependency graph

For each bucket, an edge `caller → callee` is recorded when a span's parent belongs to a
different service (confirmed edge). Outgoing client spans with no span from the callee
produce an inferred edge to `ext:<target>` from `peer.service`, `db.system`,
`server.address` and similar attributes; if that target is a known service the edge is
attributed to it. The API and the dependency map mark every node and edge as observed or
inferred. The graph feeds correlation (distance between services) and ranking
(who depends on whom).

## 9. Incident correlation

An unassigned failure anomaly joins an existing incident when it is within
`CORRELATION_WINDOW_SECONDS` of the incident's activity **and** related by one of: same
service; within two hops in the dependency graph; shared failing traces; same error
signature. Otherwise a primary anomaly opens a new incident. An anomaly that relates to
two active incidents merges them (the older one is kept; both timelines record it).

- **Duplicate suppression.** One open anomaly per signal by unique index; incidents are
  created only when nothing related exists; all steps run under a per-environment
  advisory lock.
- **Severity.** The highest anomaly severity, raised one level when three or more services
  are affected.
- **Lifecycle.** `open → acknowledged → investigating → resolved`, with reopen. When all
  primary signals recover the timeline records it; after a quiet period the incident
  resolves automatically (configurable per project). A recurrence within the reopen
  window reopens the incident instead of creating a new one.
- **Timeline.** Every transition, anomaly, analysis, note and feedback is an
  `incident_events` row.

## 10. Root-cause ranking

Candidates are the affected services, their dependencies within two hops, and any service
or external dependency where failing traces originate.

| Factor | Weight | Value |
|---|---|---|
| `error_origin` | 0.26 | Share of failing traces that start failing in this service. Judged per trace and service: a service that made a failing outbound call is a propagator; a service with errors and no failing outbound call is an origin. Calls that fail with no span from the callee are attributed to the callee when it serves nothing or several callers fail to reach it, otherwise to the caller |
| `dependency` | 0.18 | Share of affected services that depend on this one, reduced when one of its own dependencies is failing |
| `latency_origin` | 0.12 | Share of the growth in exclusive (self) span time versus the preceding window |
| `deployment` | 0.12 | A deployment or change shortly before the incident, decaying with age |
| `temporal` | 0.10 | How soon after the first failure this service failed (span end times) |
| `magnitude` | 0.08 | Largest anomaly score |
| `resource` | 0.06 | Resource-metric anomalies on the service |
| `logs` | 0.05 | Share of error logs, plus a new error signature |
| `history` | 0.03 | Confirmed root cause of similar past incidents |

The score is the weighted mean **over the factors for which the incident has data**, so a
missing data source lowers confidence rather than silently favouring another factor.
Every factor value and note is stored and shown.

**Uncertainty.** The result is marked uncertain, with reasons, when there are no traces,
no dependency edges between affected services, the leading score is below 0.40, the top
two are within 0.08, or the leading candidate is an uninstrumented dependency.

**Scores are not probabilities.** They order candidates. No calibration has been
performed, and the API, reports and UI say so.

The first ranking runs within seconds of detection; one more runs when telemetry that
arrived afterwards has settled.

## 11. Evidence, retrieval and reports

**Evidence** is collected per incident from stored data: the anomalies themselves, the
most frequent error-log patterns, example failing traces, slowest requests, deployments,
similar past incidents and matching runbooks. Each item gets a key (`E1`, `E2`, …).

**Hybrid retrieval** (`search_documents`): PostgreSQL full-text search and pgvector cosine
similarity (HNSW), each filtered by organization and optional project, environment, kind
and time, fused with reciprocal rank fusion and reranked on service match and agreement
between retrievers. Embeddings are `all-MiniLM-L6-v2` executed with ONNX Runtime
(`fastembed`), with a deterministic hashing embedder as an offline fallback; the model
name is stored with each vector and vectors from different models are never compared.
The model loads in the background; documents indexed before it is ready are re-embedded.

**Reports** are structured (`app/investigation/schema.py`): summary, severity, affected
services, symptoms, timeline, probable root cause, alternatives, uncertainty, mitigations,
verification steps. Claims carry evidence keys.

- A **deterministic report** is always produced from the ranking and evidence and is
  labelled as not LLM-generated.
- If an **LLM provider** is configured (Anthropic, or any OpenAI-compatible endpoint), a
  second pass runs once the incident has settled. Its output must match the schema; cited
  keys that do not exist are stripped; claims left without evidence are removed; a root
  cause without valid evidence, or naming a service that is not part of the incident,
  rejects the whole report and the deterministic one stands. The ranker's uncertainty
  cannot be removed by the model, and every mitigation is forced to "requires approval".
- **Prompt-injection defence.** Logs, traces and runbooks are passed as delimited data with
  markup neutralised, the system prompt declares them untrusted, the model has no tools,
  and the validator above is the control that matters: an injected instruction can at most
  cause a rejected report.
- **Cost controls.** Per-plan monthly limit on LLM investigations, output token cap,
  evidence item cap, timeout, bounded retries, one attempt per analysis, usage recorded.

SentinelAI never executes remediation. Mitigations are text for a person.

## 12. Scaling beyond one node

What the current design supports: several gateway instances; several writers in one
consumer group; several pipeline workers (locks prevent double work); read scaling of the
API. What it does not provide: a clustered PostgreSQL or Kafka configuration, or sharding
of telemetry. The expected next steps at higher volume are more Kafka partitions and
writers, moving raw telemetry to a store built for it (TimescaleDB or ClickHouse) behind
`app/telemetry/storage.py`, and read replicas for queries.

## 13. Observability of SentinelAI itself

- `/healthz` (liveness) and `/readyz` (dependencies) on the API and gateway.
- Structured JSON logs with request ids.
- Prometheus metrics on every component (`sentinel_*`): requests, ingest volume and
  rejections, producer queue, consumer lag, writer batches and failures, dead letters,
  gateway-to-storage delay, pipeline stage durations and errors, anomalies, incidents,
  investigations, notifications, database connections.
- Worker heartbeats in the database, shown on the System status page.
- The `monitoring` profile provides Prometheus alert rules and a Grafana dashboard.
