# SentinelAI — project status

Release candidate `1.0.0-rc1`. This file records what is implemented and verified, what
is implemented but not verified, what is missing, and what must happen before real paying
customers use it. Decisions are in [IMPLEMENTATION_PLAN.md](./IMPLEMENTATION_PLAN.md);
measured results are in [BENCHMARKS.md](./BENCHMARKS.md).

## Phase summary

| Phase | Scope | State |
|---|---|---|
| 1 | Audit, architecture decisions, environment | Done |
| 2 | Schema, migrations, authentication, authorization, multi-tenancy | Done, tested |
| 3 | Onboarding, API keys, OTLP ingestion (HTTP + gRPC) | Done, tested |
| 4 | Kafka pipeline, storage, rollups, retention | Done, tested |
| 5 | Anomaly detection, dependency graph, incident correlation | Done, tested on simulated and live demo faults |
| 6 | Root-cause ranking, evidence retrieval, investigation reports | Done, tested; LLM path tested with stub providers only |
| 7 | Frontend (public site + application) | Done; exercised by Playwright on Chromium |
| 8 | Notifications, usage metering, plans | Done, tested; no payment provider |
| 9 | Model lifecycle, fault injection, evaluation, benchmarks | Done; evaluation data is simulated or from the demo |
| 10 | Security hardening, observability, deployment, documentation | Done as self-review; no external audit; production overlay not exercised |

## Implemented and verified

Verified means an automated test or a recorded run exercised it against real PostgreSQL,
Redis and Kafka (not mocks).

- Registration, login, logout, server-side sessions with expiry / idle timeout /
  revocation, CSRF protection, password reset, email verification, invitations, four roles.
- Organizations, projects, environments, plan limits enforced on the server.
- Tenant isolation at the API and query layer, tested with a second organization probing
  every endpoint with the first one's identifiers.
- Ingestion keys: create, show once, rotate with grace period, revoke, expire.
- OTLP/HTTP ingestion in protobuf and JSON with gzip, and OTLP/gRPC; size limits; rate limits; monthly
  quota; deployment events; a real connection test from the dashboard.
- Kafka → PostgreSQL writer with at-least-once delivery and idempotent writes; replay,
  crash-before-commit, poison message, and database-outage behaviour.
- Redaction, timestamp normalization, attribute limits, series cardinality limit.
- Rollups, dependency edges (confirmed and inferred), log signatures, retention,
  partition management.
- Detection: robust baselines, cold start, traffic spike / starvation classification,
  metric signals, alert rules, new error signatures, Isolation Forest with gated promotion.
- Correlation into incidents, merge, severity, lifecycle, auto-resolve, reopen, timeline.
- Root-cause ranking with nine explainable factors and explicit uncertainty.
- Evidence collection, hybrid keyword + vector retrieval scoped by organization.
- Deterministic cited reports; LLM report validation (schema, citations, service names),
  prompt-injection neutralisation, quota, provider failure fallback.
- Notifications: in-app, email outbox, signed webhooks, Slack; routing rules; dedupe;
  retries; delivery history; SSRF protection.
- Usage metering and dashboard; plan structure for Free / Pro / Enterprise without prices.
- Model registry with promote / rollback; learned-ranker training with a quality gate.
- Dashboard: 9 public and 26 application routes on real data, with loading / empty /
  error states, search, filtering, sorting, pagination, time ranges, auto-refresh, dark
  and light themes, phone layout.
- Demo system: four instrumented services, load generator, ten fault scenarios,
  guarded runner, ground-truth labels.
- Standalone Python and Node.js examples run against the live gateway with a real key.
- Backup and restore scripts, including a restore drill into a scratch database.
- Health and readiness endpoints, JSON logs, Prometheus metrics, worker heartbeats.

## Implemented but not verified

