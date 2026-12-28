# SentinelAI — Implementation Plan and Architecture Decisions

This document records what the first release candidate builds, in what order, and why
each architectural choice was made. Live progress is tracked in
[PROJECT_STATUS.md](./PROJECT_STATUS.md).

## Starting point (repository audit, 2026-12-28)

| Area | State found | Decision |
|---|---|---|
| `api/` FastAPI app | Working JWT login, 3 hardcoded demo users, 3 mock incidents seeded at startup, no tenancy, tables created with `create_all` | Keep FastAPI + SQLAlchemy; replace auth, models and seed with real multi-tenant implementation and Alembic migrations |
| `dashboard/` React + Vite | Polished pixel/glass design system (2.7k lines CSS, custom icons, logo, charts, themes), 3 pages reading mock-seeded API | Preserve the design system and components; extend to the full application |
| `telemetry/` demo services | Working 3-service chain with OTel SDK and fault toggles; `otel_setup.py` duplicated 4 times | Keep as the isolated demo environment; deduplicate; add more fault scenarios |
| `streaming/` | Skeleton producer of 3 hardcoded sample events and a consumer writing to TimescaleDB/Loki with auto-commit | Replace with real producers/consumers inside the backend package |
| `ml/`, `retrieval/` | README placeholders only | Remove placeholders; real modules live in `api/app/` |
| `infra/` | Collector exports to Prometheus/Loki only (not Kafka); Loki config had an invalid key (fixed locally, uncommitted) | Collector re-pointed at the authenticated ingest gateway; Loki/Grafana/Prometheus moved to an optional profile |
| Tests, CI, migrations | None | Added |

## Architecture decision records

**ADR-1 — One PostgreSQL instance for relational data, telemetry, full-text and vectors.**
The scaffold ran PostgreSQL *and* TimescaleDB *and* Loki. Three stores for overlapping
data make tenant isolation, retention, backup and local resource use harder. Telemetry
tables (`spans`, `logs`, `metric_points`) use native declarative range partitioning by
day; retention is enforced by dropping partitions and per-plan deletes. `pgvector`
serves embeddings and PostgreSQL full-text search serves keyword retrieval. TimescaleDB,
Loki, OpenSearch and Qdrant were evaluated and not adopted: none is required at the
target scale (about 1k events/s on one node) and each adds an extra system to isolate per
tenant. The scale-out path (Timescale/ClickHouse for telemetry) is documented in
ARCHITECTURE.md. Existing Docker volumes from the scaffold are left untouched; the new
stack uses a new Compose project name and its own volumes.

**ADR-2 — Authenticated ingest gateway in front of Kafka; the OTel Collector is a client.**
The OpenTelemetry Collector cannot authenticate dynamically issued per-tenant keys, so it
cannot be the trust boundary. SentinelAI exposes standard OTLP/HTTP (`/v1/traces`,
`/v1/metrics`, `/v1/logs`, protobuf or JSON, gzip) and OTLP/gRPC endpoints on its own
gateway, which authenticates the project key, applies size limits, rate limits and
quotas, validates the payload, and produces to Kafka. Customers may send directly from
SDKs or through their own Collector (config provided). The bundled demo applications go
through a Collector that forwards to the gateway with a key, exactly like a customer.

**ADR-3 — Kafka carries validated OTLP protobuf; workers normalize.**
Topics are versioned (`sentinel.otlp.traces.v1`, ...), keyed by project id. The gateway
stays thin; a consumer group decodes, redacts, applies limits and writes idempotently
(`ON CONFLICT DO NOTHING` on natural keys), committing offsets only after the database
transaction commits. Delivery is at-least-once; replay safety comes from idempotent
writes, not from exactly-once claims. Undecodable messages go to a dead-letter topic;
infrastructure failures pause and retry instead of dead-lettering.

**ADR-4 — Analysis pipeline is a scheduled worker over durable state, not a second stream.**
Rollups, detection, correlation, RCA, investigation and notifications run in a pipeline
worker that operates on closed time buckets stored in PostgreSQL. Every step is an
idempotent upsert keyed by natural identifiers (bucket, anomaly fingerprint, delivery
dedupe key) and guarded by per-environment advisory locks, so restarts and replays do
not duplicate incidents. Investigations and notification deliveries use database-backed
queues (`FOR UPDATE SKIP LOCKED`) with retry and backoff.

**ADR-5 — Server-side sessions, not long-lived JWTs.**
Opaque session tokens are stored hashed, expire, slide, and can be revoked individually
or all at once. Browsers get an `HttpOnly` cookie plus a double-submit CSRF token; API
clients may use the same token as a bearer credential. Passwords use Argon2id.

**ADR-6 — Explainable detection and ranking first; learned models are gated.**
Detection combines configurable thresholds, robust rolling baselines (median/MAD
z-scores) and a per-service Isolation Forest once enough history exists; cold-start
services fall back to conservative thresholds and are labelled as such. Root-cause
ranking starts as an explainable weighted model over temporal order, magnitude,
dependency position, trace error origin, deployments, resource signals, logs and
history. A learned ranker can be trained from fault-injection labels and engineer
feedback, but only a model that passes a quality gate and is explicitly promoted is
used. No LSTM/TCN is trained: there is no real dataset that would justify one.

**ADR-7 — Embeddings via ONNX (fastembed) instead of PyTorch.**
`sentence-transformers/all-MiniLM-L6-v2` runs through ONNX Runtime on CPU (about 90 MB),
avoiding a multi-gigabyte PyTorch install on a 16 GB laptop. A deterministic hashing
embedder is the fallback when the model cannot be loaded; the embedding model name is
stored with every vector. MLflow and DVC were evaluated and not adopted: a small
database-backed model registry with content-hashed datasets covers versioning,
promotion and rollback without another service.

**ADR-8 — LLM is optional and never trusted.**
A provider interface supports Anthropic, any OpenAI-compatible endpoint (including a
local Ollama), and none. A deterministic evidence-based report is always generated and
labelled as non-LLM. LLM output must validate against a schema and cite only evidence
IDs that were supplied; otherwise the deterministic report stands.

## Phases

1. Audit, decisions, environment — **this document**
2. Schema, migrations, authentication, authorization, multi-tenancy
3. Onboarding, API keys, OTLP ingestion gateway
4. Kafka pipeline, telemetry storage, rollups, retention
5. Anomaly detection, dependency graph, incident correlation
6. Root-cause ranking, evidence retrieval, investigation reports
7. Frontend application
8. Notifications, usage metering, plans
9. Model lifecycle, fault injection, evaluation, benchmarks
10. Security hardening, observability, deployment, documentation
