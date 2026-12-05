# SentinelAI – Autonomous AI Reliability & Incident Investigation Platform

[![Python](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![React](https://img.shields.io/badge/React-18.3-61DAFB?logo=react&logoColor=black)](https://react.dev/)
[![TypeScript](https://img.shields.io/badge/TypeScript-5.6-3178C6?logo=typescript&logoColor=white)](https://www.typescriptlang.org/)
[![OpenTelemetry](https://img.shields.io/badge/OpenTelemetry-1.27-000000?logo=opentelemetry&logoColor=white)](https://opentelemetry.io/)
[![Apache Kafka](https://img.shields.io/badge/Apache%20Kafka-3.8-231F20?logo=apachekafka&logoColor=white)](https://kafka.apache.org/)
[![Docker Compose](https://img.shields.io/badge/Docker%20Compose-v2-2496ED?logo=docker&logoColor=white)](https://docs.docker.com/compose/)

**SentinelAI** is an open-source AIOps reliability and incident investigation platform designed to ingest microservice telemetry (metrics, logs, and distributed traces), correlate cross-service anomalies into structured incidents, rank candidate root causes with supporting evidence, and collect engineer feedback to improve future diagnoses.

## Problem Statement

When a failure occurs in a distributed microservice architecture—such as a saturated database connection pool or a broken service deployment—errors quickly cascade upstream across service boundaries. On-call engineers are forced to pivot between separate metric dashboards, log aggregators, trace views, and deployment histories to reconstruct what failed first and why.

SentinelAI addresses this by combining a unified OpenTelemetry and Kafka ingestion backbone with a central investigation workspace where grouped incidents, ranked root-cause hypotheses, multi-signal evidence snippets, postmortem reports, and human verification live side by side.

> **Project Status:** SentinelAI is currently an **engineering scaffold with working infrastructure and end-to-end UI/API foundations**. The containerized observability stack, three OpenTelemetry-instrumented demo microservices, fault-injection scripts, Kafka streaming skeleton, JWT/RBAC FastAPI backend (with seeded mock incidents), and React dashboard are implemented and runnable. The machine learning, causal ranking, and hybrid RAG/LLM modules (`ml/anomaly/`, `ml/ranking/`, `retrieval/`) are currently scaffolded placeholder packages and are not yet wired into live telemetry.

---

## Key Features

| Capability | Implemented in Current Codebase | Planned (Scaffolded / Roadmap) |
|---|---|---|
| **Telemetry Collection** | Three FastAPI demo microservices (`checkout`, `payment`, `db-service`) instrumented with OpenTelemetry exporting traces, metrics, and logs over OTLP gRPC (`:4317`) to `otel-collector`; collector routes metrics to Prometheus (`:8889`) and logs to Loki (`/otlp`). Kafka producer/consumer skeleton (`streaming/`) writes sample events to TimescaleDB hypertables and Loki. | Direct OTel Collector-to-Kafka export pipeline for live microservice telemetry and persistent distributed trace backend storage. |
| **Anomaly Detection** | Canonical `Incident` data contract (`docs/data-contracts.md`), ORM schema (`api/app/models.py`), and seeded realistic incidents (`api/app/seed.py`). Placeholder module at `ml/anomaly/`. | Statistical and unsupervised anomaly detection (e.g., Z-score, EWMA, Isolation Forest) running over windowed TimescaleDB metrics and Kafka streams. |
| **Incident Correlation** | Grouping schema supporting `affected_services`, severity (`critical`, `high`, `medium`, `low`), status (`open`, `investigating`, `resolved`), and severity/status filtering in the dashboard. | Automated cross-service anomaly grouping and incident lifecycle management persisted directly to PostgreSQL. |
| **Root-Cause Analysis** | `RootCause` ORM model and UI visualization displaying likelihood `rank`, suspect `service`, `confidence` score (`0.0–1.0`), failure `category`, and explanation. Placeholder module at `ml/ranking/`. | Dependency-graph construction from distributed traces and causal ranking scored with anomaly timestamps, error propagation, and deployment events. |
| **Evidence Retrieval** | Structured `EvidenceItem` records (`log`, `metric`, `trace`, `deployment`) with source service, timestamp, snippet, and metadata rendered per root cause. PostgreSQL `pgvector` extension enabled in `infra/postgres/init.sql`. Placeholder module at `retrieval/`. | Hybrid retrieval combining `pgvector` semantic similarity over historical incidents/runbooks with keyword/BM25 filtering and live Loki/TimescaleDB queries. |
| **AI-Generated Reports** | `Report` ORM model and dashboard section rendering executive `summary`, `impact`, chronological `timeline`, `recommended_actions`, and `generated_by` (`sentinel-mock-generator` in seeded data). | LLM-synthesized incident reports in `retrieval/` grounded in retrieved evidence snippets and ranked root causes. |
| **Monitoring & Feedback** | Grafana (`:3001`) pre-provisioned with Prometheus, Loki, and TimescaleDB datasources. JWT RBAC (`admin`, `engineer`, `viewer`) and `POST /feedback` endpoint allowing `admin`/`engineer` users to submit `correct`, `incorrect`, or `uncertain` verdicts with notes. | Feedback-driven calibration of root-cause ranking weights in `ml/ranking/`, pre-built Grafana dashboards, and Redis-backed API caching. |

---

## Architecture

The Docker Compose stack orchestrates 14 containers grouped into four functional layers:

1. **Demo Telemetry & Fault Injection Layer (`telemetry/`):** A three-tier call chain (`checkout` -> `payment` -> `db-service`) with automatic FastAPI/HTTPX OTel instrumentation and custom counters, histograms, and up-down counters.
2. **Observability & Streaming Backbone (`infra/`, `streaming/`):** OpenTelemetry Collector fans out OTLP signals to Prometheus and Loki. Separately, Apache Kafka (KRaft mode) and `streaming/consumer.py` ingest `telemetry.*` topics into TimescaleDB hypertables and Loki.
3. **Application Backend & Storage (`api/`, `postgres`, `redis`):** FastAPI serves authenticated REST endpoints backed by PostgreSQL (`pgvector`-enabled), creating tables and seeding demo users and incidents on startup.
4. **Investigation Dashboard (`dashboard/`):** A React + TypeScript SPA compiled with Vite and served by Nginx, communicating with the FastAPI backend via Bearer JWTs.

### System Diagram

```mermaid
flowchart LR
    subgraph Demo["Demo Microservices (OTel Instrumented)"]
        CO["checkout (:8001)"] -->|HTTP POST /pay| PM["payment (:8002)"]
        PM -->|HTTP POST /query| DB["db-service (:8003)"]
    end

    subgraph Observability["Observability Pipeline"]
        OTEL["otel-collector (:4317 / :4318)"]
        PROM["Prometheus (:9090)"]
        LOKI["Loki (:3100)"]
        GRAF["Grafana (:3001)"]
    end

    subgraph Streaming["Kafka Streaming & Time-Series"]
        PROD["streaming/producer.py"] -->|telemetry.*| KAFKA["Kafka KRaft (:9092 / :29092)"]
        KAFKA --> CONS["streaming/consumer.py"]
        CONS -->|metrics & events| TSDB["TimescaleDB (:5433)"]
        CONS -->|HTTP push| LOKI
    end

    subgraph PlannedAI["Planned AI / ML Pipeline (Placeholders)"]
        ANOM["ml/anomaly/"]
        RANK["ml/ranking/"]
        RET["retrieval/"]
    end

    subgraph Core["SentinelAI App & Storage"]
        PG["PostgreSQL + pgvector (:5432)"]
        RED["Redis (:6379)"]
        API["FastAPI Backend (:8000)"]
        UI["React Dashboard (:3000)"]
    end

    CO & PM & DB -->|OTLP gRPC| OTEL
    PROM -->|scrape :8889| OTEL
    OTEL -->|OTLP HTTP /otlp| LOKI
    GRAF --> PROM & LOKI & TSDB

    TSDB -.->|planned| ANOM
    KAFKA -.->|planned| ANOM
    ANOM -.->|planned| RANK
    RANK -.->|planned| RET
    LOKI -.->|planned| RET
    PG -.->|pgvector planned| RET
    RET -.->|planned| API

    API --> PG
    API -.->|provisioned| RED
    UI -->|REST + JWT| API
```

### Step-by-Step Data Flow

1. **Request Execution & Telemetry Emission:** Requests to `POST /checkout` (`:8001`) invoke `payment` (`:8002/pay`) and `db-service` (`:8003/query`). `FastAPIInstrumentor` and `HTTPXClientInstrumentor` propagate W3C trace context across services while exporting spans, 5-second periodic metrics, and `INFO`/`WARNING`/`ERROR` logs via OTLP gRPC to `otel-collector:4317`.
2. **Collector Batching & Fan-out:** `otel-collector` batches telemetry (`timeout: 2s`, `send_batch_size: 512`) and routes:
   - **Metrics** to its Prometheus exporter (`0.0.0.0:8889`), scraped every 10 seconds by Prometheus.
   - **Logs** via `otlphttp/loki` to `http://loki:3100/otlp` (indexed by `service.name` and `deployment.environment`).
   - **Traces** to `debug` stdout for local inspection.
3. **Kafka Event Ingestion (`streaming/`):** `streaming/producer.py` publishes JSON events to `telemetry.metrics`, `telemetry.logs`, and `telemetry.traces`. `streaming/consumer.py` (`group_id="sentinel-storage-consumers"`) persists metrics into TimescaleDB's `telemetry_metrics` hypertable, logs/traces into `telemetry_events`, and forwards logs to Loki's `/loki/api/v1/push` endpoint.
4. **Incident Persistence & Serving (`api/`):** On startup, `api/app/main.py` initializes SQLAlchemy tables (`users`, `incidents`, `root_causes`, `reports`, `feedback`) in PostgreSQL and runs `seed_database()` idempotently. Authenticated requests retrieve incident lists, detail views, evidence, and reports, and persist engineer feedback.
5. **Planned Investigation Loop (`ml/`, `retrieval/`):** Once implemented, `ml/anomaly/` will consume windowed metrics from TimescaleDB and events from Kafka to open incidents; `ml/ranking/` will rank suspect services using trace dependency graphs and past feedback; and `retrieval/` will execute hybrid `pgvector`/Loki/TimescaleDB lookups to generate evidence-grounded LLM reports.

---

## Technology Stack

| Technology | Version / Image | Responsibility in SentinelAI |
|---|---|---|
| **Python & FastAPI** | Python 3.11, FastAPI `0.115.0` | Powers the main SentinelAI REST API (`api/`) with SQLAlchemy `2.0.35`, Pydantic `2.9.2`, PyJWT, and bcrypt, as well as the three demo microservices (`telemetry/`). |
| **React, TypeScript & Vite** | React `18.3.1`, TS `5.6.2`, Vite `5.4.8` | Single-page investigation dashboard (`dashboard/`) using `react-router-dom` `6.26.2`. Built into static assets and served via `nginx:alpine` in Docker. |
| **OpenTelemetry** | OTel Python SDK `1.27.0`, Collector Contrib `0.109.0` | Instruments FastAPI endpoints, HTTPX outbound calls, custom metrics, and structured logs in demo services; Collector handles OTLP ingestion (`4317`/`4318`) and routing. |
| **Apache Kafka** | `apache/kafka:3.8.0` (KRaft mode) | Single-node Zookeeper-free event broker for `telemetry.metrics`, `telemetry.logs`, and `telemetry.traces`, accessed via `kafka-python-ng` `2.2.3`. |
| **PostgreSQL & pgvector** | `pgvector/pgvector:pg16` | Primary relational database (`sentinel_ai`) storing users, incidents, root causes, reports, and feedback; `vector` extension pre-enabled for planned semantic search. |
| **TimescaleDB** | `timescale/timescaledb:latest-pg16` | Time-series PostgreSQL store (`sentinel_metrics`) with `telemetry_metrics` and `telemetry_events` hypertables populated by `streaming/consumer.py`. |
| **Grafana Loki** | `grafana/loki:3.1.0` | Log aggregation backend ingesting OTLP logs from `otel-collector` and JSON streams from `streaming/consumer.py`. |
| **Redis** | `redis:7-alpine` | Running in Docker Compose (`:6379`) with health checks; provisioned for future API caching, rate limiting, and transient state (not yet wired into `api/`). |
| **Prometheus & Grafana** | Prometheus `v2.54.1`, Grafana `11.1.0` | Prometheus scrapes `otel-collector:8889` and `localhost:9090` every 10s; Grafana provides unified exploration with Prometheus, Loki, and TimescaleDB datasources pre-configured. |
| **Docker & Docker Compose** | Docker Compose v2 | Builds and networks all 14 services with health checks and persistent named volumes (`kafka_data`, `postgres_data`, `timescale_data`, `redis_data`, `loki_data`, `prometheus_data`, `grafana_data`). |
| **Planned ML & LLM Stack** | Placeholder modules (`ml/`, `retrieval/`) | Planned statistical/unsupervised anomaly detection (`ml/anomaly/`), graph-based causal ranking (`ml/ranking/`), and `pgvector` + BM25 hybrid RAG with LLM report synthesis (`retrieval/`). |

---

## Project Structure

```text
.
├── .env.example                          # Default environment variables for Docker Compose
├── .gitignore                            # Ignores Python caches, node_modules, dist/, .env
├── docker-compose.yml                    # Full 14-service local infrastructure & app stack
├── docs/
│   └── data-contracts.md                 # Canonical JSON schemas (Incident, RootCause, Report, Feedback)
├── api/
│   ├── Dockerfile
│   ├── requirements.txt
│   └── app/
│       ├── __init__.py
│       ├── auth.py                       # bcrypt password hashing, JWT creation/decoding, RBAC helpers
│       ├── config.py                     # Env-based settings (falls back to SQLite for local dev)
│       ├── database.py                   # SQLAlchemy engine, Base, and get_db dependency
│       ├── main.py                       # FastAPI entrypoint, CORS, startup table creation & seeding, /health
│       ├── models.py                     # ORM models: User, Incident, RootCause, Report, Feedback
│       ├── schemas.py                    # Pydantic request/response schemas
│       ├── seed.py                       # Idempotent seeder for 3 demo users & 3 mock incidents
│       └── routers/
│           ├── auth.py                   # POST /auth/login, GET /auth/me
│           └── incidents.py              # GET /incidents, GET /incidents/{id}, POST /feedback
├── dashboard/
│   ├── Dockerfile                        # Multi-stage Node 20 build -> Nginx runtime
│   ├── nginx.conf                        # SPA fallback routing on port 80
│   ├── package.json
│   ├── tsconfig.json
│   ├── vite.config.ts                    # Dev server configured on port 5173
│   ├── index.html
│   └── src/
│       ├── App.tsx                       # Router & ProtectedRoute wrapper
│       ├── main.tsx
│       ├── styles.css
│       ├── types.ts                      # TypeScript interfaces matching API schemas
│       ├── api/
│       │   └── client.ts                 # Fetch wrapper with JWT localStorage persistence
│       ├── components/
│       │   └── Layout.tsx                # Top navigation bar, role badge, sign-out action
│       ├── context/
│       │   └── AuthContext.tsx           # Auth state provider
│       └── pages/
│           ├── LoginPage.tsx             # Sign-in form + quick-fill demo account chips
│           ├── IncidentListPage.tsx      # Incident list with severity & status filters
│           └── IncidentDetailPage.tsx    # Root causes, evidence snippets, report, feedback form
├── infra/
│   ├── grafana/provisioning/datasources/
│   │   └── datasources.yaml              # Auto-provisions Prometheus, Loki, and TimescaleDB
│   ├── loki/loki-config.yaml             # TSDB v13 store + OTLP resource attribute indexing
│   ├── otel/otel-collector-config.yaml   # OTLP receivers -> batch -> Prometheus, Loki, debug
│   ├── postgres/init.sql                 # Enables pgvector (`CREATE EXTENSION IF NOT EXISTS vector`)
│   ├── prometheus/prometheus.yml         # Scrape jobs for Prometheus & otel-collector:8889
│   └── timescaledb/init.sql              # Creates telemetry_metrics & telemetry_events hypertables
├── streaming/
│   ├── Dockerfile
│   ├── README.md
│   ├── requirements.txt
│   ├── producer.py                       # Publishes sample events to telemetry.{metrics,logs,traces}
│   └── consumer.py                       # Consumes Kafka topics -> TimescaleDB & Loki HTTP push
├── telemetry/
│   ├── checkout/                         # Entry-point demo service (:8001) calling payment
│   │   ├── Dockerfile
│   │   ├── main.py
│   │   ├── otel_setup.py
│   │   └── requirements.txt
│   ├── payment/                          # Payment demo service (:8002) calling db-service
│   │   ├── Dockerfile
│   │   ├── main.py
│   │   ├── otel_setup.py
│   │   └── requirements.txt
│   ├── db-service/                       # Simulated PostgreSQL proxy (:8003) with bounded pool
│   │   ├── Dockerfile
│   │   ├── main.py
│   │   ├── otel_setup.py
│   │   └── requirements.txt
│   └── fault_injection/                  # Zero-dependency Python fault simulation scripts
│       ├── README.md
│       ├── inject_bad_deployment.py
│       ├── inject_db_pool_exhaustion.py
│       ├── inject_high_latency.py
│       └── reset_all.py
├── ml/                                   # Planned ML packages (placeholder skeletons)
│   ├── README.md
│   ├── anomaly/
│   │   ├── README.md
│   │   └── __init__.py
│   └── ranking/
│       ├── README.md
│       └── __init__.py
└── retrieval/                            # Planned hybrid RAG + LLM package (placeholder skeleton)
    ├── README.md
    └── __init__.py
```

---

## Getting Started

### Prerequisites

- **Docker** and **Docker Compose v2** (`docker compose`)
- **Python 3.11+** (optional — only needed to run fault-injection scripts or run `api/` / `streaming/` outside Docker)
- **Node.js 20+** (optional — only needed to run `dashboard/` locally with Vite)

### 1. Clone the Repository

```bash
git clone <repository-url>
cd "Sentinal AI"
```

### 2. Environment Configuration

`docker-compose.yml` defines defaults for every variable, so creating `.env` is optional. To customize ports, database credentials, or JWT settings:

```bash
cp .env.example .env
```

Key environment variables in [`.env.example`](./.env.example):
- **Databases & Cache:** `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `POSTGRES_PORT` (`5432`), `TIMESCALE_USER`, `TIMESCALE_PASSWORD`, `TIMESCALE_DB`, `TIMESCALE_PORT` (`5433`), `REDIS_PORT` (`6379`)
- **Kafka & Observability:** `KAFKA_PORT` (`9092`), `OTEL_GRPC_PORT` (`4317`), `OTEL_HTTP_PORT` (`4318`), `PROMETHEUS_PORT` (`9090`), `LOKI_PORT` (`3100`), `GRAFANA_PORT` (`3001`), `GRAFANA_ADMIN_USER`, `GRAFANA_ADMIN_PASSWORD`
- **API & Dashboard:** `API_PORT` (`8000`), `JWT_SECRET_KEY`, `JWT_ALGORITHM` (`HS256`), `JWT_EXPIRE_MINUTES` (`120`), `CORS_ORIGINS`, `DASHBOARD_PORT` (`3000`), `VITE_API_BASE_URL`

### 3. Start the Stack with Docker Compose

```bash
docker compose up --build
```

Run in detached mode with `docker compose up -d --build`. To stop all services and optionally wipe persistent volumes:

```bash
docker compose down
# Or remove database/Kafka/observability volumes as well:
docker compose down -v
```

### 4. Verify the Streaming Pipeline (Optional)

With the stack running, push a batch of sample telemetry events through Kafka (`telemetry.metrics`, `telemetry.logs`, `telemetry.traces`) into TimescaleDB and Loki:

```bash
docker compose exec streaming python producer.py --once
```

### 5. Local Development Without Docker (Optional)

If you want to iterate on the API or dashboard directly on your host:

**API** (defaults to `sqlite:///./sentinel_local.db` when `DATABASE_URL` is unset):
```bash
cd api
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

**Dashboard** (Vite dev server runs on port `5173`, which is included in default `CORS_ORIGINS`):
```bash
cd dashboard
npm install
npm run dev
```

### 6. Service URLs

| Service | URL | Notes |
|---|---|---|
| **SentinelAI Dashboard** | http://localhost:3000 | React + Vite UI served via Nginx (`:5173` in Vite dev mode) |
| **SentinelAI API (Swagger UI)** | http://localhost:8000/docs | OpenAPI docs; health check at `GET http://localhost:8000/health` |
| **Grafana** | http://localhost:3001 | Pre-configured Prometheus, Loki, and TimescaleDB datasources |
| **Prometheus** | http://localhost:9090 | Scrapes `otel-collector:8889` and Prometheus self-metrics |
| **Loki** | http://localhost:3100 | Log storage backend (`/otlp` and `/loki/api/v1/push`) |
| **OTel Collector** | `localhost:4317` / `4318` | OTLP gRPC (`4317`), OTLP HTTP (`4318`), Prometheus metrics (`8889`) |
| **Checkout Demo Service** | http://localhost:8001/docs | Calls `payment` -> `db-service` |
| **Payment Demo Service** | http://localhost:8002/docs | Calls `db-service` |
| **DB Demo Service** | http://localhost:8003/docs | Simulates bounded PostgreSQL connection pool (`DB_MAX_POOL_SIZE=10`) |

---

## Demo Credentials

> **Security Warning:** The credentials below are hardcoded in `api/app/seed.py`, `dashboard/src/pages/LoginPage.tsx`, and `docker-compose.yml` strictly for local development and evaluation. Never deploy these defaults or the default `JWT_SECRET_KEY` (`dev-secret-key-change-in-production`) to any shared or production environment.

### SentinelAI Application Accounts

| Username | Password | Role | Display Name | Permissions |
|---|---|---|---|---|
| `admin` | `admin123` | `admin` | Aarav Sharma (Admin) | View incidents/reports + submit feedback (`POST /feedback`) |
| `engineer` | `engineer123` | `engineer` | Maya Chen (SRE) | View incidents/reports + submit feedback (`POST /feedback`) |
| `viewer` | `viewer123` | `viewer` | Jordan Patel (Viewer) | Read-only access to incidents/reports (`POST /feedback` returns HTTP `403`) |

### Grafana Local Account

| Service | Username | Password |
|---|---|---|
| **Grafana** (`http://localhost:3001`) | `admin` | `admin` |

---

## Fault Injection

Once the Docker stack is running, you can generate baseline checkout traffic and trigger simulated failures across `checkout`, `payment`, and `db-service` to inspect real OpenTelemetry metrics, logs, and traces in Grafana, Prometheus, and Loki.

> **Note:** Fault injection drives live telemetry through the demo microservices and observability stack (`otel-collector`, Prometheus, Loki). Because `ml/anomaly/` and `ml/ranking/` are not yet implemented, injected faults do not automatically create new incidents in the SentinelAI dashboard.

### Baseline Traffic

```bash
curl -X POST http://localhost:8001/checkout \
  -H "Content-Type: application/json" \
  -d '{"order_id": "ord-101", "amount": 49.99}'
```

### Simulated Failure Scenarios

All scripts in `telemetry/fault_injection/` use only the Python standard library (`urllib`, `argparse`, `json`) and support `--no-reset` if you want the fault to remain active after the test requests complete.

1. **DB Connection-Pool Exhaustion** (`db-service` returns HTTP `503 PoolExhaustedError`, cascading to HTTP `502` on `payment` and `checkout`):
   ```bash
   python3 telemetry/fault_injection/inject_db_pool_exhaustion.py
   # Optional flags: --requests 5 --no-reset --db-url http://localhost:8003 --checkout-url http://localhost:8001
   ```
   Direct API toggle: `POST http://localhost:8003/fault/pool-exhaustion?enabled=true`

2. **Bad Deployment Regression** (`payment` simulates release `v1.4.0-broken` raising HTTP `500 KeyError 'currency_rate'`, cascading to HTTP `502` on `checkout`):
   ```bash
   python3 telemetry/fault_injection/inject_bad_deployment.py
   # Optional flags: --version v1.4.0-broken --requests 5 --no-reset
   ```
   Direct API toggle: `POST http://localhost:8002/fault/bad-deployment?enabled=true&version=v1.4.0-broken`

3. **High Latency Cascade** (`db-service` adds artificial delay per query, elevating end-to-end latency or causing `504` timeouts if upstream timeouts are exceeded):
   ```bash
   python3 telemetry/fault_injection/inject_high_latency.py
   # Optional flags: --latency-ms 2500 --requests 4 --no-reset
   ```
   Direct API toggles exist on all three services:
   - `POST http://localhost:8003/fault/high-latency?latency_ms=2000`
   - `POST http://localhost:8002/fault/high-latency?latency_ms=2000`
   - `POST http://localhost:8001/fault/high-latency?latency_ms=2000`

### Resetting All Faults

If you ran a scenario with `--no-reset` or toggled faults manually via HTTP, reset all three demo services back to healthy defaults with:

```bash
python3 telemetry/fault_injection/reset_all.py
```

Or reset individual services directly:

```bash
curl -X POST http://localhost:8001/fault/reset
curl -X POST http://localhost:8002/fault/reset
curl -X POST http://localhost:8003/fault/reset
```

---

## API Endpoints

### SentinelAI Core API (`http://localhost:8000`)

Interactive OpenAPI documentation is available at `http://localhost:8000/docs`.

| Method | Path | Auth / Role | Request Body / Params | Response |
|---|---|---|---|---|
| `GET` | `/health` | Public | — | `{"status": "ok" \| "degraded", "service": "sentinel-api", "database": "ok" \| "error: ..."}` |
| `POST` | `/auth/login` | Public | `{"username": string, "password": string}` | `TokenResponse` (`access_token`, `token_type`, `user`) |
| `GET` | `/auth/me` | Bearer JWT (any role) | — | `UserInfo` (`id`, `username`, `role`, `full_name`) |
| `GET` | `/incidents` | Bearer JWT (any role) | — | `IncidentSummary[]` ordered by `started_at` descending |
| `GET` | `/incidents/{incident_id}` | Bearer JWT (any role) | Path: `incident_id` | `IncidentDetail` (incident + ranked `root_causes` with `evidence`, `report`, and `feedback`) |
| `POST` | `/feedback` | Bearer JWT (`admin` or `engineer`; `viewer` gets `403`) | `{"incident_id": string, "root_cause_id": string \| null, "verdict": "correct" \| "incorrect" \| "uncertain", "comment": string \| null}` | `201 Created` returning `FeedbackOut` |

#### Example Request Flow

```bash
# 1. Authenticate and extract JWT
TOKEN=$(curl -s -X POST http://localhost:8000/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username": "engineer", "password": "engineer123"}' | python3 -c "import sys, json; print(json.load(sys.stdin)['access_token'])")

# 2. List incidents
curl -s http://localhost:8000/incidents \
  -H "Authorization: Bearer $TOKEN"

# 3. Get full detail for incident inc-1001
curl -s http://localhost:8000/incidents/inc-1001 \
  -H "Authorization: Bearer $TOKEN"

# 4. Submit engineer feedback
curl -s -X POST http://localhost:8000/feedback \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"incident_id": "inc-1001", "root_cause_id": "rc-1001-1", "verdict": "correct", "comment": "Pool saturation confirmed in Loki logs."}'
```

### Demo Telemetry Service Endpoints

| Service | Port | Endpoints |
|---|---|---|
| **checkout** | `8001` | `GET /health`, `POST /checkout`, `POST /fault/high-latency`, `POST /fault/reset` |
| **payment** | `8002` | `GET /health`, `POST /pay`, `POST /fault/bad-deployment`, `POST /fault/high-latency`, `POST /fault/reset` |
| **db-service** | `8003` | `GET /health`, `POST /query`, `POST /fault/pool-exhaustion`, `POST /fault/high-latency`, `POST /fault/reset` |

---

## Development Roadmap

### Completed
- [x] Full 14-service Docker Compose stack with health checks and persistent volumes
- [x] OpenTelemetry Collector, Prometheus, Loki, TimescaleDB hypertables, PostgreSQL (`pgvector`), Redis, and Grafana datasource provisioning
- [x] Three OpenTelemetry-instrumented FastAPI demo microservices (`checkout`, `payment`, `db-service`) emitting traces, metrics, and structured logs
- [x] Zero-dependency Python fault-injection scripts (`inject_db_pool_exhaustion.py`, `inject_bad_deployment.py`, `inject_high_latency.py`, `reset_all.py`)
- [x] FastAPI backend (`api/`) with SQLAlchemy models, idempotent demo seeding, JWT authentication, and RBAC (`admin`, `engineer`, `viewer`)
- [x] React + TypeScript + Vite dashboard (`dashboard/`) with login, incident list filtering, root-cause confidence bars, evidence viewer, report rendering, and feedback submission
- [x] Canonical payload specification in `docs/data-contracts.md`

### In Progress / Partial
- [ ] **Kafka Streaming Integration:** `streaming/producer.py` and `streaming/consumer.py` handle sample events to TimescaleDB and Loki; wiring `otel-collector` to export live microservice telemetry directly into Kafka topics is pending
- [ ] **Redis Integration:** Redis container is active in `docker-compose.yml` and ready for API response caching or rate limiting
- [ ] **Grafana Dashboards:** Prometheus, Loki, and TimescaleDB datasources are provisioned; pre-built dashboard JSON definitions are pending

### Planned
- [ ] **Anomaly Detection (`ml/anomaly/`):** Windowed statistical and unsupervised anomaly detection (Z-score, EWMA, Isolation Forest) over TimescaleDB metrics and Kafka streams
- [ ] **Automated Incident Correlation:** Grouping correlated cross-service anomalies into live `Incident` records in PostgreSQL
- [ ] **Causal Root-Cause Ranking (`ml/ranking/`):** Service dependency graph construction from traces and candidate scoring calibrated by engineer feedback
- [ ] **Hybrid Evidence Retrieval & LLM Reporting (`retrieval/`):** `pgvector` semantic search + keyword/BM25 + Loki/TimescaleDB evidence queries feeding grounded LLM postmortem report generation
- [ ] **Distributed Trace Storage & Testing:** Persistent trace backend integration (e.g., Tempo/Jaeger) and automated unit/integration test suites

---

## Team Members

- **Anshuman Nigam**
- **Angad Singh**
- **Anshika Trivedi**
- **Anubhav Dwivedi**
- **Devansh Goyal**
- **Anshuman Pratap Singh**

---

## License

No license has been specified for this repository yet.
