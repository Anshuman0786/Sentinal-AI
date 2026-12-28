# Deployment

This document describes how SentinelAI is run with Docker Compose: locally for development, and on a single host behind a TLS-terminating proxy. It is derived from `docker-compose.yml`, `docker-compose.prod.yml`, `infra/`, `scripts/`, `.env.example` and `api/app/config.py`.

SentinelAI is a release candidate. It has not been independently audited, and the production overlay has not been exercised by automated tests. Read the [pre-production checklist](#pre-production-checklist) before exposing a deployment to anyone.

Related documents: [ARCHITECTURE.md](ARCHITECTURE.md), [SECURITY.md](SECURITY.md), [TESTING.md](TESTING.md), [API_DOCUMENTATION.md](API_DOCUMENTATION.md), [INTEGRATION_GUIDE.md](INTEGRATION_GUIDE.md), [CONTRIBUTING.md](CONTRIBUTING.md).

## Contents

- [Deployment architecture](#deployment-architecture)
- [Local development](#local-development)
- [Compose profiles](#compose-profiles)
- [Environment variables](#environment-variables)
- [Plans and quotas](#plans-and-quotas)
- [Production deployment](#production-deployment)
- [Database migrations](#database-migrations)
- [Scaling](#scaling)
- [Email](#email)
- [LLM provider](#llm-provider)
- [Embedding model](#embedding-model)
- [Monitoring](#monitoring)
- [Backup and restore](#backup-and-restore)
- [Retention](#retention)
- [Upgrades](#upgrades)
- [Pre-production checklist](#pre-production-checklist)

## Deployment architecture

One backend image (`api/Dockerfile`, Python 3.12, runs as a non-root user) is used for the API, the ingestion gateway, both workers, migrations and training jobs; they differ only by command. The dashboard is a static build served by unprivileged nginx (`dashboard/Dockerfile`), which also proxies `/api/` to the API so the browser sees one origin.

```text
applications / Collectors ──OTLP──▶ ingest ──▶ kafka ──▶ worker-telemetry ──▶ postgres
                                                                                 ▲  │
browser ──▶ dashboard (nginx) ──/api──▶ api ─────────────────────────────────────┘  │
                                                          worker-pipeline ◀──────────┘
                              redis: key cache, rate limits, usage counters (api, ingest, worker-pipeline)
```

### Containers and ports

Core services (started by `docker compose up`). In the local stack every published port is bound to `127.0.0.1`.

| Service | Image | Purpose | Container port | Local host port |
| --- | --- | --- | --- | --- |
| `postgres` | `pgvector/pgvector:pg16` | All durable state | 5432 | 5432 |
| `redis` | `redis:7-alpine` | Key cache, rate limits, usage counters | 6379 | 6379 |
| `kafka` | `apache/kafka:3.8.0` (KRaft, single node) | Buffer between gateway and writer | 29092 internal, 9092 host listener | 9092 |
| `kafka-init` | `apache/kafka:3.8.0` | Creates topics, then exits | | |
| `mailpit` | `axllent/mailpit:v1.20` | Catches email in development | 8025 UI, 1025 SMTP | 8025, 1025 |
| `migrate` | backend | Runs `alembic upgrade head`, then exits | | |
| `api` | backend | REST API (`uvicorn app.main:app`) | 8000 | 8000 |
| `ingest` | backend | OTLP gateway (`python -m app.ingest.server`) | 4318 HTTP, 4317 gRPC | 4318, 4317 |
| `worker-telemetry` | backend | Kafka → PostgreSQL writer | 9100 metrics (not published) | |
| `worker-pipeline` | backend | Rollups, detection, correlation, ranking, reports, notifications, retention | 9100 metrics (not published) | |
| `dashboard` | nginx | Web UI and `/api` proxy | 8080 | 3000 |

Backend services wait for `migrate` and `kafka-init` to complete and for `redis` to be healthy before starting.

### Volumes

| Volume | Contents | Durable data? |
| --- | --- | --- |
| `pg_data` | PostgreSQL data directory: accounts, configuration, telemetry, incidents, reports, audit log, model registry | **Yes. This is the system of record.** |
| `model_data` | Trained model artifacts (joblib) and the embedding model cache, mounted at `/var/lib/sentinel/models` | Yes for model artifacts; the embedding cache can be re-downloaded |
| `kafka_data` | Telemetry accepted but not yet written to PostgreSQL. Topics retain 24 hours (dead-letter topic 7 days). | Transient buffer |
| `redis_data` | Caches, rate-limit windows, usage counters not yet flushed to PostgreSQL (flushed about every 30 seconds) | Transient |
| `caddy_data`, `caddy_config` | TLS certificates and proxy state (production overlay) | Worth keeping to avoid re-issuing certificates |
| `prometheus_data`, `loki_data`, `grafana_data` | Monitoring profile | Operational history only |
| `ollama_data` | Models pulled by Ollama (`llm` profile) | Re-downloadable |

### Kafka topics

Created by `infra/kafka/create-topics.sh` with replication factor 1 and a maximum message size of 6 MiB.

| Topic | Partitions | Retention |
| --- | --- | --- |
| `sentinel.otlp.traces.v1`, `sentinel.otlp.metrics.v1`, `sentinel.otlp.logs.v1` | `KAFKA_TELEMETRY_PARTITIONS` (default 6) | 24 hours |
| `sentinel.events.v1` | 3 | 24 hours |
| `sentinel.telemetry.dlq.v1` | 1 | 7 days |

Messages are keyed by project id. Topic auto-creation is disabled on the broker. The broker additionally caps each partition's log at 1 GiB.

## Local development

Requirements: Docker with the Compose plugin. For running tests and scripts outside containers you also need Python 3.12 and Node.js 20; see [CONTRIBUTING.md](CONTRIBUTING.md).

```bash
cp .env.example .env
docker compose up -d --build
docker compose ps
```

| URL | What |
| --- | --- |
| `http://localhost:3000` | Dashboard. Register here; the first organization is created at registration. |
| `http://localhost:8000/api/docs` | Interactive API documentation (non-production only) |
| `http://localhost:8025` | Mailpit: verification, reset and invitation emails |
| `http://localhost:4318`, `localhost:4317` | Ingestion gateway (OTLP/HTTP, OTLP/gRPC) |

Development works with the defaults in `.env.example`. Never commit `.env`.

Common commands:

```bash
docker compose logs -f api worker-pipeline     # structured JSON logs
docker compose ps                              # health
curl -s http://localhost:8000/readyz           # API readiness (database, Redis)
curl -s http://localhost:4318/readyz           # gateway readiness (Kafka)
docker compose down                            # stop; volumes are kept
```

### Demo system

The demo profile runs four sample microservices, an OpenTelemetry Collector and a load generator that send telemetry through the same public ingestion path a customer uses. Fault injection exists only in these demo services.

```bash
# 1. In .env, set ALLOW_FAULT_INJECTION=true, then start (or restart) the core stack
docker compose up -d --build

# 2. Create a demo account, a demo project and a key; writes DEMO_INGEST_KEY to .env
python3 scripts/demo_bootstrap.py

# 3. Start the demo services
docker compose --profile demo up -d --build

# 4. After about 6 minutes of baseline traffic, inject a fault
python3 telemetry/fault_injection/run_scenario.py list
python3 telemetry/fault_injection/run_scenario.py run db_pool_exhaustion --duration 120
```

`demo_bootstrap.py` prints the demo sign-in details and stores them in `.demo-credentials.json` (mode 600, gitignored). It requires the API to be running with `ALLOW_FAULT_INJECTION=true`. Scenarios are documented in [`telemetry/fault_injection/README.md`](telemetry/fault_injection/README.md). The demo services publish ports 8001 to 8004 on `127.0.0.1` so the fault runner can reach them.

## Compose profiles

| Profile | Command | Adds |
| --- | --- | --- |
| (default) | `docker compose up -d --build` | Core platform |
| `demo` | `docker compose --profile demo up -d --build` | `demo-collector`, `checkout`, `payment`, `inventory`, `db-service`, `loadgen` |
| `monitoring` | `docker compose --profile monitoring up -d` | `prometheus`, `grafana`, `loki` |
| `llm` | `docker compose --profile llm up -d` | `ollama` |
| `ml` | `docker compose --profile ml run --rm trainer app.mlops.cli <command>` | One-off `trainer` jobs |

### Memory limits

Limits set in `docker-compose.yml` (`deploy.resources.limits.memory`). No CPU limits are set.

| Service | Limit | Service | Limit |
| --- | --- | --- | --- |
| `postgres` | 1536M (4G in the production overlay) | `demo-collector` | 256M |
| `redis` | 192M (Redis itself is capped at 128 MB, `volatile-lru`) | `checkout`, `payment`, `inventory`, `db-service` | 192M each |
| `kafka` | 1024M (JVM heap 256-512 MB) | `loadgen` | 96M |
| `mailpit` | 96M | `prometheus` | 384M |
| `api` | 768M | `loki` | 256M |
| `ingest` | 512M | `grafana` | 256M |
| `worker-telemetry` | 512M | `ollama` | 6G |
| `worker-pipeline` | 1280M | `migrate`, `kafka-init`, `trainer` | none |
| `dashboard` | 96M | | |

The core stack's limits add up to about 6 GB.

### Training jobs (`ml` profile)

```bash
docker compose --profile ml run --rm trainer app.mlops.cli list
docker compose --profile ml run --rm trainer app.mlops.cli dataset
docker compose --profile ml run --rm trainer app.mlops.cli train-detectors
docker compose --profile ml run --rm trainer app.mlops.cli train-ranker --min-incidents 40
docker compose --profile ml run --rm trainer app.mlops.cli promote <model-id>
docker compose --profile ml run --rm trainer app.mlops.cli rollback isolation_forest --env <env-id> --scope <service>
```

The pipeline worker already trains per-service Isolation Forests on its own (every 5 minutes it checks which models are due). The learned root-cause ranker is trained only by `train-ranker`, needs at least 40 labelled incidents by default (labels come from engineer feedback and, in demo environments, fault-injection ground truth), and is never promoted automatically.

## Environment variables

Backend settings are defined in `api/app/config.py`. Each setting maps to the upper-case environment variable of the same name.

**How settings reach the containers.** `docker-compose.yml` passes a fixed list of variables from `.env` to the backend containers (the `x-backend-env` block). The "Compose" column below says what happens with the file as written:

- `yes`: read from `.env` and forwarded;
- `fixed`: set by the Compose file to the value shown, not read from `.env`;
- `no`: **not forwarded.** Setting it in `.env` has no effect on the containers. To change it, add it to `x-backend-env` or to a Compose override file.

When the backend runs outside Docker (for example `uvicorn` from `api/`), all settings are read from the process environment and from `api/.env` if present.

### Core and infrastructure

| Variable | Default | Compose | Meaning |
| --- | --- | --- | --- |
| `SENTINEL_ENV` | `development` | yes | `development`, `test` or `production`. Production enables the startup checks, secure cookies and HSTS, and disables API docs. |
| `LOG_LEVEL` | `INFO` | yes | Log level for all backend processes |
| `DATABASE_URL` | `postgresql+psycopg://sentinel:sentinel_dev_password@localhost:5432/sentinel` | fixed: built from `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, host `postgres` | SQLAlchemy URL |
| `DB_POOL_SIZE` | `10` | no | Connection pool size per process |
| `DB_MAX_OVERFLOW` | `10` | no | Extra connections beyond the pool |
| `REDIS_URL` | `redis://localhost:6379/0` | fixed: `redis://redis:6379/0` | Redis connection |
| `KAFKA_BOOTSTRAP_SERVERS` | `localhost:9092` | fixed: `kafka:29092` | Kafka brokers |
| `KAFKA_TOPIC_PREFIX` | `sentinel` | no | Prefix of all topic names and the writer's consumer group. `create-topics.sh` creates only `sentinel.*` topics, so a different prefix needs its own topics. |

### Security and sessions

| Variable | Default | Compose | Meaning |
| --- | --- | --- | --- |
| `SECRET_KEY` | `dev-only-secret-key-do-not-use-in-production` | yes | Derives the key that encrypts stored notification-channel secrets (webhook URLs, signing secrets). Must be unique, at least 32 characters, in production. Changing it makes existing channel secrets unreadable. |
| `CORS_ORIGINS` | `http://localhost:3000,http://localhost:5173` | yes | Comma-separated allowed origins |
| `SESSION_TTL_HOURS` | `168` | yes | Absolute session lifetime |
| `SESSION_IDLE_MINUTES` | `720` | yes | Idle timeout |
| `COOKIE_SECURE` | unset (true in production) | no | Force the `Secure` cookie flag on or off. `false` is refused in production. |
| `PASSWORD_MIN_LENGTH` | `10` | no | Minimum password length |
| `EMAIL_VERIFICATION_REQUIRED` | `false` | yes | Refuse login until the email address is verified |
| `REGISTRATION_ENABLED` | `true` | yes | When `false`, only invited users can register |
| `LOGIN_RATE_LIMIT` | `10` | no | Login attempts per 5 minutes per client IP and email |
| `API_RATE_LIMIT_PER_MINUTE` | `600` | no | Authenticated API requests per minute per user |
| `WEBHOOK_ALLOW_PRIVATE_NETWORKS` | `false` | no | Allow webhooks to `http://` and private addresses. Development only; refused in production. |

### Public URLs

| Variable | Default | Compose | Meaning |
| --- | --- | --- | --- |
| `PUBLIC_APP_URL` | `http://localhost:3000` | yes | Dashboard URL used in emails and notification links. Must be `https` in production. |
| `PUBLIC_INGEST_URL` | `http://localhost:4318` | yes | OTLP/HTTP endpoint shown in onboarding instructions |
| `PUBLIC_INGEST_GRPC` | `localhost:4317` | yes | OTLP/gRPC endpoint shown in onboarding instructions |
| `INGEST_INTERNAL_URL` | empty (falls back to `PUBLIC_INGEST_URL`) | fixed: `http://ingest:4318` | How the API reaches the gateway for the connection test |

### Email

| Variable | Default | Compose | Meaning |
| --- | --- | --- | --- |
| `SMTP_HOST` | empty in code; `mailpit` in Compose | yes | SMTP relay. Empty disables sending; messages stay queued. |
| `SMTP_PORT` | `1025` | yes | SMTP port |
| `SMTP_USERNAME`, `SMTP_PASSWORD` | empty | yes | Credentials; login is attempted only when a username is set |
| `SMTP_STARTTLS` | `false` | yes | Upgrade the connection with STARTTLS |
| `EMAIL_FROM` | `SentinelAI <no-reply@sentinel.local>` | yes | From header |

### Ingestion limits

| Variable | Default | Compose | Meaning |
| --- | --- | --- | --- |
| `INGEST_HTTP_PORT` | `4318` | no (see note) | Port the gateway listens on inside the container |
| `INGEST_GRPC_PORT` | `4317` | no (see note) | gRPC port inside the container |
| `INGEST_MAX_BODY_BYTES` | `4194304` | no | Maximum request body as sent |
| `INGEST_MAX_DECOMPRESSED_BYTES` | `16777216` | no | Maximum body after decompression; also the gRPC message limit |
| `INGEST_RATE_LIMIT_PER_SECOND` | `200` | no | Ten times this value caps any plan's per-key request rate |
| `INGEST_KEY_CACHE_SECONDS` | `30` | no | Redis lifetime of a resolved key, including the plan limits attached to it |
| `MAX_ATTRIBUTE_COUNT` | `48` | no | Attributes kept per span, log record or resource |
| `MAX_ATTRIBUTE_VALUE_LENGTH` | `512` | no | Characters kept per string attribute value |
| `MAX_LOG_BODY_LENGTH` | `8192` | no | Characters kept per log body |
| `MAX_INGEST_LAG_HOURS` | `48` | no | Items older than this are dropped |
| `MAX_FUTURE_SKEW_SECONDS` | `300` | no | Timestamps further in the future are replaced by the receive time |

Note: in `.env`, `INGEST_HTTP_PORT` and `INGEST_GRPC_PORT` are used by the Compose file as the **host** ports the gateway is published on. They are not passed into the container.

### Pipeline

| Variable | Default | Compose | Meaning |
| --- | --- | --- | --- |
| `AGG_BUCKET_SECONDS` | `60` in code; `15` in Compose; `60` in the production overlay for `api` and `worker-pipeline` when unset | yes | Aggregation interval. Detection latency is roughly 2 to 3 intervals. Detectors use only rollups computed at the current interval, so baselines rebuild after a change. |
| `CORRELATION_WINDOW_SECONDS` | `600` | yes | Anomalies starting within this window of an incident can join it |
| `PIPELINE_TICK_SECONDS` | `5.0` | no | Pause between pipeline passes |
| `ROLLUP_LOOKBACK_BUCKETS` | `4` | no | Recent closed buckets recomputed each pass to absorb late data |
| `BASELINE_BUCKETS` | `120` | no | History window for baselines |
| `MIN_BASELINE_BUCKETS` | `20` | no | History needed before baselines replace cold-start thresholds |
| `ANOMALY_PERSISTENCE_BUCKETS` | `2` | no | Consecutive buckets a deviation must persist |
| `ANOMALY_COOLDOWN_BUCKETS` | `4` | no | Quiet buckets before an open anomaly closes (overridable per project) |
| `INCIDENT_QUIET_RESOLVE_SECONDS` | `900` | no | Quiet time before automatic resolution (overridable per project) |
| `INCIDENT_REOPEN_WINDOW_SECONDS` | `1800` | no | A recurring signal reopens an incident resolved within this window |
| `IFOREST_MIN_SAMPLES` | `120` | no | Clean buckets needed to train an Isolation Forest for a service |
| `IFOREST_RETRAIN_MINUTES` | `60` | no | Minimum age of the production model before retraining |
| `WRITER_BATCH_SIZE` | `200` | no | Kafka messages per writer batch |

### Retrieval and LLM

| Variable | Default | Compose | Meaning |
| --- | --- | --- | --- |
| `EMBEDDING_PROVIDER` | `fastembed` | yes | `fastembed` or `hash` (offline fallback) |
| `EMBEDDING_MODEL` | `sentence-transformers/all-MiniLM-L6-v2` | no | Model loaded by fastembed |
| `EMBEDDING_DIM` | `384` | no | Vector size; must match the model |
| `LLM_PROVIDER` | `none` | yes | `none`, `anthropic` or `openai_compatible` |
| `LLM_MODEL` | empty | yes | Model name. For `anthropic` the code falls back to `claude-opus-5-5` when empty. Required for `openai_compatible`. |
| `ANTHROPIC_API_KEY` | empty | yes | API key for the `anthropic` provider |
| `LLM_BASE_URL` | empty | yes | Base URL for `openai_compatible`, for example `http://ollama:11434/v1` |
| `LLM_API_KEY` | empty | yes | Bearer token for `openai_compatible`; optional |
| `LLM_TIMEOUT_SECONDS` | `45.0` | yes | Per-request timeout |
| `LLM_MAX_RETRIES` | `2` | no | Retries on timeouts, `429` and `5xx` |
| `LLM_MAX_OUTPUT_TOKENS` | `4000` | no | Output token limit per report |
| `LLM_MAX_EVIDENCE_ITEMS` | `40` | no | Evidence items included in the prompt |

### Operations

| Variable | Default | Compose | Meaning |
| --- | --- | --- | --- |
| `MODEL_DIR` | `./var/models` | fixed: `/var/lib/sentinel/models` | Model artifacts and embedding cache |
| `PLANS_FILE` | empty | yes | Path to a JSON file that overrides plan definitions |
| `ALLOW_FAULT_INJECTION` | `false` | yes (forced `false` in the production overlay) | Enables demo projects and fault labels. Refused in production. |
| `METRICS_PORT` | `0` (disabled) | fixed: `9100` for both workers | Prometheus exporter port of a worker |
| `MAX_RETENTION_DAYS` | `90` | yes | Upper bound on any plan's telemetry retention; older daily partitions are dropped |

### Compose-only variables

These are read by the Compose files, not by the backend.

| Variable | Default | Meaning |
| --- | --- | --- |
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | `sentinel`, `sentinel_dev_password`, `sentinel` | Database role, password and name. `POSTGRES_PASSWORD` is required by the production overlay. PostgreSQL applies them only when the data volume is first initialised. |
| `DASHBOARD_PORT`, `API_PORT`, `INGEST_HTTP_PORT`, `INGEST_GRPC_PORT` | `3000`, `8000`, `4318`, `4317` | Host ports (bound to `127.0.0.1`) |
| `POSTGRES_PORT`, `REDIS_PORT`, `KAFKA_PORT` | `5432`, `6379`, `9092` | Host ports (bound to `127.0.0.1`) |
| `MAILPIT_UI_PORT`, `MAILPIT_SMTP_PORT` | `8025`, `1025` | Host ports for Mailpit |
| `KAFKA_TELEMETRY_PARTITIONS` | `6` | Partitions of the three OTLP topics at creation. Existing topics are not altered. |
| `DEMO_INGEST_KEY` | empty | Key used by the demo Collector; written by `scripts/demo_bootstrap.py` |
| `DEMO_RPS` | `5` | Demo load generator request rate |
| `PROMETHEUS_PORT`, `GRAFANA_PORT` | `9090`, `3001` | Host ports of the monitoring profile |
| `GRAFANA_ADMIN_USER`, `GRAFANA_ADMIN_PASSWORD` | `admin`, `admin` | Grafana administrator. Change before use. |
| `APP_DOMAIN`, `INGEST_DOMAIN`, `ACME_EMAIL` | none | Required by the production overlay |

### Variables read by scripts and tools

| Variable | Used by | Meaning |
| --- | --- | --- |
| `SENTINEL_API_URL` | `scripts/demo_bootstrap.py`, fault runner | API base URL (default `http://localhost:8000`) |
| `SENTINEL_API_TOKEN`, `SENTINEL_ORG_ID`, `SENTINEL_ENV_ID` | fault runner | Record ground-truth labels through the API |
| `SENTINEL_INGEST_URL`, `SENTINEL_INGEST_KEY` | fault runner, Collector configurations | Report deployment events; Collector export target |
| `POSTGRES_DB`, `POSTGRES_USER` | `scripts/backup.sh`, `scripts/restore.sh` | Read from the shell environment, not from `.env`. Export them if they differ from the defaults. |
| `VITE_DEV_API_TARGET` | `dashboard/vite.config.ts` | API the Vite dev server proxies `/api` to (default `http://localhost:8000`) |
| `TEST_DATABASE_URL`, `TEST_REDIS_URL`, `E2E_BASE_URL`, `E2E_INGEST_URL` | tests | See [TESTING.md](TESTING.md) |

## Plans and quotas

Plan limits are configuration, not pricing. No prices are defined in this release and no payment provider is integrated. Defaults (`api/app/billing/plans.py`):

| Limit | Free | Pro | Enterprise |
| --- | --- | --- | --- |
| Projects | 2 | 20 | unlimited |
| Members | 3 | 25 | unlimited |
| Telemetry items per month | 3,000,000 | 200,000,000 | unlimited |
| Telemetry retention (days) | 3 | 30 | 90 |
| LLM investigation reports per month | 20 | 1,000 | unlimited |
| Metric series per environment | 2,000 | 20,000 | 100,000 |
| Ingest requests per second per key | 100 | 500 | 2,000 |

Every new organization starts on `free`.

- **Changing plan definitions.** Point `PLANS_FILE` at a JSON array of plan objects with the same fields as the `Plan` dataclass (`key`, `name`, `description`, `max_projects`, `max_members`, `monthly_events`, `retention_days`, `monthly_investigations`, `max_series_per_env`, `ingest_requests_per_second`). Entries replace or add plans by `key`. The file must be readable inside the backend containers; the Compose files do not mount one.
- **Changing an organization's plan.** Outside production the API's `POST /orgs/{org_id}/billing/plan` applies a change immediately through a local test provider that charges nothing. In production there is no provider and that endpoint returns `409`; an operator changes the organization's row in the `subscriptions` table (`plan_key`, `status`). Per-organization overrides of individual limits live in that table's `overrides` JSON column. No administrative tool or API is provided for either.
- The gateway caches a key's limits for `INGEST_KEY_CACHE_SECONDS`, so plan changes reach ingestion within about 30 seconds.

## Production deployment

`docker-compose.prod.yml` is an overlay for a single host. It adds a Caddy reverse proxy that terminates TLS, removes every other published port of the core services, removes Mailpit, forces `SENTINEL_ENV=production` and `ALLOW_FAULT_INJECTION=false` on the backend services, and gives PostgreSQL more memory (4G limit, `shared_buffers=1GB`, `max_connections=200`).

This is a single-node deployment: one PostgreSQL instance, one Kafka broker with replication factor 1, one Redis. There is no high availability.

The local Compose file starts PostgreSQL with `synchronous_commit=off`, which trades durability of the last few transactions on a crash for speed. The production overlay replaces the PostgreSQL command and does not set it.

### 1. DNS

Create two DNS records that point at the host:

| Name | Purpose |
| --- | --- |
| `APP_DOMAIN`, for example `sentinel.example.com` | Dashboard and REST API |
| `INGEST_DOMAIN`, for example `ingest.sentinel.example.com` | OTLP/HTTP and OTLP/gRPC ingestion |

Ports 80 and 443 on the host must be reachable from the internet for certificate issuance and traffic.

### 2. Required variables

Write literal values in `.env`.

```bash
SENTINEL_ENV=production
SECRET_KEY=<output of: python3 -c "import secrets; print(secrets.token_urlsafe(48))">
POSTGRES_PASSWORD=<a strong password>

APP_DOMAIN=sentinel.example.com
INGEST_DOMAIN=ingest.sentinel.example.com
ACME_EMAIL=ops@example.com

PUBLIC_APP_URL=https://sentinel.example.com
PUBLIC_INGEST_URL=https://ingest.sentinel.example.com
PUBLIC_INGEST_GRPC=ingest.sentinel.example.com:443
CORS_ORIGINS=https://sentinel.example.com

SMTP_HOST=<your SMTP relay>
SMTP_PORT=587
SMTP_USERNAME=<user>
SMTP_PASSWORD=<password>
SMTP_STARTTLS=true
EMAIL_FROM=SentinelAI <no-reply@example.com>

AGG_BUCKET_SECONDS=60
```

`SMTP_HOST` must be set explicitly: the base Compose file defaults it to `mailpit`, which does not exist in production. `AGG_BUCKET_SECONDS` should be set explicitly too, because `.env.example` ships with `15`.

### 3. Startup checks

With `SENTINEL_ENV=production` every backend process, including `migrate`, refuses to start and prints the reasons if any of these is true (`Settings._refuse_insecure_production` in `config.py`):

| Check | Message |
| --- | --- |
| `SECRET_KEY` shorter than 32 characters or containing `dev-only`, `change-me`, `changeme` or `example` | `SECRET_KEY must be a unique random value of at least 32 characters` |
| Database password is one of `sentinel_dev_password`, `sentinel_pass`, `postgres`, `password` | `DATABASE_URL uses a development password` |
| `CORS_ORIGINS` contains `*` or `localhost` | `CORS_ORIGINS must list the production origin(s) only` |
| `PUBLIC_APP_URL` does not start with `https://` | `PUBLIC_APP_URL must be https in production` |
| `COOKIE_SECURE=false` | `COOKIE_SECURE cannot be false in production` |
| `ALLOW_FAULT_INJECTION=true` | `ALLOW_FAULT_INJECTION must be false in production` |
| `WEBHOOK_ALLOW_PRIVATE_NETWORKS=true` | `WEBHOOK_ALLOW_PRIVATE_NETWORKS must be false in production` |

### 4. Start

Images are built locally from the repository; there is no published registry image.

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml --env-file .env build
docker compose -f docker-compose.yml -f docker-compose.prod.yml --env-file .env up -d
docker compose -f docker-compose.yml -f docker-compose.prod.yml ps
```

To avoid repeating the file list, export `COMPOSE_FILE=docker-compose.yml:docker-compose.prod.yml` in the shell.

Then open `https://<APP_DOMAIN>` and register the first account. If you do not want open registration afterwards, set `REGISTRATION_ENABLED=false` in `.env`) and invite users instead.

### How TLS is obtained

Caddy (`infra/proxy/Caddyfile`) obtains and renews certificates for `APP_DOMAIN` and `INGEST_DOMAIN` automatically using ACME, with `ACME_EMAIL` as the account contact. Certificates are stored in the `caddy_data` volume. Nothing else needs to be configured, provided DNS and ports 80/443 are correct.

Traffic between Caddy and the services, and between the services themselves (PostgreSQL, Redis, Kafka), is unencrypted on the Docker network.

### What is and is not exposed

| Route | Destination | Notes |
| --- | --- | --- |
| `https://APP_DOMAIN/` | `dashboard:8080` | Static UI |
| `https://APP_DOMAIN/api/…` | `dashboard:8080` → `api:8000` | nginx limits request bodies to 1 MB |
| `https://APP_DOMAIN/metrics`, `/readyz`, `/api/docs`, `/api/openapi.json` | Caddy answers `404` | API docs are also disabled by the application in production |
| `https://INGEST_DOMAIN/v1/…` | `ingest:4318` | Request bodies limited to 17 MB (the gateway itself enforces 4 MB per HTTP request, 16 MB decompressed) |
| `https://INGEST_DOMAIN` with `Content-Type: application/grpc*` | `ingest:4317` over cleartext HTTP/2 | OTLP/gRPC on port 443 |
| `https://INGEST_DOMAIN/metrics`, `/readyz` | Caddy answers `404` | |

Only the proxy publishes ports (80 and 443). PostgreSQL, Redis, Kafka, the API, the gateway and the dashboard are reachable only on the Docker network. The overlay does not change the optional profiles: if you start `monitoring`, `llm` or `demo` on a production host, their ports are still published on `127.0.0.1` (Prometheus 9090, Grafana 3001, Ollama 11434, demo services 8001-8004). Do not run the `demo` profile in production.

Both `api` and `ingest` run with forwarded headers trusted from any peer (`--forwarded-allow-ips "*"`), so that client addresses behind the proxy are used for rate limiting. That is only safe while nothing except the proxy can reach them.

## Database migrations

The schema is managed with Alembic (`api/alembic/`). The `migrate` service runs `alembic upgrade head` on every `docker compose up`, and the backend services start only after it has completed successfully.

```bash
docker compose run --rm migrate                               # apply migrations by hand
docker compose run --rm migrate alembic current               # show the applied revision
cd api && .venv/bin/alembic upgrade head                      # against DATABASE_URL from a checkout
cd api && .venv/bin/alembic check                             # fail if models and migrations differ
```

Notes:

- The migration creates the `vector`, `citext` and `pg_trgm` extensions. `infra/postgres/init.sql` creates them as well at first database start, for roles that are not allowed to.
- The high-volume tables `spans`, `logs` and `metric_points` are range-partitioned by day and managed with SQL in `api/app/telemetry/schema.py`, not by Alembic autogenerate. Daily partitions (two days back to two days ahead) are created by the telemetry writer every 15 seconds and by the hourly retention job.
- Writing a new migration is described in [CONTRIBUTING.md](CONTRIBUTING.md#adding-a-migration).

## Scaling

What the code supports. None of the multi-instance configurations below has been load-tested; see [TESTING.md](TESTING.md#what-is-not-tested).

| Component | Can several instances run? | Why |
| --- | --- | --- |
| `ingest` | Yes | Stateless. Key lookups are cached per process (5 seconds) and in Redis; rate limits and quotas are counted in Redis. |
| `worker-telemetry` | Yes | All instances join one Kafka consumer group (`sentinel-telemetry-writer`) with cooperative-sticky assignment. Parallelism is bounded by the partition count (6 by default). Writes are idempotent, so a rebalance or redelivery does not duplicate rows. |
| `worker-pipeline` | Yes | Each environment is processed under a PostgreSQL advisory lock, so two workers never process the same environment at once. Incident analysis, LLM reports, notification fan-out, the delivery outbox and the email outbox take row locks with `SKIP LOCKED`. Steps are idempotent. |
| `api` | Yes | Stateless; sessions are in PostgreSQL. If Redis is down, rate limits fall back to per-process counters. |
| `postgres`, `kafka`, `redis` | No (as shipped) | Single instances |

With Compose, workers can be scaled directly because they publish no host ports:

```bash
docker compose up -d --scale worker-telemetry=3 --scale worker-pipeline=2
```

`api` and `ingest` publish fixed host ports in the local stack and cannot be scaled there. In the production overlay their ports are removed, so they can be scaled behind the proxy.

Things to know when scaling:

- More writer instances than partitions gain nothing. `KAFKA_TELEMETRY_PARTITIONS` applies only when topics are first created.
- Each backend process opens up to `DB_POOL_SIZE + DB_MAX_OVERFLOW` (20) database connections. PostgreSQL is started with `max_connections=120` locally and `200` in the production overlay.
- The Prometheus configuration scrapes one address per job (`worker-telemetry:9100` and so on). With several replicas each scrape reaches only one of them. Per-replica scraping needs a different service-discovery configuration.
- The System status page lists every worker instance that reported a heartbeat in the last 10 minutes.

Backpressure: the gateway answers an export only after Kafka acknowledged it (`acks=all`). If the broker does not acknowledge within about 8 seconds, or the gateway's local queue (20,000 messages) is full, the gateway returns `503` and clients retry. If PostgreSQL is unavailable the writer pauses its partitions and retries the same batch with backoff until it succeeds, so data waits in Kafka for up to the topic retention of 24 hours.

## Email

Email is used for address verification, password reset, invitations and email notification channels. Messages go through a database outbox: they are sent immediately when possible and retried by the pipeline worker (up to 6 attempts, with exponential backoff starting at one minute).

| Environment | Configuration |
| --- | --- |
| Development | The default `SMTP_HOST=mailpit` delivers to Mailpit; read mail at `http://localhost:8025`. |
| Production | Set `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_STARTTLS=true` and `EMAIL_FROM`. |

The client supports plain SMTP and STARTTLS. Implicit TLS (SMTPS, usually port 465) is not implemented.

With `SMTP_HOST` empty nothing is sent and messages stay queued. Invitations still work in that case: the API returns the acceptance link once to the admin who created the invitation. Delivery through a real SMTP relay was not tested by the team.

## LLM provider

An LLM is optional. With `LLM_PROVIDER=none` (the default) every incident gets a deterministic, rule-based report built from stored evidence.

With a provider configured, the pipeline worker requests a second report once an incident has stopped changing for 120 seconds. The report is accepted only if it matches the report schema, cites evidence keys that exist, and names only services that are part of the incident. On a timeout, an error, a rejected report or an exhausted monthly quota, the deterministic report stays in place. Telemetry text is passed to the model as untrusted data. LLM usage is metered per organization against the plan's `monthly_investigations`.

Enabling a provider sends the incident's evidence items (for example log excerpts, trace and metric summaries, and matching runbook text) to that provider. Redaction has already been applied at ingestion, and it is best-effort.

### Anthropic

```bash
LLM_PROVIDER=anthropic
ANTHROPIC_API_KEY=<key>
LLM_MODEL=            # optional; the code's default is used when empty
```

### Any OpenAI-compatible endpoint

The adapter sends `POST <LLM_BASE_URL>/chat/completions` with `response_format: {"type": "json_object"}` and expects one JSON object that matches the report schema.

```bash
LLM_PROVIDER=openai_compatible
LLM_BASE_URL=https://llm.example.com/v1
LLM_MODEL=<model name>
LLM_API_KEY=<token, if the endpoint needs one>
```

Both `LLM_BASE_URL` and `LLM_MODEL` are required; if either is missing the worker logs an error and uses deterministic reports.

### Local Ollama (`llm` profile)

**Not exercised by the team.** The profile starts `ollama/ollama` with a 6G memory limit and a volume for models; the settings below follow `.env.example`. The model pull command is the standard Ollama CLI.

```bash
docker compose --profile llm up -d
docker compose exec ollama ollama pull llama3.2
```

```bash
LLM_PROVIDER=openai_compatible
LLM_BASE_URL=http://ollama:11434/v1
LLM_MODEL=llama3.2
```

After changing LLM settings, recreate the pipeline worker (`docker compose up -d worker-pipeline`); the provider is chosen at worker start. `GET /orgs/{org_id}/system` reports the configured provider.

No provider adapter has been tested against a real provider API; the tests use stubs.

## Embedding model

Hybrid search over incidents, runbooks and error signatures uses text embeddings stored in PostgreSQL (pgvector).

- **Default (`EMBEDDING_PROVIDER=fastembed`).** The model `sentence-transformers/all-MiniLM-L6-v2` runs on CPU through ONNX Runtime. It is downloaded on first start into `MODEL_DIR/fastembed` (the `model_data` volume), so the first start needs outbound internet access and later starts do not.
- **During the download.** The API and the pipeline worker load the model in the background. Until it is ready they use the hashing embedder, and documents indexed in that window are re-embedded afterwards. Detection is not blocked.
- **If the model cannot be loaded** (no network, wrong dimension) the hashing embedder is used and a warning is logged.
- **Offline (`EMBEDDING_PROVIDER=hash`).** A deterministic hashing embedder with no download. It is lexical, not semantic: search quality is lower. The backend tests use it.

## Monitoring

SentinelAI's own components export Prometheus metrics. Customer telemetry does not pass through Prometheus.

```bash
docker compose --profile monitoring up -d
```

| Tool | Local URL | Notes |
| --- | --- | --- |
| Prometheus | `http://localhost:9090` | 7 days of retention |
| Grafana | `http://localhost:3001` | Default login `admin` / `admin`; set `GRAFANA_ADMIN_PASSWORD` |
| Loki | not published | Provisioned as a Grafana data source. The repository does not configure any log shipper, so it receives no logs as shipped. |

### Scrape targets

`infra/prometheus/prometheus.yml`, every 15 seconds:

| Job | Target |
| --- | --- |
| `sentinel-api` | `api:8000/metrics` |
| `sentinel-ingest` | `ingest:4318/metrics` |
| `sentinel-worker-telemetry` | `worker-telemetry:9100` |
| `sentinel-worker-pipeline` | `worker-pipeline:9100` |
| `prometheus` | `localhost:9090` |

### Alert rules

`infra/prometheus/alerts.yml`. No Alertmanager is configured, so these rules are visible in the Prometheus UI but notify nobody until you add one.

| Alert | Condition | Severity |
| --- | --- | --- |
| `SentinelComponentDown` | A `sentinel-*` job is not being scraped for 2 minutes | critical |
| `SentinelConsumerLagHigh` | Total writer lag above 5,000 messages for 5 minutes | warning |
| `SentinelWriterFailing` | Writer batch failures for 5 minutes | warning |
| `SentinelDeadLetters` | Any message dead-lettered in the last 15 minutes | warning |
| `SentinelIngestBackpressure` | The gateway rejected requests for backpressure for 2 minutes | critical |
| `SentinelPipelineErrors` | A pipeline stage failing for 10 minutes | warning |
| `SentinelApiErrors` | More than 5% of API requests returning `5xx` for 5 minutes | warning |

### Grafana dashboard

`infra/grafana/dashboards/sentinel-platform.json` is provisioned as "SentinelAI platform" in the folder "SentinelAI". Panels: telemetry accepted, ingest rejections, consumer lag, rows written, gateway-to-storage delay, writer failures and dead letters, pipeline stage duration p95, anomalies and incidents opened, API latency p95 by route, API requests by status, investigations and notifications, database connections in use and producer queue.

### Other signals

- Health: `GET /healthz` and `GET /readyz` on `api` (database, Redis) and `ingest` (Kafka); the dashboard container serves `/healthz`.
- Logs: every backend process writes one JSON object per line to stdout, with `request_id` on API requests. Use `docker compose logs`.
- The dashboard's System status page (admin role) shows worker heartbeats with the details each worker reports (the telemetry writer reports its consumer lag).
- Dead-lettered messages stay on `sentinel.telemetry.dlq.v1` for 7 days with `dlq_reason`, `dlq_topic`, `dlq_partition` and `dlq_offset` headers. No tool for replaying them is provided.

## Backup and restore

All durable state is in PostgreSQL. Kafka and Redis hold only transient data and are not backed up.

### What to back up

| Item | How |
| --- | --- |
| PostgreSQL database | `scripts/backup.sh` |
| Model artifacts (`model_data` volume) | `scripts/backup.sh` archives them alongside the dump |
| `.env`, especially `SECRET_KEY` | Your secret store. Without the same `SECRET_KEY`, stored webhook URLs and signing secrets cannot be decrypted after a restore. |
| TLS certificates (`caddy_data`) | Optional; Caddy re-issues them |

Not covered: telemetry accepted by the gateway but not yet written to PostgreSQL when the backup was taken (it is in Kafka), and usage counters from the last 30 seconds (in Redis).

### Back up

```bash
scripts/backup.sh                 # writes to ./backups
scripts/backup.sh /mnt/backups    # or another directory
```

The script writes, with a UTC timestamp in the names:

| File | Contents |
| --- | --- |
| `sentinel-<stamp>.dump` | `pg_dump` custom format, compression level 6 |
| `sentinel-models-<stamp>.tar.gz` | The model directory |
| `sentinel-<stamp>.sha256` | SHA-256 checksums of both files |

Files are created with mode 600 (`umask 077`). The dump is taken from the running database and is consistent as of its start. The script calls plain `docker compose`, which finds the running `postgres` container through the fixed project name `sentinelai`. It reads `POSTGRES_DB` and `POSTGRES_USER` from the shell environment (defaults `sentinel`). Scheduling, off-host copies and encryption of backups are left to the operator.

### Restore into a scratch database

By default `scripts/restore.sh` restores into a new database, `sentinel_restore`, and overwrites nothing.

```bash
sha256sum -c backups/sentinel-<stamp>.sha256
scripts/restore.sh backups/sentinel-<stamp>.dump
```

It creates the database and the required extensions, runs `pg_restore --no-owner --exit-on-error`, and prints row counts and the schema revision:

```text
users=… organizations=… incidents=… schema=0001
```

### Replace the live database

```bash
docker compose stop api ingest worker-telemetry worker-pipeline
scripts/restore.sh backups/sentinel-<stamp>.dump sentinel --replace
docker compose run --rm migrate      # only needed if the dump is older than the code
docker compose up -d
```

`--replace` drops the target database after asking you to type its name. Without `--replace` the script refuses to touch the live database.

Model artifacts are not restored by the script. The mirror of the backup command is shown below; it has not been exercised. If artifacts are missing after a restore, model rows in the registry point at files that do not exist; retrain with the `ml` profile.

```bash
docker compose run --rm --no-deps -T --entrypoint tar api -xzf - -C /var/lib/sentinel < backups/sentinel-models-<stamp>.tar.gz
```

### Restore-verification drill

A backup that has never been restored is not a backup. Run this on a schedule; it does not touch the live database.

```bash
# 1. Take a backup and verify the checksums
scripts/backup.sh
sha256sum -c backups/sentinel-<stamp>.sha256

# 2. Restore into the scratch database; note the counts it prints
scripts/restore.sh backups/sentinel-<stamp>.dump sentinel_restore

# 3. Compare with the live database (counts should match as of backup time)
docker compose exec -T postgres psql -U sentinel -d sentinel -Atc \
  "SELECT 'users=' || (SELECT count(*) FROM users) || ' organizations=' || (SELECT count(*) FROM organizations) || ' incidents=' || (SELECT count(*) FROM incidents) || ' schema=' || (SELECT version_num FROM alembic_version)"

# 4. Spot-check that telemetry partitions were restored
docker compose exec -T postgres psql -U sentinel -d sentinel_restore -Atc \
  "SELECT count(*) FROM spans WHERE start_time > now() - interval '1 day'"

# 5. Drop the scratch database
docker compose exec -T postgres dropdb -U sentinel sentinel_restore
```

Record the date, the backup file, the counts and how long the restore took. The restore script fails if `sentinel_restore` already exists, so step 5 matters. Neither script has an automated test.

## Retention

The pipeline worker runs retention once an hour (`api/app/telemetry/retention.py`).

| Data | Kept for |
| --- | --- |
| Raw spans, logs and metric points | The organization's plan `retention_days` (Free 3, Pro 30, Enterprise 90), never more than `MAX_RETENTION_DAYS` (90). Rows past the plan's retention are deleted per organization; daily partitions older than `MAX_RETENTION_DAYS` are dropped whole. |
| Rollups (`service_stats`, `service_edges`, `metric_rollups`) | The plan's retention or 35 days, whichever is longer |
| Incidents, anomalies, reports, evidence, feedback, audit log | Not deleted by retention |
| Expired sessions and one-time tokens | 7 days after expiry |
| Sent or dead emails in the outbox | 14 days |
| Notification delivery history | 30 days |
| In-app notifications | 60 days |
| Kafka topics | 24 hours (dead-letter topic 7 days) |
| Prometheus (monitoring profile) | 7 days |

Archiving a project revokes its keys and stops processing; its stored telemetry ages out through the rules above. Deleting an organization through the API deletes its rows through cascading foreign keys. Whether an organization delete also removes that organization's rows from the partitioned telemetry tables immediately was not verified; they are removed by retention at the latest.

## Upgrades

There is one schema revision so far (`0001`), so no upgrade between released versions has been performed yet. The procedure the Compose files are built for:

```bash
# 1. Back up first
scripts/backup.sh

# 2. Get the new code and review changes to .env.example and the Compose files
git pull

# 3. Rebuild
docker compose build                 # add the -f flags for production

# 4. Restart. `migrate` applies new migrations before the backend services start.
docker compose up -d

# 5. Check
docker compose ps
docker compose logs migrate | tail
curl -s http://localhost:8000/readyz
```

Notes:

- Workers handle `SIGTERM`: the telemetry writer finishes its batch and leaves the consumer group, and the gateway finishes in-flight exports. Compose gives the workers 30 seconds to stop.
- While the gateway restarts, exporters retry; OpenTelemetry SDKs and Collectors buffer for a limited time.
- Migrations run while the previous version's containers are still running. A migration that is not backward-compatible with the running code needs a maintenance window.
- To go back to a previous version, restore the backup taken in step 1 and check out the previous code. Downgrade migrations exist in the Alembic revision but have not been exercised; the initial revision's downgrade drops all tables.

## Pre-production checklist

SentinelAI is a release candidate. The following are not done for you. Treat each as open until you have done it for your environment.

Security

- [ ] Commission an independent security review and penetration test. None has been performed.
- [ ] Generate a unique `SECRET_KEY` and a strong `POSTGRES_PASSWORD`; keep `.env` out of version control and restrict its file permissions.
- [ ] Move secrets (`SECRET_KEY`, database password, SMTP password, LLM keys) into a secret manager. The Compose files read them from `.env` and pass them as environment variables.
- [ ] Decide on a `SECRET_KEY` rotation procedure. Rotating it today makes stored notification-channel secrets unreadable; channels have to be recreated.
- [ ] Decide whether open registration is acceptable; otherwise set `REGISTRATION_ENABLED=false` and consider `EMAIL_VERIFICATION_REQUIRED=true`.
- [ ] Change the Grafana administrator password before starting the monitoring profile.
- [ ] Confirm that nothing but the proxy can reach `api`, `ingest`, PostgreSQL, Redis and Kafka (host firewall, no extra published ports).
- [ ] Add encryption between internal services if your environment requires it. Traffic on the Docker network (proxy to services, services to PostgreSQL, Redis and Kafka) is plaintext; Kafka and Redis run without authentication.
- [ ] Review what your applications send. Redaction is best-effort; see [INTEGRATION_GUIDE.md](INTEGRATION_GUIDE.md#sensitive-data).
- [ ] If you enable an LLM provider, review what incident evidence is sent to it and whether that is permitted for your data.
- [ ] Review [SECURITY.md](SECURITY.md).

Availability and data

- [ ] Plan for high availability if you need it. As shipped there is one PostgreSQL instance, one Kafka broker with replication factor 1 and one Redis; the loss of the host or of the `pg_data` volume loses data.
- [ ] Schedule `scripts/backup.sh`, copy backups off the host, encrypt them, and run the [restore-verification drill](#restore-verification-drill) regularly.
- [ ] Size PostgreSQL storage for your telemetry volume and retention, and monitor disk usage. Nothing in the stack alerts on disk space.
- [ ] Size Kafka: topics retain 24 hours and at most 1 GiB per partition. A writer outage longer than that, or a backlog larger than that, loses telemetry.

Performance

- [ ] Load-test at your expected event rate and cardinality with [`app.evaluation.loadtest`](TESTING.md#load-test) on your hardware. Published numbers in [BENCHMARKS.md](BENCHMARKS.md) come from a single development machine.
- [ ] Test the multi-instance configuration you intend to run. It has not been load-tested.
- [ ] Choose `AGG_BUCKET_SECONDS` deliberately (60 is the production default) and review the memory limits in the Compose files for your load.

Operations

- [ ] Add an Alertmanager (or equivalent) so the Prometheus alert rules notify someone.
- [ ] Aggregate container logs. Loki is included but no log shipper is configured.
- [ ] Monitor the dead-letter topic and decide how dead-lettered telemetry is handled; no replay tool exists.
- [ ] Configure a real SMTP relay and send a test message; set up SPF/DKIM for the sender domain.
- [ ] Test every notification channel with the channel test function.
- [ ] Decide how plans are assigned. In production there is no billing provider; plan changes are made directly in the database.
- [ ] Write an upgrade and rollback runbook and rehearse it on a copy of your data.
- [ ] Validate detection and root-cause ranking on your own systems. Results so far come from simulated traffic and the bundled demo services.
