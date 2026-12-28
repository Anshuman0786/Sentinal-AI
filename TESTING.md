# Testing

This document describes what is tested, how to run each layer, and what is not tested. Commands are run from the repository root unless a `cd` is shown.

Related documents: [CONTRIBUTING.md](CONTRIBUTING.md) (development setup), [DEPLOYMENT.md](DEPLOYMENT.md) (running the stack), [BENCHMARKS.md](BENCHMARKS.md) (measured results), [API_DOCUMENTATION.md](API_DOCUMENTATION.md).

## Test layers

| Layer | Location | Runs against | What it proves |
| --- | --- | --- | --- |
| Backend tests | `api/tests/` (8 modules, 72 test functions) | Real PostgreSQL, Redis and Kafka; in-process API and gateway | Authentication, roles, tenant isolation, the ingestion path and its failure modes, detection through reporting on simulated incidents, model lifecycle |
| Dashboard unit tests | `dashboard/src/**/*.test.ts(x)` (3 files) | jsdom, no backend | The HTTP client, shared UI components and formatting behave as specified |
| Dashboard end-to-end tests | `dashboard/e2e/*.spec.ts` (3 specs) | A running stack, Chromium | A new customer can onboard and see telemetry; an injected fault can be investigated in the UI; pages fit a phone screen |
| Offline evaluation | `api/app/evaluation/offline.py` | A dedicated database, simulated telemetry | Detection and root-cause ranking scored against known ground truth |
| Load test | `api/app/evaluation/loadtest.py` | A running stack | Ingest throughput, storage drain and query latency at a target event rate |
| Live evaluation | `scripts/live_eval.py` | A running stack with the demo profile | Detection and ranking on real fault injection in the demo services |
| Manual walkthrough | This document | A running stack | The full customer journey, by hand |

The backend tests use no mocks for storage: the schema depends on table partitioning, pgvector and full-text search, so they run against a real PostgreSQL database (`api/tests/conftest.py`). External providers (LLM, SMTP, webhooks) are replaced by stubs or monkeypatched transports.

## Backend tests

### Prerequisites

- Python 3.12 virtualenv at `api/.venv`:

  ```bash
  cd api
  uv venv --python 3.12 .venv
  uv pip install --python .venv/bin/python -r requirements-dev.txt
  ```

- The Compose `postgres`, `redis` and `kafka` services running and reachable on `localhost` (ports 5432, 6379, 9092):

  ```bash
  docker compose up -d postgres redis kafka
  ```

The tests isolate themselves from a development stack that is running at the same time:

| Resource | What the tests use | Override |
| --- | --- | --- |
| PostgreSQL | A separate database, `sentinel_test`, created on first run and migrated with Alembic. Every test starts by truncating all of its tables. | `TEST_DATABASE_URL` |
| Redis | Database 15, flushed before every test | `TEST_REDIS_URL` |
| Kafka | Topics prefixed `sentineltest` (2 partitions each), created by the test session | `KAFKA_BOOTSTRAP_SERVERS` |
| Gateway gRPC port | 24317 (so the in-process gateway does not collide with a running one) | |

The test configuration also sets `SENTINEL_ENV=test`, `EMBEDDING_PROVIDER=hash`, `LLM_PROVIDER=none`, `AGG_BUCKET_SECONDS=60`, an empty `SMTP_HOST` and `MODEL_DIR=/tmp/sentinel-test-models`.

If no Kafka broker is reachable, the tests that need Kafka (all of `test_ingestion.py`) are skipped rather than failed. PostgreSQL and Redis are required for every test.

### Commands

```bash
cd api
.venv/bin/python -m pytest -q                              # everything
.venv/bin/python -m pytest -q tests/test_tenant_isolation.py   # one module
.venv/bin/python -m pytest -q -m "not kafka"               # skip the Kafka tests
.venv/bin/python -m pytest -q -k replay                    # by name
.venv/bin/ruff check app tests                             # lint
.venv/bin/alembic upgrade head && .venv/bin/alembic check  # migrations match the models
```