| Item | Why it is unverified |
|---|---|
| Production overlay (`docker-compose.prod.yml`, Caddy, TLS) | Needs a public host and DNS; never started |
| Anthropic and OpenAI-compatible providers against real endpoints | No API key was used; adapters tested with stubs (the OpenAI-compatible adapter through a stubbed HTTP call) |
| Ollama profile | Defined; image never pulled |
| Monitoring profile: Loki and alert delivery | Prometheus scraped all four components, the seven alert rules loaded and the Grafana dashboard was provisioned in a local run. Loki has no log shipper and there is no Alertmanager, so alerts are evaluated but not delivered |
| Email delivery through a real SMTP relay | Only Mailpit |
| Slack delivery | URL validation and payload format only |
| Running several gateway / writer / pipeline instances | Designed for it (consumer group, locks); only one of each was run |
| Java, Go, .NET integration instructions | Standard OpenTelemetry configuration, not run |
| CI workflow | Written; never executed on GitHub |
| Browsers other than Chromium | Not run |
| Learned root-cause ranker in production use | Training and gating are tested; no model has been trained on real labels or promoted |

## Not implemented

- Payment provider integration (interface and local test provider only).
- Multi-factor authentication, SSO.
- PostgreSQL row-level security.
- High-availability configuration for PostgreSQL, Kafka, Redis; Kubernetes manifests.
- LSTM/TCN temporal anomaly model (deliberately: no real training data).
- MLflow / DVC (a database-backed registry and content-hashed datasets are used instead).
- Immediate purge of an organization's telemetry on deletion (it ages out by retention).
- Automated remediation (out of scope by design; mitigations are suggestions).
- Self-hosted fonts; Alertmanager; log shipping for the platform's own logs.
- Cross-encoder reranking for retrieval (metadata reranking only).

## Known bugs and rough edges

- A single very large project is limited by one Kafka partition (keyed by project).
- Late telemetry older than the rollup look-back (4 buckets) is stored but not reflected
  in aggregates.
- Log deduplication collapses byte-identical records with the same nanosecond timestamp.
- Retrieval: on the simulated benchmark, vector-only search ranked similar incidents
  better at 5 than the hybrid fusion (see BENCHMARKS.md); fusion weights are untuned.
- The first start downloads the embedding model (about 90 MB); until it is loaded, search
  uses a lexical fallback and documents are re-embedded afterwards.
- `scripts/demo_bootstrap.py` creates a new ingestion key on every run.
- Charts label the x-axis with times of day even when points are days (usage chart).
- Rate-limit client IPs depend on proxy headers.

## Before accepting real paying customers

1. Independent security audit and penetration test; fix findings (see SECURITY.md, O1–O14).
2. Evaluate detection and ranking on real production telemetry and real incidents; tune
   thresholds; collect engineer feedback as labels.
3. Deploy on real infrastructure with TLS, authenticated PostgreSQL / Redis / Kafka,
   backups on a schedule with tested restores, and monitoring with alert delivery.
4. Load-test at the intended scale with several gateway and writer instances; decide when
   raw telemetry moves to a dedicated store.
5. High availability and a disaster-recovery plan with stated RPO/RTO.
6. Integrate a payment provider; define prices; terms of service, privacy policy, data
   processing agreement, data-residency and deletion commitments.
7. Add MFA / SSO, immediate tenant data purge, self-hosted fonts.
8. Exercise the LLM path with a real provider, measure factual accuracy of its reports on
   labelled incidents, and document what data is sent to the provider.
9. Run CI and add browser coverage beyond Chromium.
10. On-call runbooks for SentinelAI itself.

## Resuming work

- Backend virtualenv: `api/.venv` (Python 3.12 via `uv`). Host Python is 3.14.
- Compose project name `sentinelai`; the original scaffold's `sentinalai_*` Docker volumes
  were left untouched and are unused.
- Databases in the development PostgreSQL: `sentinel` (stack), `sentinel_test` (pytest),
  `sentinel_eval` (offline evaluation).
- Nothing has been committed or pushed. The working tree contains all changes.
