# Contributing

This document explains how the repository is organised, how to set up a development environment, the conventions the code follows, and how to make the most common kinds of change.

Related documents: [ARCHITECTURE.md](ARCHITECTURE.md), [TESTING.md](TESTING.md), [DEPLOYMENT.md](DEPLOYMENT.md), [API_DOCUMENTATION.md](API_DOCUMENTATION.md), [SECURITY.md](SECURITY.md).

## Repository layout

| Path | Contents |
| --- | --- |
| `api/` | Backend: REST API, ingestion gateway, workers, migrations, tests. One Python package (`app`) and one Docker image. |
| `dashboard/` | Web UI: React 18, TypeScript, Vite. Unit tests (Vitest) and end-to-end tests (Playwright). |
| `telemetry/` | Bundled demo system: four FastAPI microservices, a load generator and the fault-injection runner. Not part of the product. |
| `examples/` | Standalone sample applications and a Collector configuration that send telemetry using only standard OpenTelemetry packages |
| `infra/` | Configuration mounted into containers: Kafka topic creation, PostgreSQL init, demo Collector, Caddy proxy, Prometheus, Grafana, Loki |
| `scripts/` | Operational scripts: `backup.sh`, `restore.sh`, `demo_bootstrap.py`, `live_eval.py` |
| `eval/results/` | JSON output of evaluation and load-test runs |
| `.github/workflows/ci.yml` | Continuous integration |
| `docker-compose.yml`, `docker-compose.prod.yml` | Local stack and production overlay |
| `.env.example` | Template for `.env` |

### `api/`

| Path | Contents |
| --- | --- |
| `app/` | Application package (below) |
| `alembic/`, `alembic.ini` | Database migrations |
| `tests/` | Backend tests and fixtures (`conftest.py`) |
| `requirements.txt`, `requirements-dev.txt` | Runtime and development dependencies |
| `ruff.toml`, `pytest.ini` | Lint and test configuration |
| `Dockerfile` | Backend image |

### `api/app/`

| Module or package | Responsibility |
| --- | --- |
| `main.py` | REST API application: middleware, security headers, error handlers, health and metrics endpoints |
| `config.py` | Validated settings from environment variables, including the production startup checks |
| `db.py` | SQLAlchemy engine, session factory, declarative base, advisory-lock helper |
| `deps.py` | Request dependencies: authentication, CSRF, tenant context (`OrgContext`), role checks |
| `cache.py` | Redis client and the fixed-window rate limiter with an in-process fallback |
| `identity.py` | Account business logic: sessions, one-time tokens, organization and project creation |
| `audit.py` | Audit-log helper |
| `observability.py` | JSON logging and all Prometheus metric definitions |
| `routers/` | REST endpoints mounted under `/api/v1`: `auth`, `orgs`, `projects`, `telemetry`, `incidents`, `platform`, plus shared helpers in `common` |
| `models/` | ORM models: `identity` (users, sessions, organizations, memberships, invitations, audit log), `tenancy` (projects, environments, keys, services, rollup tables), `incidents` (anomalies, incidents, candidates, evidence, reports, feedback, runbooks, search documents), `platform` (alert rules, notifications, subscriptions, usage, model versions, worker heartbeats) |
| `security/` | Password hashing (`passwords`), opaque tokens and API keys (`tokens`), secret encryption and webhook signing (`crypto`), telemetry redaction (`redaction`), webhook URL validation (`ssrf`) |
| `ingest/` | Ingestion gateway: HTTP and gRPC servers (`server`), OTLP parsing and limits (`otlp`), key resolution, rate limits and quota accounting (`auth`) |
| `streaming/` | Kafka topic names and message contract (`topics`), acknowledged producer (`producer`) |
| `telemetry/` | OTLP normalisation (`normalize`), idempotent storage (`storage`), partitioned table DDL and partition lifecycle (`schema`, `tables`), rollups (`rollups`), retention (`retention`), log templating (`signatures`), OTLP request builders for tests (`factory`) |
| `workers/` | Long-running processes: Kafka → PostgreSQL writer (`telemetry_writer`), analysis pipeline (`pipeline`), shared plumbing (`base`) |
| `detection/` | Anomaly detectors: statistical baselines (`baseline`), orchestration and reconciliation (`engine`), Isolation Forest (`iforest`) |
| `correlation/` | Service dependency graph (`graph`), anomaly-to-incident correlation and incident lifecycle (`engine`) |
| `rca/` | Root-cause ranking (`ranker`) |
| `retrieval/` | Embeddings (`embeddings`), hybrid search (`search`), evidence collection and incident indexing (`evidence`) |
| `investigation/` | Report schema and grounding validation (`schema`), deterministic report (`deterministic`), LLM providers (`llm`), orchestration (`engine`) |
| `notifications/` | In-app, email, webhook and Slack notifications with an outbox (`dispatch`), SMTP and email outbox (`email`) |
| `billing/` | Plan definitions and quotas (`plans`), usage metering (`usage`), billing-provider interface with a local test provider (`provider`) |
| `mlops/` | Model registry (`registry`), learned-ranker training (`ranker_training`), command-line interface (`cli`) |
| `evaluation/` | Telemetry simulator (`simulator`), offline evaluation (`offline`), load test (`loadtest`) |