`alembic` uses `DATABASE_URL`, which defaults to the development database on `localhost`. `pytest.ini` sets a 120-second timeout per test.

### Modules

| Module | Tests | Covers |
| --- | --- | --- |
| `test_auth.py` | 15 | Registration creates the user, organization and owner membership; Argon2 password hashing; session tokens stored only as hashes; weak and duplicate registration rejected; identical responses for wrong password and unknown user; protected endpoints require a session; CSRF token required for cookie sessions on unsafe methods; logout, expiry, idle timeout and revocation; email verification; single-use password reset that revokes sessions; login rate limiting; security headers and sanitised error bodies |
| `test_rbac.py` | 9 | Invited users join with the assigned role; viewers are read-only; developers manage projects and keys but not the team; admins cannot grant or remove ownership; the last owner cannot leave or be demoted; invitations are bound to an email and single-use; plan limits enforced server-side; key rotation and revocation; audit log entries for security actions |
| `test_tenant_isolation.py` | 8 | See [Tenant isolation](#tenant-isolation-tests) |
| `test_ingestion.py` | 13 | See [Ingestion and Kafka failure modes](#ingestion-and-kafka-failure-mode-tests) |
| `test_pipeline.py` | 9 | See [Simulated pipeline scenarios](#simulated-pipeline-scenarios) |
| `test_api_workflow.py` | 4 | Dashboard-facing queries over a simulated incident return real data; incident lifecycle, assignment and feedback; another tenant cannot see or change the incident through any path; marking an anomaly as a false positive suppresses it and queues re-analysis |
| `test_investigation.py` | 10 | A grounded LLM report is accepted and metered; untrusted log text is escaped in the prompt; ungrounded reports (an invented evidence citation, a symptom with no valid evidence) are rejected; provider timeout falls back to the deterministic report; the monthly LLM quota is enforced; the OpenAI-compatible adapter against a local stub endpoint; search never returns another organization's documents; webhook URLs to internal addresses are refused; the channel API hides secrets; webhook delivery is signed, retried and de-duplicated |
| `test_mlops.py` | 4 | Model registry promote and rollback keep history; the Isolation Forest flags outliers and is reproducible; a newer model does not replace production unless it earns it; the learned ranker needs enough labels and is never promoted automatically |

### Ingestion and Kafka failure-mode tests

`test_ingestion.py` sends OTLP requests to the in-process gateway, which produces to the real broker, and then runs the telemetry writer against the test topics.

| Test | Scenario | Asserted outcome |
| --- | --- | --- |
| `test_requires_valid_key` | Missing or wrong key | `401` |
| `test_traces_logs_metrics_are_stored_under_the_keys_scope` | All three signals | Rows are stored under the key's organization, project and environment |
| `test_json_and_gzip_encodings_are_accepted` | OTLP/JSON and gzip | Accepted and stored |
| `test_malformed_and_oversized_payloads_are_rejected` | Garbage protobuf, broken JSON, wrong content type, body over 4 MiB, gzip bomb over 16 MiB | `400`, `400`, `415`, `413`, `413` |
| `test_revoked_key_stops_working` | Key revoked through the API | Next export returns `401` |
| `test_replaying_messages_does_not_duplicate_rows` | **Replay.** The consumer is rewound and the same three Kafka messages are processed twice | Span, log, metric-point and service row counts are unchanged |
| `test_worker_crash_before_commit_redelivers_without_duplicates` | **Crash before commit.** The writer commits the database transaction, then "crashes" before committing the Kafka offset; a second writer starts in the same consumer group | The message is redelivered to the second writer and no duplicate rows appear |
| `test_poison_message_goes_to_dlq_and_does_not_block_the_batch` | **Poison message.** An undecodable payload and a message with an unknown schema header are produced next to a valid export | Both bad messages arrive on the dead-letter topic with a `dlq_reason` header; the valid message in the same batch is stored |
| `test_database_outage_is_retried_without_losing_the_batch` | **Database outage.** Persistence raises a connection error twice, then succeeds | The batch is retried and stored; nothing is dead-lettered or dropped |
| `test_deployment_events_and_version_change_detection` | The same deployment event reported twice; an invalid event; a `service.version` change | One stored event for the repeated report; `400` for the invalid one; one `detected` deployment event |
| `test_sensitive_values_are_redacted_before_storage` | Email, password, card number, bearer token and API key in a log body and attributes | None of the values are present in storage |
| `test_series_cardinality_limit` | 20 metric series with a limit of 5 | 5 series and 5 points stored |
| `test_monthly_quota_is_enforced_at_the_gateway` | Monthly event quota exhausted | `429` with a quota message |

These tests demonstrate at-least-once delivery with idempotent writes on a single broker. They do not test broker failover.

### Tenant-isolation tests

Isolation is tested in two places.

`test_tenant_isolation.py` creates two organizations, each with a project and a key, and asserts that organization A:

- sees only its own organization in listings;
- receives the same `404` body for organization B as for a random id;
- cannot read B's organization, members, invitations, audit log or projects;
- cannot reach B's project, keys or onboarding data by placing B's project id under A's own organization path, and cannot rename or archive it;
- cannot create a key for B's environment, or revoke or rotate B's key;
- cannot revoke B's invitation or change or remove B's members;

and that B's data is unchanged afterwards. It also asserts that listed keys never contain the plaintext.

`test_api_workflow.py::test_other_tenant_cannot_see_or_touch_the_incident` builds a real incident for one organization and asserts that a second organization gets `404` for the incident, its reports and evidence, every telemetry query on the victim's environment, a known trace id requested through its own environment, and every mutating action (resolve, feedback, assign, false-positive), both through the victim's organization path and through its own path with the victim's resource ids. Search from the second organization returns nothing.

`test_investigation.py::test_search_never_returns_another_organizations_documents` covers retrieval separately.

### Simulated pipeline scenarios

`test_pipeline.py` uses `app.evaluation.simulator.Simulator` to write synthetic spans, logs and metrics for a four-service topology (`checkout → payment → db-service`, `checkout → inventory → db-service`) through the real normalisation and storage code. It then runs the real rollup, detection, correlation, ranking, evidence and report code bucket by bucket. Each scenario uses 26 baseline buckets of 60 seconds at 30 requests per bucket before the fault.

| Test | Simulated scenario | Asserted outcome |
| --- | --- | --- |
| `test_healthy_traffic_produces_no_anomalies` | No fault | No failure anomalies and no incident |
| `test_traffic_spike_is_not_treated_as_a_failure` | 5× traffic, no failures | The spike is recorded as a `traffic_spike` anomaly; no incident |
| `test_cascading_database_failure_becomes_one_incident_with_correct_root_cause` | `db_pool_exhaustion` | One incident covering the affected services, `db-service` ranked first, evidence and a deterministic report |
| `test_reprocessing_the_same_buckets_creates_no_duplicates` | The same buckets processed again | No duplicate anomalies, incidents or timeline entries |
| `test_bad_deployment_is_attributed_to_the_deployed_service` | `bad_deployment` on `payment` | `payment` ranked first |
| `test_latency_incident_is_attributed_by_exclusive_time` | `db_latency` | The service whose own processing time grew is ranked first |
| `test_unreachable_dependency_is_identified_without_its_own_telemetry` | `db_unavailable` (no spans from `db-service`) | The unreachable dependency is identified from its callers' spans |
| `test_incident_recovers_auto_resolves_and_notifies_once` | Fault followed by 24 recovery buckets | The incident resolves automatically and notifications are created once |
| `test_cold_start_service_uses_static_thresholds` | A fault after one baseline bucket | Detection uses the cold-start thresholds |

Results on simulated traffic describe behaviour on that generator. They are not a substitute for evaluation on production telemetry.

## Dashboard unit tests

```bash
cd dashboard
npm ci
npm run typecheck
npm test
npm run build
```

`npm test` runs Vitest once in jsdom (`vite.config.ts`, `src/test/setup.ts`).

| File | Covers |
| --- | --- |
| `src/api/http.test.ts` | URL building drops empty parameters; requests send the session cookie and never a stored token; the CSRF cookie is echoed on unsafe requests only; API errors become `ApiError` with the server message and field errors; the auth layer is notified when a session expires, except on auth endpoints; an unreachable API produces a readable message |
| `src/components/ui.test.tsx` | `DataState` shows loading, then an error with retry, then an explicit empty state; `Pagination` hides for a single page and moves by page size; `ConfirmButton` does nothing until confirmed and closes on Escape; `LineChart` says there is no data instead of drawing a line, and draws gaps for missing values rather than interpolating |
| `src/lib/format.test.ts` | Formatting never invents a value for missing data; durations, ratios, counts and rates; human labels for signals |

## Dashboard end-to-end tests

The Playwright tests run against a live stack, not mocks (`dashboard/playwright.config.ts`). One worker, no retries, a 90-second timeout per test, traces and screenshots kept on failure.

```bash
cd dashboard
npx playwright install chromium     # once
npm run test:e2e
```

| Setting | Default | Override |
| --- | --- | --- |
| Dashboard URL | `http://localhost:3000` | `E2E_BASE_URL` |
| Ingestion URL | `http://localhost:4318` | `E2E_INGEST_URL` |

| Spec | Project | What it covers | Prerequisites |
| --- | --- | --- | --- |
| `e2e/onboarding.spec.ts` | desktop (Desktop Chrome) | A new user registers, lands on Integrations, creates a project and a key (shown once), runs the connection test, then the test itself sends an OTLP/JSON trace and error log with the key; the log is searchable, the secret in it is redacted, the trace and service appear, the key list shows only the prefix, and signing out ends the session. A second test checks the wrong-password message and the redirect of unauthenticated users. | Core stack running. Registration enabled. Creates a new account on each run. |
| `e2e/incident.spec.ts` | desktop | Every application page renders without errors on the demo workspace and the dependency map shows the four demo services. The first incident shows ranked candidates, a report labelled as deterministic or LLM-generated, evidence, and citations that resolve to evidence on the page; it is then acknowledged, resolved with a note and rated, and the feedback appears in history. | Demo workspace (below). The whole file is skipped when `.demo-credentials.json` is absent; the investigation test is skipped when no incident exists yet. |
| `e2e/responsive.spec.ts` | mobile (Pixel 7) | Public pages have no horizontal overflow on a phone. With the demo workspace, six application pages also fit and the navigation drawer works. | Public-pages test: core stack. Application-pages test: demo workspace; skipped otherwise. |

Demo workspace for `incident.spec.ts` and the second half of `responsive.spec.ts`:

```bash
# .env must contain ALLOW_FAULT_INJECTION=true before the stack starts
python3 scripts/demo_bootstrap.py
docker compose --profile demo up -d --build
# wait about 6 minutes for baselines, then:
python3 telemetry/fault_injection/run_scenario.py run db_pool_exhaustion --duration 150
```

`incident.spec.ts` resolves and rates the first incident it finds, so it changes the state of the demo workspace.

## Manual end-to-end walkthrough

This walks the 16-step customer journey by hand. Part A is what a new customer does with their own application. Part B continues on the bundled demo system, because fault injection exists only in the demo services.

### Before you start

```bash
cp .env.example .env
# edit .env: set ALLOW_FAULT_INJECTION=true
docker compose up -d --build
docker compose ps
```

Wait until `api`, `ingest` and `dashboard` are healthy. Mail sent by the stack is caught by Mailpit at `http://localhost:8025`.

### Part A: a new customer connects an application

| Step | Action | Expected result |
| --- | --- | --- |
| 1. Register | Open `http://localhost:3000`, choose **Create an account**, fill in name, email, organization name and a password of at least 10 characters. | You are signed in and taken to the Integrations page. A verification email is in Mailpit. |
| 2. Organization | Open **Settings** and **Team**. | The organization you named exists and you are its `owner`. |
| 3. Project | On **Integrations**, enter a project name and select **Create project**. | The project has `production`, `staging` and `development` environments. Connection status shows `Waiting for first event`. |
| 4. Key | Select **Create key for …**. Copy the key. | A key starting with `snt_` is shown once. **API keys** lists it by prefix only. |
| 5. Connect a sample app | Run the Python example with the key (commands below). | The app starts on port 8080. |
| 6. Telemetry | Send the requests below. | Connection status changes to `Receiving telemetry`. **Services** lists `orders-api`; **Traces** shows `POST /orders`; **Logs** shows the error log from `/fail`. **Run connection test** reports all three stages as ok. |

```bash
cd examples/python-fastapi
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

export OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
export OTEL_EXPORTER_OTLP_HEADERS=x-sentinel-key=<INGEST_KEY>
export OTEL_SERVICE_NAME=orders-api
export OTEL_RESOURCE_ATTRIBUTES=service.version=1.0.0
export OTEL_LOGS_EXPORTER=otlp
opentelemetry-instrument uvicorn app:app --port 8080
```

In a second terminal:

```bash
curl -X POST localhost:8080/orders -H 'content-type: application/json' -d '{"sku":"widget","quantity":2}'
curl -X POST localhost:8080/orders -H 'content-type: application/json' -d '{"sku":"gizmo"}'
curl localhost:8080/fail
```

### Part B: baseline, fault, incident, investigation

`scripts/demo_bootstrap.py` performs steps 1 to 4 for a demo account through the same public API (register, organization, a project flagged as demo, a key), writes `DEMO_INGEST_KEY` to `.env` and saves the sign-in details in `.demo-credentials.json` (gitignored).

```bash
python3 scripts/demo_bootstrap.py
docker compose --profile demo up -d --build
```

Sign in at `http://localhost:3000/login` with the email and password the script printed.

| Step | Action | Expected result |
| --- | --- | --- |
| 7. Baseline | Leave the demo running for at least 6 minutes. The load generator sends 5 requests per second to `checkout`. | **Services** shows `checkout`, `payment`, `inventory`, `db-service` as healthy. **Dependency map** shows `checkout → payment → db-service` and `checkout → inventory → db-service`. |
| 8. Inject a fault | Run the command below. | The runner prints that the fault is enabled, holds it for 120 seconds, then resets it. |
| 9. Anomaly | Open **Anomalies** during the fault. | Within a few aggregation intervals (15 seconds each in the local stack), open anomalies appear for the affected services. |
| 10. Incident | Open **Incidents**. | One incident groups the anomalies. Its affected services include the callers of `db-service`. |
| 11. Ranking | Open the incident. | **Root-cause candidates** lists ranked services with a ranking score and the factors behind it. For `db_pool_exhaustion` the ground truth is `db-service`. |
| 12. Evidence | Scroll to the evidence section. | Evidence items (traces, logs, metrics, events) with keys such as `E1`. |
| 13. Report | Scroll to **Investigation report**. | A report labelled `Deterministic report · not LLM-generated` unless an LLM provider is configured. Its citations link to evidence items on the page. |
| 14. View | Follow a citation; open a linked trace. | The cited evidence is highlighted; the trace view shows the failing spans. |
| 15. Acknowledge and resolve | Select **Acknowledge**, then enter a note and select **Resolve**. If the incident was already resolved automatically, select **Reopen** first. | Status changes to `acknowledged`, then `resolved`; the note appears in the timeline. |
| 16. Feedback | Rate the root cause as **Correct** (or incorrect, naming the real service). | `Feedback recorded` is shown; the entry appears on the **Feedback** page. |

```bash
python3 telemetry/fault_injection/run_scenario.py list
python3 telemetry/fault_injection/run_scenario.py run db_pool_exhaustion --duration 120
```

To also record the ground-truth label through the API, export the variables that `demo_bootstrap.py` prints (`SENTINEL_API_URL`, `SENTINEL_API_TOKEN`, `SENTINEL_ORG_ID`, `SENTINEL_ENV_ID`) before running the scenario. The scenarios and their true root causes are listed in [`telemetry/fault_injection/README.md`](telemetry/fault_injection/README.md).

The same steps can be checked from the command line with the demo account's token:

```bash
API=http://localhost:8000/api/v1
TOKEN=$(jq -r .api_token .demo-credentials.json)
ORG=$(jq -r .org_id .demo-credentials.json)
ENV=$(jq -r .env_id .demo-credentials.json)
AUTH="Authorization: Bearer $TOKEN"

curl -s "$API/orgs/$ORG/envs/$ENV/anomalies?status=open" -H "$AUTH" | jq '.items[] | {service, signal, severity, detector}'
curl -s "$API/orgs/$ORG/incidents?env_id=$ENV&sort=recent&limit=1" -H "$AUTH" | jq '.items[0] | {id, number, title, status, root_cause_service}'
INCIDENT=$(curl -s "$API/orgs/$ORG/incidents?env_id=$ENV&sort=recent&limit=1" -H "$AUTH" | jq -r '.items[0].id')
curl -s "$API/orgs/$ORG/incidents/$INCIDENT" -H "$AUTH" | jq '{candidates: [.candidates[] | {rank, service, score}], evidence: (.evidence | length), report: .report.generator}'
```

The saved token is a session token and expires like any session (7 days, or 12 hours idle, by default). Running `demo_bootstrap.py` again signs in again and saves a new token; it also creates a new ingestion key and rewrites `DEMO_INGEST_KEY`.

Notes:

- With the default project settings an incident resolves automatically 15 minutes after its signals recover.
- Scenarios run close together are merged into one incident by design (the correlation window is 600 seconds by default).
- `db_unavailable` stops and starts the `db-service` container.

## Offline evaluation

`python -m app.evaluation.offline` runs every simulated fault scenario, plus healthy and traffic-spike controls, through the real storage, rollup, detection, correlation, ranking, evidence and report code and scores the outcome against ground truth. It also scores two simple baselines: static-threshold alerting and "blame the service with the most errors".

It creates organizations and telemetry, so it needs its own database. Do not point it at a database you use for anything else.

```bash
docker compose exec postgres createdb -U sentinel sentinel_eval

cd api
export DATABASE_URL=postgresql+psycopg://sentinel:sentinel_dev_password@localhost:5432/sentinel_eval
.venv/bin/alembic upgrade head
.venv/bin/python -m app.evaluation.offline --seeds 3 --out ../eval/results
```

| Option | Default | Meaning |
| --- | --- | --- |
| `--seeds` | 3 | Runs per scenario with different random seeds |
| `--ratios` | `1.0,0.6` | Fraction of requests affected by the fault |
| `--scenarios` | all | Comma-separated subset |
| `--out` | `../eval/results` | Output directory; writes `offline-<timestamp>.json` |

The `createdb` and `alembic` steps above are the standard way to prepare a database; the module itself only requires that `DATABASE_URL` points at a migrated database. All numbers it produces describe simulated traffic. Reported results are in [BENCHMARKS.md](BENCHMARKS.md).

## Load test

`python -m app.evaluation.loadtest` runs against a live stack. It registers a throwaway account, project and key through the public API, sends OTLP traces, logs and metrics to the gateway at a target event rate, waits for the telemetry writer to store everything, then times the main dashboard queries. It records container CPU and memory during the run (`docker stats`) and table growth.

```bash
cd api
export DATABASE_URL=postgresql+psycopg://sentinel:sentinel_dev_password@localhost:5432/sentinel
.venv/bin/python -m app.evaluation.loadtest --rate 1000 --duration 60 --out ../eval/results
```

| Option | Default | Meaning |
| --- | --- | --- |
| `--api` | `http://localhost:8000` | REST API base URL |
| `--ingest` | `http://localhost:4318` | Ingestion gateway URL |
| `--rate` | 1000 | Target telemetry events per second (spans + logs + metric points) |
| `--duration` | 60 | Seconds of load |
| `--traces-per-request` | 8 | Traces per export request |
| `--drain-timeout` | 120 | Seconds to wait for storage to catch up |
| `--api-repeats` | 40 | Repetitions of each timed query |
| `--out` | `../eval/results` | Output directory |

`DATABASE_URL` is needed only to count stored rows and table size. The run creates a new organization in the target stack and is subject to that organization's Free-plan limits (request rate per key and monthly events). The client runs on the same machine as the stack, so results describe a single-host setup.

## Live evaluation

`scripts/live_eval.py` injects each demo fault scenario in turn and scores what SentinelAI reports through the API: whether an incident was opened, how many, the rank of the true root-cause service, the category, and detection latency.

```bash
python3 scripts/demo_bootstrap.py
CORRELATION_WINDOW_SECONDS=120 docker compose --profile demo up -d --build
# wait at least 6 minutes for baselines, then:
python3 scripts/live_eval.py --duration 120 --settle 240
```

| Option | Default | Meaning |
| --- | --- | --- |
| `--duration` | 120 | Seconds each fault is held |
| `--settle` | 240 | Seconds to wait after each fault for recovery and re-analysis |
| `--only` | all | Comma-separated scenario names |
| `--out` | `eval/results` | Output directory; writes `live-<timestamp>.json` |

Scenarios run back to back, so the stack must run with a short correlation window (`CORRELATION_WINDOW_SECONDS=120`), and the script sets the demo project's automatic resolution to 60 seconds. Otherwise consecutive faults would be merged into one incident by design. Both settings are recorded in the output. A full run over the ten scenarios takes about an hour with the defaults. The script changes demo project settings and should not be run while someone else is using the demo workspace.

## Continuous integration

`.github/workflows/ci.yml` runs on pushes to `main` and on pull requests. It has three jobs.

| Job | Steps |
| --- | --- |
| `backend` | Starts `pgvector/pgvector:pg16`, `redis:7-alpine` and `apache/kafka:3.8.0` as service containers; installs `requirements-dev.txt` on Python 3.12; `ruff check app tests`; `alembic upgrade head && alembic check`; `pytest -q`; `pip-audit -r requirements.txt` |
| `dashboard` | Node.js 20; `npm ci`; `npm run typecheck`; `npm test`; `npm run build`; `npm audit --omit=dev --audit-level=high` |
| `images` | `docker compose build api dashboard`; builds the demo service image from `telemetry/` |

CI does not run the Playwright tests, the offline evaluation, the load test or the live evaluation.

## What is not tested

- **Browsers.** End-to-end tests run on Chromium only (a desktop profile and an emulated Pixel 7). Firefox, Safari and real mobile devices are not tested.
- **Clustered infrastructure.** Everything runs against a single Kafka broker with replication factor 1 and a single PostgreSQL instance. Broker failover, partition reassignment under load, PostgreSQL replication and failover are not tested.
- **Multiple instances.** The code is written so that several gateway, writer and pipeline instances can run, and one test runs two writers in sequence in the same consumer group, but concurrent multi-instance operation is not covered by automated tests.
- **Real LLM providers.** No test calls Anthropic or any hosted model. The provider adapters are tested with a fake provider and, for the OpenAI-compatible adapter, a monkeypatched local endpoint. The Ollama profile was not exercised.
- **Real email and chat delivery.** SMTP is disabled in the backend tests and caught by Mailpit in the local stack. No message was delivered through a real SMTP relay or to a real Slack workspace. Webhook delivery is tested with a monkeypatched transport.
- **Java, Go and .NET integrations.** The instructions in [INTEGRATION_GUIDE.md](INTEGRATION_GUIDE.md) for these languages were not run.
- **The production overlay.** `docker-compose.prod.yml` and the Caddy configuration (public DNS, certificate issuance, gRPC through the proxy) are not covered by automated tests.
- **Backup and restore.** `scripts/backup.sh` and `scripts/restore.sh` have no automated test; [DEPLOYMENT.md](DEPLOYMENT.md#restore-verification-drill) describes a manual drill.
- **Long-running behaviour.** Retention, partition rotation and model retraining over days or weeks are not covered by automated tests.
- **Security testing.** There has been no independent security review or penetration test.
- **Production telemetry.** All detection and ranking results come from the simulator or the bundled demo services.
