# SentinelAI — Autonomous AI Reliability & Incident Investigation Platform

SentinelAI is a multi-tenant AIOps platform. Applications send OpenTelemetry traces,
metrics and logs; SentinelAI stores them, learns each service's normal behaviour,
detects anomalies, groups related anomalies into incidents, ranks probable root causes
with the evidence behind them, and writes a structured investigation report.

> **Status: release candidate.** The complete customer journey works end to end and is
> covered by automated tests (see [Verification](#verification)). It has **not** been
> independently security-audited or operated at production scale. Read
> [Known limitations](#known-limitations) and the pre-production checklist in
> [DEPLOYMENT.md](./DEPLOYMENT.md) before putting real customer data in it.

## What it does

| Step | What happens | Where |
|---|---|---|
| Sign up | Email + password account; the first organization is created with it | `api/app/routers/auth.py` |
| Organize | Organizations → projects → environments, with owner / admin / developer / viewer roles | `api/app/routers/orgs.py`, `projects.py` |
| Connect | Per-environment ingestion keys; standard OTLP over HTTP and gRPC; no custom SDK | `api/app/ingest/` |
| Store | Gateway → Kafka → writer → partitioned PostgreSQL tables, idempotent on replay | `api/app/workers/telemetry_writer.py` |
| Detect | Rolling robust baselines, cold-start thresholds, alert rules, new error signatures, per-service Isolation Forest | `api/app/detection/` |
| Map | Service dependency graph from parent/child spans; inferred dependencies marked | `api/app/correlation/graph.py` |
| Correlate | Related anomalies become one incident with a persistent timeline | `api/app/correlation/engine.py` |
| Rank | Explainable weighted root-cause ranking over nine factors | `api/app/rca/ranker.py` |
| Explain | Evidence collection (logs, traces, metrics, deployments, similar incidents, runbooks) and a cited report; an LLM is optional | `api/app/retrieval/`, `api/app/investigation/` |
| Notify | In-app, email, signed webhooks, Slack; deduplicated, retried | `api/app/notifications/` |
| Respond | Acknowledge, assign, investigate, resolve, reopen; feedback on the ranking | `api/app/routers/incidents.py` |
| Operate | Usage metering, plan limits, retention, model registry, self-monitoring | `api/app/billing/`, `mlops/`, `telemetry/retention.py` |

The dashboard (`dashboard/`) is a React + TypeScript single-page application with the
project's pixel/glass visual identity, dark and light themes, and 30+ pages backed by
the real API. It shows no mock data.

## Architecture at a glance

```mermaid
flowchart LR
    subgraph Customer
        APP["Your services<br/>OpenTelemetry SDK"] --> COL["Optional<br/>OTel Collector"]
    end
    APP -->|OTLP HTTP/gRPC + key| GW
    COL -->|OTLP HTTP/gRPC + key| GW
    subgraph SentinelAI
        GW["Ingestion gateway<br/>auth · limits · validation"] --> K[("Kafka")]
        K --> W["Telemetry writer<br/>normalize · redact · idempotent upsert"]
        W --> PG[("PostgreSQL<br/>partitioned telemetry · pgvector · FTS")]
        PG --> P["Pipeline worker<br/>rollups → detection → correlation →<br/>ranking → evidence → report → notify"]
        P --> PG
        PG --> API["REST API"]
        API --> UI["Dashboard"]
        R[("Redis<br/>key cache · rate limits · usage counters")] --- GW
        R --- API
    end
    P -->|email · webhook · Slack| OUT["Engineers"]
```

Design decisions and their reasons are in [IMPLEMENTATION_PLAN.md](./IMPLEMENTATION_PLAN.md);
the full design is in [ARCHITECTURE.md](./ARCHITECTURE.md).

## Quick start

Requirements: Docker with Compose v2, about 4 GB of free memory. Nothing else needs to be
installed to run the platform.

```bash
cp .env.example .env
docker compose up -d --build
```

| Service | URL |
|---|---|
| Dashboard | http://localhost:3000 |
| API (OpenAPI docs in development) | http://localhost:8000/api/docs |
| OTLP ingestion, HTTP | http://localhost:4318 |
| OTLP ingestion, gRPC | localhost:4317 |
| Mailpit (development email inbox) | http://localhost:8025 |

Open the dashboard, choose **Create an account**, and follow the Integrations page: create
a project, create an ingestion key, and point an OpenTelemetry exporter at SentinelAI.
There are no built-in accounts or seeded incidents.

### Connect an application

```bash
export OTEL_EXPORTER_OTLP_ENDPOINT="http://localhost:4318"
export OTEL_EXPORTER_OTLP_PROTOCOL="http/protobuf"
export OTEL_EXPORTER_OTLP_HEADERS="x-sentinel-key=<INGEST_KEY>"
export OTEL_SERVICE_NAME="my-service"
export OTEL_RESOURCE_ATTRIBUTES="service.version=1.0.0"
```

Runnable examples that use exactly these variables are in [`examples/`](./examples)
(Python/FastAPI, Node.js/Express, OpenTelemetry Collector). Per-language instructions,
limits and troubleshooting: [INTEGRATION_GUIDE.md](./INTEGRATION_GUIDE.md).

### Try it with the bundled demo system

The `demo` profile runs four small instrumented services and a load generator that send
telemetry through the same public ingestion path a customer uses. Fault injection exists
only in these demo services.

```bash
# 1. allow demo projects, then (re)start the platform
sed -i 's/^ALLOW_FAULT_INJECTION=.*/ALLOW_FAULT_INJECTION=true/' .env
docker compose up -d --build

# 2. create a demo account, demo project and ingestion key (prints the sign-in details)
python3 scripts/demo_bootstrap.py

# 3. start the demo services
docker compose --profile demo up -d --build

# 4. after ~6 minutes of normal traffic, break something
python3 telemetry/fault_injection/run_scenario.py list
python3 telemetry/fault_injection/run_scenario.py run db_pool_exhaustion --duration 150
```

Within about a minute an incident appears in the dashboard with ranked candidates, evidence
and a report. With no baseline yet (first minutes), detection uses conservative fixed
thresholds and labels itself "cold start".

### Optional profiles

| Profile | Adds | Command |
|---|---|---|
| `demo` | Demo services, load generator, demo Collector | `docker compose --profile demo up -d` |
| `monitoring` | Prometheus, Grafana (dashboard + alert rules for SentinelAI itself), Loki | `docker compose --profile monitoring up -d` |
| `llm` | Local Ollama for LLM-written reports | `docker compose --profile llm up -d` |
| `ml` | One-off model lifecycle commands | `docker compose --profile ml run --rm trainer app.mlops.cli list` |

LLM reports are off by default (`LLM_PROVIDER=none`); every incident still gets a rule-based
report. To enable them set `LLM_PROVIDER=anthropic` with `ANTHROPIC_API_KEY`, or
`LLM_PROVIDER=openai_compatible` with `LLM_BASE_URL` and `LLM_MODEL`.

## Repository layout

```text
api/                 Backend: REST API, ingestion gateway, workers (one image, different commands)
  app/
    routers/         REST endpoints (thin; tenant scoping via deps.py)
    ingest/          OTLP HTTP + gRPC gateway, key authentication, limits
    streaming/       Kafka topics and producer
    workers/         telemetry_writer (Kafka -> PostgreSQL), pipeline (analysis loop)
    telemetry/       normalization, storage, partitions, rollups, retention, log signatures
    detection/       baselines, Isolation Forest, detection engine
    correlation/     dependency graph, incident correlation and lifecycle
    rca/             root-cause ranking
    retrieval/       embeddings, hybrid search, evidence collection
    investigation/   report schema + validation, deterministic generator, LLM providers
    notifications/   email outbox, channels, signed webhooks
    billing/         plans, usage metering, billing-provider interface
    mlops/           model registry, learned-ranker training, CLI
    evaluation/      simulator, offline evaluation, load test
    security/        passwords, tokens, redaction, SSRF guard, encryption
    models/          SQLAlchemy models
  alembic/           database migrations
  tests/             backend tests (PostgreSQL, Redis and Kafka required)
dashboard/           React + TypeScript + Vite single-page application, unit and e2e tests
telemetry/           Demo microservices, load generator, fault-injection runner
examples/            Standalone customer integration examples
infra/               Collector config, Kafka topics, Prometheus, Grafana, Loki, reverse proxy
scripts/             backup, restore, demo bootstrap, live evaluation
eval/results/        Measured evaluation and load-test output (JSON)
```

## Verification

Everything below was run on the development machine described in
[BENCHMARKS.md](./BENCHMARKS.md); commands are in [TESTING.md](./TESTING.md).

| Layer | What is covered |
|---|---|
| Backend tests (pytest, real PostgreSQL/Redis/Kafka) | Authentication and sessions, CSRF, RBAC, plan limits, tenant isolation including guessed IDs, OTLP ingestion, Kafka replay / crash / poison message / database outage, redaction, cardinality and quota limits, detection and correlation scenarios, root-cause ranking, evidence and report grounding, LLM output validation and prompt-injection handling, notifications, SSRF guard, model registry |
| Dashboard unit tests (Vitest) | HTTP client (cookie + CSRF, error handling), formatting, shared components, charts |
| End-to-end browser tests (Playwright, live stack) | Register → project → key → connection test → external client sends telemetry → searchable, redacted logs → trace view; every application page renders; incident investigation, acknowledge, resolve, feedback; phone-width layout |
| Offline evaluation | Detection, correlation, ranking, retrieval and report grounding on simulated incidents with known causes, against two simple baselines |
| Live evaluation | Fault scenarios injected into the demo services through the real ingestion path |
| Load test | Ingestion throughput, storage completeness, query latency |

Measured results, with dataset, hardware and caveats, are in [BENCHMARKS.md](./BENCHMARKS.md).

## Documentation

| Document | Contents |
|---|---|
| [ARCHITECTURE.md](./ARCHITECTURE.md) | Components, data flow, schema, detection and ranking methodology, guarantees |
| [INTEGRATION_GUIDE.md](./INTEGRATION_GUIDE.md) | Connecting applications, limits, redaction, troubleshooting |
| [API_DOCUMENTATION.md](./API_DOCUMENTATION.md) | REST and ingestion API reference with examples |
| [DEPLOYMENT.md](./DEPLOYMENT.md) | Configuration, production deployment, backup and restore, operations |
| [SECURITY.md](./SECURITY.md) | Threat model, controls, review checklist, findings |
| [TESTING.md](./TESTING.md) | Test layers and how to run them |
| [BENCHMARKS.md](./BENCHMARKS.md) | Measured evaluation and performance results |
| [CONTRIBUTING.md](./CONTRIBUTING.md) | Development setup and conventions |
| [PROJECT_STATUS.md](./PROJECT_STATUS.md) | What is done, what is not, remaining work |
| [IMPLEMENTATION_PLAN.md](./IMPLEMENTATION_PLAN.md) | Architecture decision records |

## Known limitations

- **Not audited, not load-tested at scale.** Single-node PostgreSQL, Kafka and Redis in
  Compose; no high-availability configuration is provided.
- **Detection latency is two to three aggregation intervals** (`AGG_BUCKET_SECONDS`; 15 s in
  the development Compose file, 60 s recommended in production). It is not sub-second alerting.
- **Evaluation data is simulated or from the bundled demo.** Accuracy on real production
  systems is unknown until measured there.
- **Root-cause ranking needs traces.** Without distributed traces it falls back to timing,
  magnitude and logs and marks the result uncertain.
- **Redaction is best-effort** pattern matching; customers must not send secrets or
  personal data.
- **LLM reports** were exercised with stub providers only; no real provider call was made
  during development. The Ollama profile is defined but untested.
- **Billing** has plan limits and metering but no payment provider; plan changes use a local
  test provider in development and are operator-managed in production.
- **No learned temporal model (LSTM/TCN)** and no trained learned ranker ship with the
  release; see [ARCHITECTURE.md](./ARCHITECTURE.md) for why.
- **Java, Go and .NET integration instructions** follow standard OpenTelemetry
  configuration but were not run by the team.

The full list, with remaining work before accepting paying customers, is in
[PROJECT_STATUS.md](./PROJECT_STATUS.md).

## Team

- Anshuman Nigam
- Angad Singh
- Anshika Trivedi
- Anubhav Dwivedi
- Devansh Goyal
- Anshuman Pratap Singh

## License

No license has been specified for this repository yet.