### `dashboard/src/`

| Path | Contents |
| --- | --- |
| `App.tsx` | Route table; every page is lazy-loaded |
| `pages/public/`, `pages/app/` | One file per page |
| `components/` | Shared UI: `ui.tsx` (page header, data states, badges, pagination, modal, confirm button, tabs, KPI tiles), `settings.tsx` (role-aware helpers, sections, secret modal), `telemetry.tsx` (log and trace helpers, URL filters, cursor lists), `LineChart.tsx`, `Layout.tsx` (navigation) |
| `context/` | Authentication, theme, and workspace (selected organization, project, environment, time range) |
| `hooks/useApi.ts` | `useApi` for GET requests with refresh, `useAction` for mutations |
| `api/http.ts` | HTTP client: session cookie, CSRF header, `ApiError` |
| `lib/` | Formatting (`format.ts`) and integration instructions (`snippets.ts`) |
| `types.ts` | Shared API types |
| `styles.css`, `styles-pages.css` | The design system and page-specific styles |

## Development setup

### Prerequisites

- Docker with the Compose plugin
- Python 3.12 and [`uv`](https://docs.astral.sh/uv/) for the backend
- Node.js 20 for the dashboard (CI uses 20)

### Start the stack

```bash
cp .env.example .env
docker compose up -d --build
```

The dashboard is at `http://localhost:3000`, API documentation at `http://localhost:8000/api/docs`, caught email at `http://localhost:8025`. See [DEPLOYMENT.md](DEPLOYMENT.md#local-development).

### Backend

```bash
cd api
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements-dev.txt

.venv/bin/ruff check app tests
.venv/bin/python -m pytest -q
```

The tests need the Compose `postgres`, `redis` and `kafka` services. They use a separate database (`sentinel_test`), Redis database 15 and Kafka topics prefixed `sentineltest`, so they can run next to a development stack. Details are in [TESTING.md](TESTING.md#backend-tests).

After changing backend code, rebuild the containers that run it:

```bash
docker compose up -d --build api ingest worker-telemetry worker-pipeline
```

To run a backend process from the checkout instead, start it from `api/` with the virtualenv. The defaults in `config.py` point at `localhost` for PostgreSQL, Redis and Kafka, which matches the ports the Compose stack publishes. Stop the corresponding container first so the port is free.

```bash
cd api
.venv/bin/uvicorn app.main:app --reload --port 8000     # REST API
.venv/bin/python -m app.ingest.server                   # ingestion gateway
.venv/bin/python -m app.workers.telemetry_writer        # writer
.venv/bin/python -m app.workers.pipeline                # pipeline
```

Note that `AGG_BUCKET_SECONDS` defaults to 60 in `config.py` but 15 in the Compose stack. Set it explicitly when mixing local processes with containers; the API and the pipeline worker must agree.

### Dashboard

```bash
cd dashboard
npm ci
npm run dev          # Vite on http://localhost:5173, proxies /api to http://localhost:8000
npm run typecheck
npm test
npm run build
```

Set `VITE_DEV_API_TARGET` to proxy to a different API. `http://localhost:5173` is in the default `CORS_ORIGINS`, and the dev server proxies `/api` so the session cookie stays same-origin.

End-to-end tests: `npx playwright install chromium` once, then `npm run test:e2e` against a running stack. See [TESTING.md](TESTING.md#dashboard-end-to-end-tests).

## Conventions

These describe what the code does today. Follow them unless you have a reason to change the convention itself.

### Python

- **Lint.** `ruff` with the configuration in `api/ruff.toml`: target Python 3.12, line length 180, rule sets `E`, `F`, `I`, `B`, `UP`, `S` (security) and `BLE` (blind except). The ignored rules each have a comment explaining why. Tests are exempt from `S`, `B` and `BLE`; migrations from `E`, `F`, `I`, `UP`. A deliberate broad `except` carries `# noqa: BLE001` and a reason.
- **Typing.** Functions are annotated. ORM models use SQLAlchemy 2 `Mapped[...]` columns. Request bodies are Pydantic models with explicit length and pattern constraints. No static type checker is configured in CI.
- **Docstrings.** Every module starts with a docstring that says what it is responsible for and states its guarantees (for example delivery semantics). Keep those accurate when you change behaviour.
- **Settings.** All configuration goes through `app.config.settings`. A new setting needs a default in `config.py`, an entry in the table in [DEPLOYMENT.md](DEPLOYMENT.md#environment-variables), and, if operators should be able to set it from `.env`, a line in the `x-backend-env` block of `docker-compose.yml`. Anything that would be unsafe in production belongs in `_refuse_insecure_production`.
- **Logging.** Use `logging.getLogger(...)` with `extra={...}` fields; output is JSON. Never log secrets, keys, tokens or raw telemetry bodies.
- **Metrics.** Prometheus metrics are defined once in `app/observability.py`.

### Where code lives

| Kind of code | Place |
| --- | --- |
| HTTP concerns: request validation, role checks, audit entries, response shaping | `app/routers/` |
| Business logic that is shared or non-trivial | Domain packages (`identity.py`, `detection/`, `correlation/`, `rca/`, `retrieval/`, `investigation/`, `notifications/`, `billing/`, `mlops/`) |
| Data access for regular tables | SQLAlchemy ORM models in `app/models/`, queried in the router or domain module that owns the logic |
| Data access for high-volume telemetry | Raw SQL with bound parameters in `app/telemetry/` and in the telemetry router |
| Long-running loops | `app/workers/` |

Routers for simple CRUD query the ORM directly; there is no separate repository layer. SQL is built from constant table and column names only, and every value is a bound parameter.

### Tenant scoping

The rule is stated at the top of `app/deps.py`:

> Handlers never load a tenant-owned row by id alone. They go through `OrgContext`, whose helpers always add `org_id == ctx.org.id`, so a guessed id from another organization yields 404.

In practice:

- Every tenant route has `{org_id}` in its path and takes a context parameter typed `Org` (any member), `Developer`, `Admin` or `Owner`. The dependency resolves the caller's membership and returns `404` for non-members.
- Load rows with `ctx.get(Model, id, "Name")`, `ctx.project(id)` or `ctx.environment(id)`. Do not use `db.get(Model, id)` on an id that came from the request.
- When a resource is nested (a key in a project, a rule in a project, an anomaly in an environment), also check the parent matches and return `404` if not.
- Raw telemetry queries filter on the verified `env_id` and on `org_id`.
- Every tenant-owned table has an `org_id` column (`org_fk()` in `app/models/base.py`).
- In the ingestion path the tenant scope comes from the key, travels in Kafka headers, and is never read from the payload.
- Return `404`, not `403`, for another organization's resources, so that existence is not revealed.

### Idempotent pipeline steps

Delivery is at-least-once, several workers may run, and any worker can be restarted at any point. So every step must be safe to run twice.

- Storage writes are upserts or `ON CONFLICT DO NOTHING` on a natural key (`app/telemetry/storage.py`).
- Rollups delete and recompute a bucket range; re-running produces identical rows.
- Anomalies are keyed by a fingerprint with a partial unique index.
- Timeline entries that must appear once pass a `dedupe_key` to `add_event`.
- Notifications and deliveries have unique dedupe keys.
- Work is claimed with a transaction-scoped advisory lock (`try_advisory_lock`) or `SELECT ... FOR UPDATE SKIP LOCKED`.
- Kafka offsets are committed only after the database transaction commits.

Do not describe anything as exactly-once. If you add a step, add a test that runs it twice (see `test_reprocessing_the_same_buckets_creates_no_duplicates`).

### Dashboard

- **No mock data.** Pages render only what the API returns. There are no fixtures, sample rows or placeholder numbers in the UI. Missing values are shown as missing (`format.ts` never invents a value), charts draw gaps instead of interpolating, and every list has an explicit empty state. The unit tests assert this behaviour.
- **Reuse the design system.** Build pages from the components in `components/ui.tsx`, `components/settings.tsx` and `components/telemetry.tsx` and the classes in `styles.css`. Use `DataState` for loading, error and empty states, `PageHeader` for titles, `Pagination` for offset pages, `ConfirmButton` for destructive actions, and the badge components for severity, status, health and role. Add a new shared component only when an existing one does not fit.
- **Data access.** Use `useApi` for reads and `useAction` or `useMutation` for writes; both go through `api/http.ts`, which handles the cookie, the CSRF header and error mapping. Do not call `fetch` directly and do not store credentials in `localStorage`.
- **Workspace.** Take the organization, project, environment and time range from `useWorkspace()`. Pass `null` as the path to `useApi` while no organization or environment is selected, and render `NoOrganization`, `NoProject` or `NoEnvironment`.
- **Roles.** Hide or disable actions the user's role cannot perform (`RoleNotice`, `minRole` on navigation items). The server remains the authority.
- **TypeScript.** `strict`, `noUnusedLocals` and `noUnusedParameters` are on.
- **Integration instructions** live only in `lib/snippets.ts`. If you change them, update [INTEGRATION_GUIDE.md](INTEGRATION_GUIDE.md) and `examples/` to match.

## Adding a migration

1. Change or add the ORM model in `app/models/` and, for a new model, export it from `app/models/__init__.py` so it is registered on the metadata.
2. Generate a revision against a database that is at the current head:

   ```bash
   cd api
   .venv/bin/alembic upgrade head
   .venv/bin/alembic revision --autogenerate -m "add widget table"
   ```

   Files are named `YYYYMMDD_<rev>_<slug>.py` in `alembic/versions/`.
3. Read the generated file. Autogenerate does not understand everything: check server defaults, indexes (including partial and GIN indexes), and column type changes. Write the `downgrade`.
4. Verify:

   ```bash
   .venv/bin/alembic upgrade head
   .venv/bin/alembic check        # must report no differences; CI runs this
   .venv/bin/python -m pytest -q  # the test database is migrated with Alembic too
   ```

Things to know:

- Constraint and index names come from the naming convention in `app/db.py`. Do not hand-pick names that conflict with it.
- The partitioned tables `spans`, `logs` and `metric_points` are excluded from autogenerate (`alembic/env.py`). Their DDL lives in `app/telemetry/schema.py`. To change them, write the `ALTER TABLE` by hand in a migration with `op.execute` and update the DDL in `schema.py` so that fresh databases match.
- Every tenant-owned table needs `org_id = org_fk()`.
- Migrations run before the new code starts while the old code may still be running. Prefer additive changes (new nullable columns, new tables) and split destructive changes across releases.

## Adding an endpoint

1. **Pick the router** in `app/routers/` by area, or add a new router and register it in `app/routers/__init__.py`.
2. **Declare the minimum role** through the context parameter type:

   ```python
   @router.post("/projects/{project_id}/widgets", status_code=201)
   def create_widget(project_id: uuid.UUID, body: WidgetIn, ctx: Developer, request: Request):
       project = ctx.project(project_id)          # 404 if it belongs to another organization
       widget = Widget(org_id=ctx.org.id, project_id=project.id, name=body.name.strip())
       ctx.db.add(widget)
       audit(ctx.db, "widget.created", request=request, user_id=ctx.user.id, org_id=ctx.org.id,
             target_type="widget", target_id=widget.id)
       ctx.db.commit()
       return _widget_out(widget)
   ```

   `Widget` is a placeholder for this example.
3. **Validate input** with a Pydantic model: lengths, patterns and ranges on every field. Cap list sizes and add a per-tenant limit on how many rows can be created, as the existing endpoints do.
4. **Scope every lookup** as described under [Tenant scoping](#tenant-scoping).
5. **Audit** security-relevant changes with `audit(...)`.
6. **Never return secrets.** Show a secret once at creation, store a hash or an encrypted value, and return only a prefix afterwards.
7. **Use the shared conventions** for pagination (`Page`, `limit`/`offset`, or a cursor) and time ranges (`TimeRange`) from `app/routers/common.py`.
8. **Write tests**, including isolation tests (below).
9. **Document** the endpoint in [API_DOCUMENTATION.md](API_DOCUMENTATION.md).

### Tenant-isolation tests for a new endpoint

Every endpoint that reads or changes tenant data needs tests that a second organization cannot reach it. Use the `make_account` fixture from `tests/conftest.py`; each `Account` is a registered user with a bearer token and its own organization.

```python
def test_widgets_are_isolated_between_organizations(make_account):
    a, b = make_account(org_name="Alpha"), make_account(org_name="Bravo")
    pa, pb = a.project("Alpha API"), b.project("Bravo API")
    widget = b.post(f"/orgs/{b.org_id}/projects/{pb['id']}/widgets", {"name": "w"}).json()

    # 1. Through the victim's organization path
    assert a.get(f"/orgs/{b.org_id}/projects/{pb['id']}/widgets").status_code == 404
    # 2. Through the caller's own organization path with the victim's ids
    assert a.get(f"/orgs/{a.org_id}/projects/{pb['id']}/widgets").status_code == 404
    assert a.delete(f"/orgs/{a.org_id}/projects/{pa['id']}/widgets/{widget['id']}").status_code == 404
    # 3. Nothing changed for the owner
    assert b.get(f"/orgs/{b.org_id}/projects/{pb['id']}/widgets").json()["items"]
```

Cover all three: the foreign organization path, the caller's own path with foreign ids at every nesting level, and a check that the owner's data is unchanged. Also add a role test (a `viewer` gets `403` on a mutation) in the style of `tests/test_rbac.py`. The existing examples are `tests/test_tenant_isolation.py` and `test_other_tenant_cannot_see_or_touch_the_incident` in `tests/test_api_workflow.py`.

## Adding a detector

Detectors live in `app/detection/`. `detect_environment` in `engine.py` runs once per environment per closed bucket and calls each detector.

1. **Write a function that returns `Finding` objects.** A finding has a `service`, a `signal` name, a `detector` name, a `severity`, a `score` in [0, 1], and optionally `value`, `baseline`, `deviation`, `details` and `kind` (`failure` by default; `traffic_spike` marks load rather than a fault). Pure numerical checks belong in `baseline.py` as functions over numpy arrays; anything that needs the database goes in `engine.py`.
2. **Respect persistence and history.** Use `settings.anomaly_persistence_buckets` and `settings.min_baseline_buckets` so a single noisy bucket or a brand-new service does not fire. Apply `env.sensitivity`.
3. **Report hysteresis.** Besides findings, return the set of signals that are still elevated but no longer firing. `reconcile` keeps those anomalies open instead of closing and reopening them.
4. **Call it from `detect_environment`** and add its findings and elevated signals to the lists passed to `reconcile`. `reconcile` opens, updates and closes anomalies by fingerprint (`service` + `signal`), so the detector itself must not write anomalies.
5. **Decide whether the signal can open an incident.** Signals whose name starts with one of `PRIMARY_PREFIXES` can; all others only attach to an incident as supporting context.
6. **Label it.** Add the signal to `SIGNAL_LABELS` in `app/correlation/engine.py` if it is primary, and to `signalLabel` and `DETECTOR_LABELS` in `dashboard/src/lib/format.ts` so the UI shows a readable name.
7. **Test it** in `tests/test_pipeline.py`: a scenario where it must fire, the healthy and traffic-spike controls where it must not, and reprocessing the same buckets. If the simulator cannot produce the condition, add a fault to `FAULTS` in `app/evaluation/simulator.py`.
8. **Measure it.** Run the offline evaluation before and after ([TESTING.md](TESTING.md#offline-evaluation)) and report detection and false-incident counts in the pull request.

## Adding a ranking factor

The ranker is `app/rca/ranker.py`. Each candidate service gets a value in [0, 1] per factor; the score is the weighted mean over the factors for which the incident has data.

1. **Add the factor to `WEIGHTS`** with its weight. The weights currently sum to 1.0; rebalance the others so they still do.
2. **Load what it needs in `gather`** and add it to `Context`. Load once per incident, not per candidate.
3. **Compute it in `rank`**: set `v["<factor>"]` to a value in [0, 1] and `notes["<factor>"]` to a short sentence that explains it to an engineer. The note is what appears in the explanation.
4. **Declare availability.** Append the factor to `available` only when the incident actually has the data. A factor that is not available is left out of the weighted mean instead of counting as zero, so a missing data source lowers confidence rather than favouring another service.
5. **Label it** in `FACTOR_LABELS` in `dashboard/src/pages/app/IncidentDetailPage.tsx`.
6. **Mind the learned ranker.** `FEATURES` is derived from `WEIGHTS`, so adding a factor changes the feature vector. A learned ranker trained on the old vector no longer matches; roll it back or retrain and promote a new one (`app.mlops.cli`).
7. **Test and measure.** Add or extend a scenario in `tests/test_pipeline.py` that the factor should decide, check the existing scenarios still rank the true cause first, and run the offline evaluation before and after. Report top-1, top-3 and MRR in the pull request.

Keep the wording honest: scores order candidates and are not calibrated probabilities.

## Adding a dashboard page

1. **Create the page** in `dashboard/src/pages/app/<Name>Page.tsx` with a default export. Follow an existing page of similar shape; `ReportsPage.tsx` is a compact example of a paginated list.
2. **Fetch data** with `useApi<T>(path, params)` using `orgPath` or the environment path from `useWorkspace()`.
3. **Render states** with `DataState`: loading, error with retry, and an explicit empty state that says what the user needs to do for data to appear.
4. **Register the route** in `src/App.tsx` (lazy import and a `<Route>` under `/app`).
5. **Add navigation** in the `NAV` array in `src/components/Layout.tsx`, with `minRole` if the page is role-restricted.
6. **Types.** Put response types shared by several pages in `src/types.ts`; keep page-specific ones in the page file.
7. **Tests.** Add a unit test for any new shared component or formatter. Add the route to `APP_PAGES` in `dashboard/e2e/helpers.ts` so the end-to-end test checks that it renders without errors.
8. **Check** `npm run typecheck && npm test && npm run build`, and look at the page at phone width; `e2e/responsive.spec.ts` fails pages that scroll horizontally.

## Commits and pull requests

The repository history so far does not follow a commit-message convention. For new work:

- Write commit subjects in the imperative that say what changed ("Reject webhook URLs with embedded credentials"), with a body that explains why when it is not obvious.
- Keep a pull request to one logical change. Separate refactoring from behaviour changes.
- Do not commit `.env`, `.demo-credentials.json`, backups or anything else listed in `.gitignore`. Never commit real keys or tokens, including in tests and documentation.

A pull request is expected to include:

| Change | Required with it |
| --- | --- |
| Any backend behaviour change | Tests in `api/tests/` |
| New or changed endpoint | Role and tenant-isolation tests; an update to [API_DOCUMENTATION.md](API_DOCUMENTATION.md) |
| Model change | An Alembic migration; `alembic check` passes |
| New setting | Default in `config.py`; entry in [DEPLOYMENT.md](DEPLOYMENT.md#environment-variables) and, if applicable, `.env.example` and `docker-compose.yml` |
| Pipeline step | A test that runs it twice |
| Detector or ranking change | Offline evaluation results before and after |
| Ingestion limits, redaction, or onboarding instructions | Updates to [INTEGRATION_GUIDE.md](INTEGRATION_GUIDE.md), `dashboard/src/lib/snippets.ts` and `examples/` so they agree |
| Dashboard change | `typecheck`, unit tests and build pass; no mock data |

In the description, say what you tested and what you did not. Do not claim something works that you have not run; the documentation in this repository marks unverified paths as such, and changes should keep it that way.

## What CI checks

`.github/workflows/ci.yml` runs on pushes to `main` and on pull requests.

| Job | Checks |
| --- | --- |
| `backend` | `ruff check app tests`; `alembic upgrade head && alembic check` (migrations match the models); `pytest -q` against PostgreSQL (pgvector), Redis and Kafka service containers; `pip-audit -r requirements.txt` |
| `dashboard` | `npm ci`; `npm run typecheck`; `npm test`; `npm run build`; `npm audit --omit=dev --audit-level=high` |
| `images` | `docker compose build api dashboard`; the demo service image builds |

Run the same commands locally before opening a pull request. CI does not run the Playwright end-to-end tests, the offline evaluation or the load test; run the ones relevant to your change by hand and say so in the pull request.
