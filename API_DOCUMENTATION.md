# API documentation

SentinelAI exposes two HTTP surfaces:

| Surface | Default local address | Used by | Authentication |
| --- | --- | --- | --- |
| REST API | `http://localhost:8000/api/v1` (also proxied at `http://localhost:3000/api/v1`) | Dashboard, scripts, API clients | User session (cookie or bearer token) |
| Ingestion gateway | `http://localhost:4318` (OTLP/HTTP), `localhost:4317` (OTLP/gRPC) | Instrumented applications, Collectors, CI/CD | Ingestion key (`snt_...`) |

This document is derived from the code in `api/app/routers/`, `api/app/deps.py` and `api/app/ingest/`. In non-production environments the REST API also serves an OpenAPI document at `/api/openapi.json` and Swagger UI at `/api/docs`; both are disabled when `SENTINEL_ENV=production`. Many REST responses are untyped in OpenAPI, so the field names below come from the router code.

The API version reported by the service is `1.0.0-rc1`. It is a release candidate and has not been independently audited.

Related documents: [INTEGRATION_GUIDE.md](INTEGRATION_GUIDE.md) (sending telemetry), [DEPLOYMENT.md](DEPLOYMENT.md) (configuration), [TESTING.md](TESTING.md), [SECURITY.md](SECURITY.md).

## Contents

- [Conventions](#conventions)
- [REST endpoints](#rest-endpoints)
- [Ingestion API](#ingestion-api)
- [Examples](#examples)
- [Webhooks](#webhooks)

## Conventions

### Authentication

Every REST endpoint except those listed under [public endpoints](#public) and the unauthenticated parts of [auth](#auth) requires a session. A session is created by `POST /auth/register` or `POST /auth/login` and can be presented in two ways.

| Mode | How to obtain | How to send | CSRF |
| --- | --- | --- | --- |
| Cookie (browsers) | Register or log in with `issue_token` omitted or `false`. The response sets `sentinel_session` (HttpOnly) and `sentinel_csrf` (readable by JavaScript). | The browser sends the cookies automatically. | Required for every method other than `GET`, `HEAD`, `OPTIONS`: send header `X-CSRF-Token` with the session's CSRF token (the `sentinel_csrf` cookie value, also returned as `csrf_token` in the session response). A missing or wrong token returns `403`. |
| Bearer token (API clients) | Register or log in with `"issue_token": true`. The response body contains `token`; no cookies are set. | `Authorization: Bearer <token>` | Not required. |

If an `Authorization: Bearer` header is present it takes precedence over the cookie.

Both cookies are set with `SameSite=Lax`, `Path=/`, and `Secure` when `SENTINEL_ENV=production` (or when `COOKIE_SECURE=true`).

Session rules (defaults; see `SESSION_TTL_HOURS` and `SESSION_IDLE_MINUTES` in [DEPLOYMENT.md](DEPLOYMENT.md)):

| Rule | Default |
| --- | --- |
| Absolute lifetime | 7 days from creation (`expires_at` in the session response) |
| Idle timeout | 12 hours without a request |
| Storage | Only the SHA-256 hash of the token is stored; the token cannot be recovered |

A session stops working when it expires, idles out, or is revoked. Sessions are revoked by:

- `POST /auth/logout` (the current session)
- `DELETE /auth/sessions/{session_id}` (one session)
- `POST /auth/sessions/revoke-others` (all but the current session)
- `POST /auth/change-password` (all but the current session)
- `POST /auth/reset-password` (all sessions)
- deactivation of the user account

An invalid, expired or revoked session returns `401` with `{"detail": "Session is invalid or expired"}`. No session at all returns `401` with `{"detail": "Authentication required"}`.

Ingestion keys are a separate credential and are not accepted by the REST API. See [Ingestion API](#ingestion-api).

### Roles

Each user has one role per organization. Roles are ordered; an endpoint that requires a minimum role accepts that role and every higher one.

| Role | Rank | Summary of what the code allows |
| --- | --- | --- |
| `viewer` | 0 | Read everything in the organization that is not marked admin-only below |
| `developer` | 1 | Create and change projects, environments, ingestion keys, alert rules, runbooks; act on incidents; submit feedback |
| `admin` | 2 | Manage members and invitations, notification channels, models; read the audit log and system status; archive projects |
| `owner` | 3 | Delete the organization, change plan, grant or remove ownership |

A user who is not a member of the organization in the path receives `404 Organization not found`, the same response as for an organization that does not exist. A member with too low a role receives `403` with `{"detail": "Requires the <role> role or higher"}`.

Every tenant-owned resource is looked up with the organization id from the path. An id that belongs to another organization returns `404`.

### Errors

REST errors are JSON with a `detail` string.

```json
{"detail": "Project not found"}
```

Validation errors (`422`) add a list of field errors:

```json
{
  "detail": "Invalid request",
  "errors": [{"field": "email", "message": "value is not a valid email address"}]
}
```

| Status | Meaning |
| --- | --- |
| `400` | Invalid or expired one-time token or invitation; confirmation mismatch |
| `401` | No session, or the session is invalid, expired or revoked; wrong email or password at login |
| `402` | A plan limit was reached (projects, members) |
| `403` | Role too low, missing or invalid CSRF token, registration disabled, email not verified (when required), feature disabled on this deployment |
| `404` | Resource does not exist or belongs to another organization |
| `409` | Conflict: duplicate email, invalid incident transition, resource cap reached, last owner |
| `422` | Request failed validation |
| `429` | Rate limit exceeded; the `Retry-After` header gives the number of seconds to wait |
| `500` | Unhandled error: `{"detail": "Internal server error", "request_id": "..."}` |
| `503` | Database unavailable: `{"detail": "The service is temporarily unavailable"}` with `Retry-After: 5` |

Every response carries an `X-Request-ID` header. A client may supply its own `X-Request-ID` (up to 64 characters); otherwise one is generated. Responses under `/api/` are sent with `Cache-Control: no-store`.

The ingestion gateway uses a different error shape; see [status codes](#status-codes-and-client-behaviour).

### Pagination

Two conventions are used.

**Offset pages** (incidents, anomalies, audit log, reports, feedback). Request with `limit` and `offset`; the response contains `total`, `limit`, `offset` and `items`.

```json
{"total": 42, "limit": 25, "offset": 0, "items": []}
```

**Cursors** (logs, traces). Request with `limit` and optionally `cursor`; the response contains `items` and `next_cursor`. Pass `next_cursor` back as `cursor` to get the next page. `next_cursor` is `null` on the last page. Cursors are opaque; an unreadable cursor returns `422 Invalid cursor`. For traces, a cursor is only produced with `sort=recent`.

Several small collections return `{"items": [...]}` with a `limit` parameter and no paging (events, notification deliveries, models, runbooks, search).

### Time ranges

Telemetry query endpoints accept one of two forms.

| Parameter | Type | Meaning |
| --- | --- | --- |
| `minutes` | integer, 1 to 44640 | Range ending now. Default `60` when neither form is given. |
| `start`, `end` | ISO 8601 timestamps | Explicit range. `end` defaults to now. A timestamp without an offset is read as UTC. `start` takes precedence over `minutes`. |

`end` must be after `start` and the range may not exceed 31 days; otherwise the response is `422`.

Series endpoints return `step_seconds`. The step is the aggregation bucket (`AGG_BUCKET_SECONDS`) doubled until the range has at most about 120 points.

Timestamps in responses are ISO 8601 strings with a UTC offset.

### Rate limits

All limits are fixed windows. When Redis is unavailable the REST limits fall back to per-process counters.

| Scope | Limit | Key |
| --- | --- | --- |
| Authenticated REST requests | 600 per minute (`API_RATE_LIMIT_PER_MINUTE`) | user |
| `POST /auth/login` | 10 per 5 minutes (`LOGIN_RATE_LIMIT`) | client IP + email |
| `POST /auth/register` | 20 per hour | client IP |
| `POST /auth/verify-email` | 30 per hour | client IP |
| `POST /auth/resend-verification` | 5 per hour | client IP + user |
| `POST /auth/forgot-password` | 5 per hour | client IP + email |
| `POST /auth/reset-password` | 20 per hour | client IP |
| `POST /auth/change-password` | 10 per hour | client IP + user |
| `GET /auth/invitations/{token}` | 60 per hour | client IP |
| `POST /orgs` | 10 per hour | client IP + user |
| `POST /orgs/{org_id}/invitations` | 50 per hour | client IP + organization |

Ingestion limits are described under [limits](#limits).

## REST endpoints

All paths below are relative to `/api/v1`. "Role" is the minimum organization role; "session" means any authenticated user; "none" means no authentication.

### Auth

| Method | Path | Role | Purpose | Key parameters and body fields |
| --- | --- | --- | --- | --- |
| POST | `/auth/register` | none | Create a user. Without an invitation it also creates the user's first organization with the user as `owner`. Returns `201` and a session. | `email`, `password`, `full_name`, `organization_name` (optional; defaults to "<full name>'s organization"), `invitation_token` (optional), `issue_token` (default `false`) |
| POST | `/auth/login` | none | Create a session. | `email`, `password`, `issue_token` |
| POST | `/auth/logout` | session | Revoke the current session and clear cookies. `204`. | |
| GET | `/auth/me` | session | Current user, memberships, CSRF token and session expiry. | |
| PATCH | `/auth/me` | session | Update profile. | `full_name`, `preferences` (only keys `in_app_min_severity`, `email_incidents`, `email_min_severity`, `default_time_range` are kept) |
| POST | `/auth/verify-email` | none | Confirm an email address with the emailed token. `204`. | `token` |
| POST | `/auth/resend-verification` | session | Send a new verification email if the address is unverified. `204`. | |
| POST | `/auth/forgot-password` | none | Send a reset link. Always `204`, whether or not the address has an account. | `email` |
| POST | `/auth/reset-password` | none | Set a new password with the emailed token; revokes all sessions. `204`. | `token`, `password` |
| POST | `/auth/change-password` | session | Change password; revokes other sessions. `204`. | `current_password`, `new_password` |
| GET | `/auth/sessions` | session | List the user's active sessions. | |
| DELETE | `/auth/sessions/{session_id}` | session | Revoke one of the user's sessions. `204`. | |
| POST | `/auth/sessions/revoke-others` | session | Revoke every session except the current one. `204`. | |
| GET | `/auth/invitations/{token}` | none | Preview an invitation: `organization_name`, `email`, `role`, `account_exists`. | |
| POST | `/auth/invitations/accept` | session | Accept an invitation as the signed-in user. The user's email must match the invited address. Returns the user's memberships. | `token` |

Session response (`register`, `login`, `me`):

```json
{
  "user": {"id": "…", "email": "dev@example.com", "full_name": "Dev User", "email_verified": false, "preferences": {}, "created_at": "…"},
  "memberships": [{"org_id": "…", "org_name": "Acme", "org_slug": "acme", "role": "owner"}],
  "csrf_token": "…",
  "token": "… (only when issue_token was true)",
  "expires_at": "…"
}
```

Notes:

- Password policy: at least `PASSWORD_MIN_LENGTH` characters (default 10), at most 256, at least 5 distinct characters, and not equal to the email address or its local part. A violation returns `422` with the reason in `detail`.
- Registering an existing email returns `409`. When `REGISTRATION_ENABLED=false`, registration without an invitation returns `403`.
- A failed login returns `401 Invalid email or password` for both an unknown email and a wrong password.
- When `EMAIL_VERIFICATION_REQUIRED=true`, login with an unverified address returns `403`. The default is `false`.
- Verification links are valid for 48 hours, reset links for 1 hour, invitations for 7 days. Each can be used once.
- Accepting an invitation when the organization is at its member limit returns `402`.

### Organizations and team

| Method | Path | Role | Purpose | Key parameters and body fields |
| --- | --- | --- | --- | --- |
| GET | `/orgs` | session | Organizations the user belongs to, with the user's role in each. | |
| POST | `/orgs` | session | Create another organization; the caller becomes `owner`. `201`. | `name` (2-128 characters) |
| GET | `/orgs/{org_id}` | viewer | One organization: `id`, `name`, `slug`, `role`, `created_at`. | |
| PATCH | `/orgs/{org_id}` | admin | Rename. | `name` |
| DELETE | `/orgs/{org_id}` | owner | Permanently delete the organization and all of its data. `204`. | Query `confirm` must equal the organization slug |
| GET | `/orgs/{org_id}/members` | viewer | Members: `user_id`, `email`, `full_name`, `role`, `joined_at`. | |
| PATCH | `/orgs/{org_id}/members/{user_id}` | admin | Change a member's role. Only an owner can grant or remove `owner`; nobody can grant a role above their own; the last owner cannot be demoted (`409`). | `role` |
| DELETE | `/orgs/{org_id}/members/{user_id}` | admin, or viewer for self | Remove a member. Any member may remove themselves. Only an owner can remove an owner; the last owner cannot leave (`409`). `204`. | |
| GET | `/orgs/{org_id}/invitations` | admin | Pending invitations. | |
| POST | `/orgs/{org_id}/invitations` | admin | Invite by email. Replaces an outstanding invitation for the same address. Returns `201` with `accept_url` once, so the link can be shared when email is not configured. `402` at the plan's member limit; `409` if the person is already a member. | `email`, `role` (`admin`, `developer` or `viewer`; default `developer`) |
| DELETE | `/orgs/{org_id}/invitations/{invitation_id}` | admin | Revoke an invitation. `204`. | |
| GET | `/orgs/{org_id}/audit-logs` | admin | Audit trail, newest first. Offset page of `id`, `action`, `user_email`, `target_type`, `target_id`, `ip`, `data`, `created_at`. | `limit` (1-200, default 50), `offset`, `action` (prefix filter, for example `api_key.`) |

### Projects, environments, keys and onboarding

Creating a project also creates three environments named `production`, `staging` and `development`.

| Method | Path | Role | Purpose | Key parameters and body fields |
| --- | --- | --- | --- | --- |
| GET | `/orgs/{org_id}/projects` | viewer | Projects that are not archived, each with its environments and their connection state. | |
| POST | `/orgs/{org_id}/projects` | developer | Create a project. `201`. `402` at the plan's project limit. | `name` (2-128), `description` (up to 2000), `is_demo` (default `false`; `403` unless `ALLOW_FAULT_INJECTION=true`) |
| GET | `/orgs/{org_id}/projects/{project_id}` | viewer | One project. | |
| PATCH | `/orgs/{org_id}/projects/{project_id}` | developer | Update name, description or detection settings. | `name`, `description`, `settings` (see below) |
| DELETE | `/orgs/{org_id}/projects/{project_id}` | admin | Archive the project and revoke its keys. Stored telemetry ages out through retention. `204`. | |
| POST | `/orgs/{org_id}/projects/{project_id}/environments` | developer | Add an environment. `201`. At most 10 per project; names are unique per project, case-insensitive. | `name` (2-64, letters, digits, `_`, `-`), `kind` (`development`, `staging` or `production`; default `development`) |
| GET | `/orgs/{org_id}/projects/{project_id}/keys` | developer | Ingestion keys, including revoked ones. The plaintext is never returned here. | |
| POST | `/orgs/{org_id}/projects/{project_id}/keys` | developer | Create an ingestion key bound to one environment. `201`. The plaintext `key` is in this response only. At most 50 active keys per project. | `name` (1-96), `env_id`, `expires_in_days` (optional, 1-3650) |
| POST | `/orgs/{org_id}/projects/{project_id}/keys/{key_id}/rotate` | developer | Issue a replacement key with the same name and environment. `201` with the new plaintext `key`. | Query `grace_hours` (default 24, clamped to 0-720): the old key keeps working this long; `0` revokes it now |
| DELETE | `/orgs/{org_id}/projects/{project_id}/keys/{key_id}` | developer | Revoke a key. `204`. | |
| GET | `/orgs/{org_id}/projects/{project_id}/onboarding` | viewer | Ingestion endpoint details and connection status for the integration screen. | |
| POST | `/orgs/{org_id}/projects/{project_id}/connection-test` | developer | Send a real OTLP log through the ingestion gateway with a temporary key and confirm it is stored. | `env_id` |

Project object:

```json
{
  "id": "…", "name": "Shop API", "slug": "shop-api", "description": "", "settings": {}, "is_demo": false, "created_at": "…",
  "environments": [
    {"id": "…", "name": "production", "kind": "production", "first_event_at": null, "last_event_at": null, "connected": false}
  ]
}
```

`connected` is `true` when the environment stored telemetry within the last 5 minutes.

Project `settings` keys accepted by `PATCH`:

| Key | Range | Effect |
| --- | --- | --- |
| `sensitivity` | 0.25 to 4.0 | Detector sensitivity multiplier (default 1.0) |
| `cooldown_buckets` | 0 to 240 | Buckets an open anomaly must stay quiet before it is closed (default `ANOMALY_COOLDOWN_BUCKETS`, 4) |
| `auto_resolve` | `true`/`false` | Resolve incidents automatically after signals recover (default on) |
| `auto_resolve_seconds` | 60 to 86400 | Quiet time before automatic resolution (default `INCIDENT_QUIET_RESOLVE_SECONDS`, 900) |

Any other key, or a value out of range, returns `422`.

Key object: `id`, `name`, `prefix` (first 12 characters, for example `snt_AbCdEfGh`), `env_id`, `env_name`, `created_at`, `last_used_at`, `expires_at`, `revoked_at`, `key` (plaintext; `null` except on create and rotate). Keys are stored as SHA-256 hashes.

Onboarding response: `ingest_http_url`, `ingest_grpc_endpoint`, `auth_header`, `environments`, `services_seen`, `active_keys`.

Connection test response:

```json
{
  "ok": true,
  "elapsed_ms": 812,
  "stages": [
    {"stage": "key_issued", "ok": true, "detail": "temporary key snt_… (expires in 3 minutes)"},
    {"stage": "gateway_accepted", "ok": true, "detail": "HTTP 200 from the ingestion gateway (/v1/logs)"},
    {"stage": "stored", "ok": true, "detail": "log record found in storage"}
  ]
}
```

The test waits up to 15 seconds for the record to be stored and revokes the temporary key afterwards. The `elapsed_ms` value above is illustrative.

### Telemetry queries

All paths in this section start with `/orgs/{org_id}/envs/{env_id}`. `{env_id}` must belong to the organization or the response is `404`. "Range" means the [time-range parameters](#time-ranges).

| Method | Path | Role | Purpose | Key parameters and body fields |
| --- | --- | --- | --- | --- |
| GET | `/overview` | viewer | Environment summary: incident counts, service health counts, request rate, error rate, latency, ingestion state, a time series, 14-day incident trend, recent anomalies. | Range |
| GET | `/services` | viewer | Services with health, request rate, error rate, p50/p95/p99, open anomaly count. | Range |
| GET | `/services/{name}` | viewer | One service: the summary plus `upstream`, `downstream`, a time series and its last 20 anomalies. | Range |
| GET | `/graph` | viewer | Dependency graph: `nodes` and `edges`. `observed: false` marks dependencies inferred from client spans only. | Range |
| GET | `/metrics/names` | viewer | Built-in metrics plus up to 1000 customer metric names with `kind`, `unit`, `services`, `series`. | |
| GET | `/metrics/query` | viewer | One series per service for a metric. `404` for an unknown metric. | Range, `name` (required), `service` |
| GET | `/logs` | viewer | Log search, newest first. Cursor page. | Range, `service`, `min_severity` (0-24, OpenTelemetry severity number), `q` (full-text over the body), `trace_id` (32 hex characters), `limit` (1-500, default 100), `cursor` |
| GET | `/traces` | viewer | Request entry spans, with whether anything in the trace failed. Cursor page. Without `service`, only root spans are listed; with `service`, that service's root and server spans. | Range, `service`, `errors_only`, `min_duration_ms`, `sort` (`recent` or `slowest`), `limit` (1-200, default 50), `cursor` |
| GET | `/traces/{trace_id}` | viewer | One trace: up to 1000 spans and up to 200 correlated logs. | |
| GET | `/live` | viewer | Most recent logs and request spans for the live view. Poll with `since` set to the previous response's `now`. `since` is limited to the last 15 minutes and defaults to 60 seconds ago. | `since`, `limit` (1-200, default 60) |
| GET | `/anomalies` | viewer | Anomalies, newest first. Offset page. | `status` (`open` or `closed`), `kind`, `service`, `detector`, `limit` (1-200, default 50), `offset` |
| POST | `/anomalies/{anomaly_id}/false-positive` | developer | Close an anomaly as a false positive, mute the same signal, and queue re-analysis of its incident. | `mute_hours` (0-720, default 24), `note` (up to 500) |
| GET | `/events` | viewer | Deployments and operational changes in the range, newest first. | Range, `limit` (1-500, default 100) |
| POST | `/events` | developer | Record a deployment or operational change by hand. `201`. CI systems should use [`POST /v1/events`](#deployment-and-change-events) on the ingestion gateway instead. | `kind` (`deployment`, `config_change`, `restart`, `infra_change`, `rollback`), `service`, `version`, `description`, `occurred_at` |
| GET | `/bucket` | viewer | Pipeline resolution for charts and detection latency: `bucket_seconds`, `persistence_buckets` |
| GET | `/fault-labels` | viewer | Ground-truth labels recorded by the demo fault runner. | |
| POST | `/fault-labels` | developer | Record a ground-truth label for an injected fault. `403` unless the project is a demo project and `ALLOW_FAULT_INJECTION=true`. SentinelAI never injects faults itself. | `scenario`, `root_service`, `category` (`database`, `deployment`, `network`, `resource`, `dependency`, `unknown`), `started_at`, `ended_at`, `note` |

Built-in metric names for `/metrics/query`:

| Name | Unit |
| --- | --- |
| `service.request_rate` | req/s |
| `service.error_rate` | ratio |
| `service.latency_p50`, `service.latency_p95`, `service.latency_p99` | ms |
| `service.log_error_rate` | logs/s |

Metric query response:

```json
{"name": "service.error_rate", "unit": "ratio", "step_seconds": 15,
 "series": [{"service": "checkout", "points": [{"t": "…", "v": 0.0125}]}]}
```

Service `health` values: `healthy`, `degraded` (open failure anomaly), `failing` (open failure anomaly of severity `high` or `critical`), `no_data` (nothing seen for 10 minutes).

Log item: `id`, `ts`, `service`, `severity`, `severity_number`, `body`, `trace_id`, `span_id`, `attributes`.

Trace list item: `trace_id`, `root_service`, `root_name`, `start_time`, `duration_ms`, `http_status`, `has_error`, `span_count`, `service_count`.

Trace detail: `trace_id`, `start_time`, `duration_ms`, `services`, `spans` (`span_id`, `parent_span_id`, `service`, `name`, `kind`, `start_time`, `offset_ms`, `duration_ms`, `is_error`, `status_message`, `http_status`, `attributes`, `events`), `logs`.

Anomaly object: `id`, `service`, `signal`, `kind`, `detector`, `model_version`, `severity`, `score`, `value`, `baseline`, `deviation`, `started_at`, `last_seen_at`, `ended_at`, `status` (`open` or `closed`), `incident_id`, `suppressed`, `details`.

### Incidents, reports and feedback

All paths in this section start with `/orgs/{org_id}`.

| Method | Path | Role | Purpose | Key parameters and body fields |
| --- | --- | --- | --- | --- |
| GET | `/incidents` | viewer | Incidents. Offset page. Incidents merged into another incident are not listed. | `project_id`, `env_id`, `status` (`open`, `acknowledged`, `investigating`, `resolved`, or `active` for everything not resolved), `severity`, `service`, `q` (title, summary, root-cause service), `started_after`, `started_before`, `sort` (`recent`, `oldest`, `updated`, `severity`), `limit` (1-100, default 25), `offset` |
| GET | `/incidents/{incident_id}` | viewer | Full incident: summary fields plus anomalies, ranked root-cause candidates, evidence, timeline, latest report, report versions, feedback. | |
| POST | `/incidents/{incident_id}/actions/{action}` | developer | Change status. `action` is `acknowledge`, `investigate`, `resolve` or `reopen`. An invalid transition returns `409`. | `note` (optional, up to 2000) |
| PATCH | `/incidents/{incident_id}/assignee` | developer | Assign to a member of the organization, or unassign. | `assignee_id` (user id or `null`) |
| POST | `/incidents/{incident_id}/timeline/comments` | developer | Add a comment to the timeline. `201`. | `message` (1-4000) |
| POST | `/incidents/{incident_id}/analysis` | developer | Queue a fresh root-cause analysis and report. `202` with `{"queued": true, "analysis_version": n}`. | |
| GET | `/incidents/{incident_id}/reports/{version}` | viewer | One version of the investigation report. | |
| POST | `/incidents/{incident_id}/feedback` | developer | Record an engineer's verdict. `201`. | `verdict` (`correct`, `incorrect`, `uncertain`), `target` (`root_cause`, `report`, `detection`; default `root_cause`), `candidate_id` (optional; defaults to the top candidate for `root_cause`), `actual_service`, `comment` |
| GET | `/reports` | viewer | Latest report of each incident. | `llm_only`, `limit` (1-100, default 25), `offset` |
| GET | `/feedback` | viewer | Feedback entries plus `root_cause_verdicts` counts. | `limit` (1-200, default 50), `offset` |
| GET | `/anomalies/unassigned-count` | viewer | Number of open failure anomalies not attached to an incident. | |
| GET | `/evidence/{evidence_id}` | viewer | One evidence item. | |

Allowed status transitions:

| Action | From | To |
| --- | --- | --- |
| `acknowledge` | `open` | `acknowledged` (also assigns the caller if nobody is assigned) |
| `investigate` | `open`, `acknowledged` | `investigating` |
| `resolve` | `open`, `acknowledged`, `investigating` | `resolved` |
| `reopen` | `resolved` | `open` |

Incident summary fields (list items, and the top level of the detail response): `id`, `number`, `title`, `summary`, `severity`, `status`, `affected_services`, `root_cause_service`, `root_cause_uncertain`, `project_id`, `env_id`, `assignee_id`, `assignee_name`, `started_at`, `last_activity_at`, `acknowledged_at`, `resolved_at`, `signals_recovered_at`, `analysis_pending`, `updated_at`, `merged_into_id`.

Additional fields in the detail response:

| Field | Contents |
| --- | --- |
| `project_name`, `environment_name`, `analysis_error` | Context and the last analysis failure, if any |
| `anomalies` | Anomaly objects (see above) |
| `candidates` | `id`, `rank`, `service`, `category`, `score`, `is_symptom`, `factors`, `explanation`, `ranker_version` |
| `evidence` | `id`, `key` (for example `E3`, cited by reports), `kind`, `service`, `ts`, `summary`, `snippet`, `ref`, `relevance` |
| `timeline` | `id`, `kind`, `message`, `actor`, `occurred_at`, `created_at` |
| `report` | Latest report: `id`, `incident_id`, `version`, `generator`, `is_llm`, `content`, `validation`, `input_tokens`, `output_tokens`, `latency_ms`, `created_at` |
| `report_versions` | `version`, `generator`, `is_llm`, `created_at` |
| `feedback` | `id`, `target`, `verdict`, `candidate_service`, `actual_service`, `comment`, `user`, `created_at` |

Candidate `score` values order candidates by supporting evidence. They are not calibrated probabilities.

### Alert rules

Paths start with `/orgs/{org_id}/projects/{project_id}`.

| Method | Path | Role | Purpose | Key parameters and body fields |
| --- | --- | --- | --- | --- |
| GET | `/alert-rules` | viewer | Rules, the list of built-in signals, and `bucket_seconds`. | |
| POST | `/alert-rules` | developer | Create a rule. `201`. At most 100 per project. | See below |
| PUT | `/alert-rules/{rule_id}` | developer | Replace a rule. | Same body as create |
| DELETE | `/alert-rules/{rule_id}` | developer | Delete a rule. `204`. | |

Alert rule body:

| Field | Type | Notes |
| --- | --- | --- |
| `name` | string, 1-128 | Required |
| `env_id` | uuid or null | Limit to one environment of the project |
| `service` | string or null | Limit to one service |
| `signal` | string | `error_rate`, `latency_p50`, `latency_p95`, `latency_p99`, `request_rate`, `log_error_rate`, or `metric:<name>` |
| `comparator` | `gt` or `lt` | Required |
| `threshold` | number | Required |
| `for_buckets` | integer, 1-60 | Consecutive buckets the condition must hold; default 2 |
| `severity` | `low`, `medium`, `high`, `critical` | Default `high` |
| `enabled` | boolean | Default `true` |

### Notifications

Paths start with `/orgs/{org_id}`.

| Method | Path | Role | Purpose | Key parameters and body fields |
| --- | --- | --- | --- | --- |
| GET | `/notification-channels` | admin | Channels, routing rules, the list of event names and `email_configured`. Destination URLs are never returned. | |
| POST | `/notification-channels` | admin | Create a channel. `201`. For `webhook` channels the response contains `signing_secret` once. At most 25 per organization. | `kind` (`email`, `webhook`, `slack`), `name`, `recipients` (email: 1-20 addresses), `url` (webhook and Slack), `enabled` |
| PATCH | `/notification-channels/{channel_id}` | admin | Enable or disable a channel. | Query `enabled` (`true` or `false`) |
| DELETE | `/notification-channels/{channel_id}` | admin | Delete a channel and its delivery history. `204`. | |
| POST | `/notification-channels/{channel_id}/test` | admin | Send a labelled test message. Returns `{"ok": bool, "status": n}` or `{"ok": false, "error": "..."}`. | |
| POST | `/notification-rules` | admin | Route incident events to a channel. `201` with `{"id": "..."}`. | `channel_id`, `project_id` (optional), `env_id` (optional), `min_severity` (default `high`), `events` (subset of `opened`, `severity_increased`, `reopened`, `resolved`; empty means all), `enabled` |
| DELETE | `/notification-rules/{rule_id}` | admin | Delete a routing rule. `204`. | |
| GET | `/notification-deliveries` | admin | Recent external deliveries with `status`, `attempts`, `last_error`, `response_status`. | `limit` (1-200, default 50) |
| GET | `/notifications` | viewer | The caller's in-app notifications and `unread` count. | `unread_only`, `limit` (1-100, default 30) |
| POST | `/notifications/read` | viewer | Mark the caller's notifications read. `204`. | Query `notification_id` (optional; omit to mark all) |

Channel destination rules, enforced at creation and again at every delivery:

- Webhook URLs must use `https` and resolve only to public addresses. Private, loopback and reserved addresses are refused unless `WEBHOOK_ALLOW_PRIVATE_NETWORKS=true` (development only; refused at startup in production).
- Slack channels must use an `https://hooks.slack.com/` incoming-webhook URL.
- URLs with embedded credentials are refused.

See [Webhooks](#webhooks) for the payload and signature.

### Runbooks and search

Paths start with `/orgs/{org_id}`.

| Method | Path | Role | Purpose | Key parameters and body fields |
| --- | --- | --- | --- | --- |
| GET | `/runbooks` | viewer | All runbooks, ordered by title. | |
| POST | `/runbooks` | developer | Create a runbook and index it for retrieval. `201`. At most 500 per organization. | `title` (2-200), `content` (10-20000), `project_id` (optional) |
| PUT | `/runbooks/{runbook_id}` | developer | Replace a runbook and re-index it. | Same body |
| DELETE | `/runbooks/{runbook_id}` | developer | Delete a runbook and its search document. `204`. | |
| GET | `/search` | viewer | Hybrid keyword and vector search over this organization's incidents, runbooks and error-log signatures. | `q` (2-300), `kind` (`incident`, `runbook`, `log_signature`), `project_id`, `limit` (1-30, default 10) |

Search hit: `kind`, `ref_id`, `title`, `snippet`, `service`, `ts`, `score`, `matched` (`keyword`, `semantic`), `meta`.

Runbook text is retrieved as evidence for matching incidents and is treated as untrusted input by the report generator.

### Usage and billing

Paths start with `/orgs/{org_id}`.

| Method | Path | Role | Purpose | Key parameters and body fields |
| --- | --- | --- | --- | --- |
| GET | `/usage` | viewer | Plan limits, month-to-date usage, daily series and per-project totals. Telemetry counters lag by about 30 seconds. | `days` (1-92, default 30) |
| GET | `/billing` | viewer | Current plan, status, provider mode, overrides, available plans. | |
| POST | `/billing/plan` | owner | Change plan through the billing provider. In production no provider is configured and this returns `409`. Outside production the built-in `local_test` provider applies the change immediately and charges nothing. | `plan_key` (`free`, `pro`, `enterprise`) |

`/usage` response fields: `plan`, `month`, `current` (`events`, `bytes`, `llm_investigations`, `llm_input_tokens`, `llm_output_tokens`, `projects`, `members`), `daily`, `by_project`, `note`.

No prices are defined in this release. Plan limits are configuration; see [DEPLOYMENT.md](DEPLOYMENT.md#plans-and-quotas).

### Models

Paths start with `/orgs/{org_id}`.

| Method | Path | Role | Purpose | Key parameters and body fields |
| --- | --- | --- | --- | --- |
| GET | `/models` | viewer | Model versions trained on this organization's data, plus platform-wide models (`shared: true`, read-only). | `limit` (1-300, default 100) |
| POST | `/models/{model_id}/promote` | admin | Promote a `candidate` or `archived` model to `production`. `409` for any other stage. | |
| POST | `/models/{model_id}/rollback` | admin | Archive this production model and restore the previously promoted one for the same scope. `409` if there is none. | |

Model object: `id`, `kind`, `scope`, `env_id`, `version`, `stage`, `training_rows`, `dataset_hash` (first 16 characters), `metrics`, `params`, `notes`, `created_at`, `promoted_at`, `shared`.

### System

| Method | Path | Role | Purpose |
| --- | --- | --- | --- |
| GET | `/orgs/{org_id}/system` | admin | Health of the shared processing pipeline: `bucket_seconds`, `llm_provider`, `embedding_provider`, `email_configured`, and `workers` (`kind`, `name`, `healthy`, `last_beat_at`, `info`). Contains no tenant data. A worker is `healthy` if it reported within the last 90 seconds. |

Operational endpoints outside `/api/v1` on the REST API service:

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/healthz` | Liveness: `{"status": "ok"}` |
| GET | `/readyz` | Readiness: checks the database and Redis. `503` when the database is unreachable. Redis being unavailable is reported but does not fail readiness. |
| GET | `/metrics` | Prometheus metrics. In production the Caddy proxy does not route this path, and the handler returns `404` when the request carries `X-Forwarded-For`. |

### Public

| Method | Path | Role | Purpose |
| --- | --- | --- | --- |
| GET | `/public/plans` | none | Plan limits for the public plans page, a `pricing_note`, and `registration_enabled`. |

## Ingestion API

The ingestion gateway (`api/app/ingest/server.py`) is the only entry point for customer telemetry. It authenticates the key, enforces limits, validates the payload against the OTLP schema and writes it to Kafka. It answers `200` only after the Kafka broker has acknowledged the message. Delivery to storage is at-least-once with idempotent writes; SentinelAI makes no exactly-once claim.

### Authentication

Send the ingestion key in one of two headers. `x-sentinel-key` is preferred and wins if both are present.

```text
x-sentinel-key: snt_...
Authorization: Bearer snt_...
```

For gRPC, send the same values as request metadata (`x-sentinel-key` or `authorization`).

A key is bound to exactly one project and environment. The organization, project and environment of stored telemetry always come from the key, never from the payload. The key is checked before the request body is read.

Revoking or rotating a key takes effect within about 5 seconds on each gateway instance (the in-process cache lifetime).

### Endpoints

| Method | Path | Body | Success |
| --- | --- | --- | --- |
| POST | `/v1/traces` | OTLP `ExportTraceServiceRequest` | `200` |
| POST | `/v1/metrics` | OTLP `ExportMetricsServiceRequest` | `200` |
| POST | `/v1/logs` | OTLP `ExportLogsServiceRequest` | `200` |
| POST | `/v1/events` | JSON deployment or change event | `202` `{"accepted": true}` |
| GET | `/healthz` | | `200` `{"status": "ok"}` |
| GET | `/readyz` | | `200` when Kafka is reachable, otherwise `503` |
| GET | `/metrics` | | Prometheus metrics |

OTLP/HTTP details:

| Aspect | Accepted |
| --- | --- |
| `Content-Type` | `application/x-protobuf` (default when the header is absent), `application/protobuf`, `application/json` |
| `Content-Encoding` | none, `identity`, `gzip`, `deflate` |
| OTLP/JSON ids | `traceId`, `spanId`, `parentSpanId` as hex strings, as the OTLP/JSON specification requires |
| Success body | An empty OTLP export response in the request's encoding (`{}` for JSON) |
| Unknown JSON fields | Ignored |

A request that contains no spans, log records or data points is answered `200` and nothing is published.

OTLP/gRPC is served on port 4317 with the standard `TraceService`, `MetricsService` and `LogsService` `Export` methods. Gzip compression is supported. The gateway listens without TLS; in the production Compose overlay, TLS terminates at the Caddy proxy, which forwards gRPC on the ingestion domain over HTTP/2.

### Deployment and change events

`POST /v1/events` reports a deployment or operational change so that it can be weighed during root-cause analysis.

| Field | Type | Notes |
| --- | --- | --- |
| `kind` | string | Required. `deployment`, `config_change`, `restart`, `infra_change` or `rollback` |
| `service` | string, up to 128 | Service the change applies to |
| `version` | string, up to 64 | |
| `description` | string, up to 2000 | Redacted before storage |
| `attributes` | object, up to 32 keys | Values must be strings, numbers or booleans |
| `occurred_at` | ISO 8601 timestamp | Defaults to the time of receipt |
| `idempotency_key` | string, up to 80 | A repeated event with the same key in the same environment is stored once. Without a key, events are de-duplicated on `kind`, `service`, `version` and `occurred_at`. |

A change in a service's `service.version` resource attribute is also recorded automatically as a `deployment` event with source `detected`.

### Limits

Defaults; each is a setting described in [DEPLOYMENT.md](DEPLOYMENT.md#environment-variables).

| Limit | Default | Setting |
| --- | --- | --- |
| Request body as sent (compressed) | 4 MiB | `INGEST_MAX_BODY_BYTES` |
| Request body after decompression | 16 MiB | `INGEST_MAX_DECOMPRESSED_BYTES` |
| gRPC message size | 16 MiB | `INGEST_MAX_DECOMPRESSED_BYTES` |
| Key length | 128 characters; must start with `snt_` | |
| Requests per second, per key | The plan's `ingest_requests_per_second` (Free 100, Pro 500, Enterprise 2000), capped at 10 × `INGEST_RATE_LIMIT_PER_SECOND` (default cap 2000) | |
| Telemetry items per month, per organization | The plan's `monthly_events` (Free 3,000,000; Pro 200,000,000; Enterprise unlimited). Spans, log records and metric data points each count as one item. | |

In the production overlay the Caddy proxy additionally rejects request bodies over 17 MB on the ingestion domain.

If Redis is unavailable the gateway does not enforce the rate limit or the monthly quota (it fails open) and does not record usage for those requests.

Content limits applied after acceptance (attribute counts, value lengths, timestamps, series cardinality) are described in [INTEGRATION_GUIDE.md](INTEGRATION_GUIDE.md#limits-and-normalisation).

### Status codes and client behaviour

HTTP errors from the gateway have this shape:

```json
{"code": 401, "message": "Invalid, expired or revoked ingestion key"}
```

| Status | Cause | What the client should do |
| --- | --- | --- |
| `200` | Export accepted and acknowledged by Kafka | Nothing |
| `202` | Event accepted (`/v1/events`) | Nothing |
| `400` | Body is not a valid OTLP request for this signal, is not valid compressed data, an id is not hex, or the event JSON failed validation (an `errors` list is included) | Do not retry. Fix the payload. |
| `401` | Key missing, malformed, unknown, expired or revoked, or its project is archived | Do not retry. Fix the key. |
| `413` | Body exceeds the compressed or decompressed size limit | Do not retry the same payload. Send smaller batches. |
| `415` | Unsupported `Content-Type` or `Content-Encoding` | Do not retry. Use protobuf or JSON, optionally gzip. |
| `429` with `Retry-After: 1` | Per-key request rate exceeded | Retry with backoff. OpenTelemetry exporters do this automatically. |
| `429` with `Retry-After: 3600` | Organization's monthly telemetry quota exceeded | Retrying will not help until the quota resets or the plan changes. Check usage. |
| `503` with `Retry-After: 5` | Kafka did not acknowledge in time or the gateway's producer queue is full | Retry with backoff. The data was not accepted. |

gRPC status mapping: `401` → `UNAUTHENTICATED`, `429` → `RESOURCE_EXHAUSTED`, everything else → `UNAVAILABLE`.

A `200` means the telemetry is durable in Kafka. It does not mean it has been stored or analysed yet; the telemetry writer may still drop individual items that violate content limits (see the integration guide).

## Examples

The examples use `curl` and `jq` against a local stack started as described in [DEPLOYMENT.md](DEPLOYMENT.md#local-development). They were written from the router code and the request shapes used in `api/tests/` and `dashboard/e2e/onboarding.spec.ts`; they were not executed while writing this document.

```bash
API=http://localhost:8000/api/v1
INGEST=http://localhost:4318
```

### 1. Register and get a bearer token

```bash
curl -s -X POST "$API/auth/register" \
  -H 'Content-Type: application/json' \
  -d '{"email": "dev@example.com", "password": "a-long-unique-passphrase",
       "full_name": "Dev User", "organization_name": "Acme", "issue_token": true}' \
  | tee /tmp/sentinel-session.json | jq '{token, org: .memberships[0].org_id}'

TOKEN=$(jq -r .token /tmp/sentinel-session.json)
ORG=$(jq -r '.memberships[0].org_id' /tmp/sentinel-session.json)
```

### 2. Log in with an existing account

```bash
TOKEN=$(curl -s -X POST "$API/auth/login" \
  -H 'Content-Type: application/json' \
  -d '{"email": "dev@example.com", "password": "a-long-unique-passphrase", "issue_token": true}' \
  | jq -r .token)
ORG=$(curl -s "$API/orgs" -H "Authorization: Bearer $TOKEN" | jq -r '.[0].id')
```

### 3. Create a project

```bash
curl -s -X POST "$API/orgs/$ORG/projects" \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"name": "Shop API", "description": "Storefront backend"}' \
  | tee /tmp/sentinel-project.json | jq '{id, environments: [.environments[] | {id, name}]}'

PROJECT=$(jq -r .id /tmp/sentinel-project.json)
ENV=$(jq -r '.environments[] | select(.name == "production") | .id' /tmp/sentinel-project.json)
```

### 4. Create an ingestion key

The plaintext key is returned once.

```bash
KEY=$(curl -s -X POST "$API/orgs/$ORG/projects/$PROJECT/keys" \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d "{\"name\": \"local test\", \"env_id\": \"$ENV\"}" | jq -r .key)
echo "$KEY"   # snt_...
```

### 5. Send a trace as OTLP/JSON

```bash
START=$(( $(date +%s) * 1000000000 ))
END=$(( START + 42000000 ))
TRACE_ID=$(openssl rand -hex 16)
SPAN_ID=$(openssl rand -hex 8)

curl -s -X POST "$INGEST/v1/traces" \
  -H "x-sentinel-key: $KEY" -H 'Content-Type: application/json' \
  -d "{
    \"resourceSpans\": [{
      \"resource\": {\"attributes\": [
        {\"key\": \"service.name\", \"value\": {\"stringValue\": \"storefront\"}},
        {\"key\": \"service.version\", \"value\": {\"stringValue\": \"1.0.0\"}}]},
      \"scopeSpans\": [{\"spans\": [{
        \"traceId\": \"$TRACE_ID\", \"spanId\": \"$SPAN_ID\",
        \"name\": \"GET /products\", \"kind\": 2,
        \"startTimeUnixNano\": \"$START\", \"endTimeUnixNano\": \"$END\",
        \"attributes\": [{\"key\": \"http.response.status_code\", \"value\": {\"intValue\": \"200\"}}]
      }]}]
    }]
  }"
# {}
```

### 6. Send a log record

```bash
curl -s -X POST "$INGEST/v1/logs" \
  -H "x-sentinel-key: $KEY" -H 'Content-Type: application/json' \
  -d "{
    \"resourceLogs\": [{
      \"resource\": {\"attributes\": [{\"key\": \"service.name\", \"value\": {\"stringValue\": \"storefront\"}}]},
      \"scopeLogs\": [{\"logRecords\": [{
        \"timeUnixNano\": \"$START\", \"severityNumber\": 17,
        \"body\": {\"stringValue\": \"payment provider returned 502\"},
        \"traceId\": \"$TRACE_ID\"
      }]}]
    }]
  }"
```

### 7. Report a deployment

```bash
curl -s -X POST "$INGEST/v1/events" \
  -H "x-sentinel-key: $KEY" -H 'Content-Type: application/json' \
  -d '{"kind": "deployment", "service": "storefront", "version": "1.4.0",
       "description": "Release 1.4.0", "idempotency_key": "deploy-1.4.0"}'
# {"accepted":true}
```

### 8. Read back what was stored

```bash
curl -s "$API/orgs/$ORG/envs/$ENV/traces/$TRACE_ID" -H "Authorization: Bearer $TOKEN" | jq '{services, spans: (.spans | length)}'
curl -s "$API/orgs/$ORG/envs/$ENV/logs?minutes=15&q=provider" -H "Authorization: Bearer $TOKEN" | jq '.items[] | {ts, service, severity, body}'
curl -s "$API/orgs/$ORG/envs/$ENV/services?minutes=15" -H "Authorization: Bearer $TOKEN" | jq '.items[] | {name, health, requests}'
```

### 9. List incidents

```bash
curl -s "$API/orgs/$ORG/incidents?status=active&sort=severity&limit=10" \
  -H "Authorization: Bearer $TOKEN" \
  | jq '{total, items: [.items[] | {id, number, title, severity, status, root_cause_service}]}'
```

### 10. Get one incident

```bash
INCIDENT=$(curl -s "$API/orgs/$ORG/incidents?limit=1" -H "Authorization: Bearer $TOKEN" | jq -r '.items[0].id')

curl -s "$API/orgs/$ORG/incidents/$INCIDENT" -H "Authorization: Bearer $TOKEN" \
  | jq '{title, status, candidates: [.candidates[] | {rank, service, category, score}], evidence: (.evidence | length), report: .report.generator}'
```

### 11. Acknowledge, then resolve

```bash
curl -s -X POST "$API/orgs/$ORG/incidents/$INCIDENT/actions/acknowledge" \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"note": "looking into it"}' | jq '{status, assignee_name, acknowledged_at}'

curl -s -X POST "$API/orgs/$ORG/incidents/$INCIDENT/actions/resolve" \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"note": "connection pool size raised"}' | jq '{status, resolved_at}'
```

The body is required; send `{}` if there is no note.

### 12. Submit feedback on the root cause

```bash
curl -s -X POST "$API/orgs/$ORG/incidents/$INCIDENT/feedback" \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"target": "root_cause", "verdict": "correct", "comment": "confirmed in the post-incident review"}'
```

To record a different true cause, send `"verdict": "incorrect"` with `"actual_service": "<service name>"`.

### Using the cookie session instead

```bash
curl -s -c /tmp/sentinel-cookies.txt -X POST "$API/auth/login" \
  -H 'Content-Type: application/json' \
  -d '{"email": "dev@example.com", "password": "a-long-unique-passphrase"}' > /tmp/sentinel-session.json
CSRF=$(jq -r .csrf_token /tmp/sentinel-session.json)

curl -s -b /tmp/sentinel-cookies.txt "$API/orgs"                         # GET: no CSRF header needed
curl -s -b /tmp/sentinel-cookies.txt -X POST "$API/orgs" \
  -H "X-CSRF-Token: $CSRF" -H 'Content-Type: application/json' \
  -d '{"name": "Second organization"}'                                   # unsafe method: CSRF header required
```

## Webhooks

A `webhook` notification channel receives an HTTP `POST` for each incident event routed to it. The implementation is in `api/app/notifications/dispatch.py`.

### Events

| `event` value | Sent when |
| --- | --- |
| `incident.opened` | A new incident is opened. The first notification waits up to 90 seconds for the first analysis so it can name a probable origin. |
| `incident.severity_increased` | The incident's severity changed and the change is still current. |
| `incident.reopened` | A resolved incident recurred or was reopened. |
| `incident.resolved` | The incident was resolved manually or automatically. |
| `test` | An admin used the channel test endpoint. |

### Request

```text
POST <your URL>
Content-Type: application/json
User-Agent: SentinelAI-Webhook/1
X-Sentinel-Event: incident.opened
X-Sentinel-Timestamp: 1798495200
X-Sentinel-Signature: sha256=<hex digest>
```

```json
{
  "event": "incident.opened",
  "incident": {
    "id": "0f6c1a52-…",
    "number": 12,
    "title": "Elevated error rate in checkout, payment",
    "severity": "high",
    "status": "open",
    "affected_services": ["checkout", "payment"],
    "probable_root_cause": "db-service",
    "root_cause_uncertain": false,
    "started_at": "2026-12-28T15:20:00+00:00",
    "url": "http://localhost:3000/app/incidents/0f6c1a52-…",
    "project_id": "…",
    "environment_id": "…"
  },
  "sent_at": "2026-12-28T15:21:34.120000+00:00"
}
```

The values above are illustrative. `probable_root_cause` is `null` until an analysis has completed. The body is compact JSON (no whitespace between tokens); verify the signature over the raw bytes you received, not over re-serialised JSON.

### Delivery

| Behaviour | Value |
| --- | --- |
| Timeout | 8 seconds |
| Redirects | Not followed |
| Success | Any status below 400 |
| Retries | Up to 6 attempts in total, waiting `min(3600, 15 × 2^attempt)` seconds between attempts |
| Not retried | `4xx` responses other than `408` and `429`, and destinations that fail the address check |
| De-duplication | One delivery per channel per incident timeline entry |

Deliveries are attempted by the pipeline worker. A receiver should respond quickly and treat the same `event` for the same incident as idempotent.

### Verifying the signature

The signature is HMAC-SHA256, keyed with the channel's signing secret, over the timestamp, a literal `.`, and the raw request body. The signing secret is returned once in the `signing_secret` field when the channel is created.

```python
import hashlib
import hmac
import time


def verify_sentinel_webhook(secret: str, headers: dict, raw_body: bytes, tolerance_seconds: int = 300) -> bool:
    """Return True if the request was signed by SentinelAI with `secret`."""
    timestamp = headers.get("X-Sentinel-Timestamp", "")
    signature = headers.get("X-Sentinel-Signature", "")
    if not timestamp.isdigit() or not signature.startswith("sha256="):
        return False
    # Reject old requests to limit replay. The tolerance is the receiver's choice.
    if abs(time.time() - int(timestamp)) > tolerance_seconds:
        return False
    expected = hmac.new(secret.encode(), timestamp.encode() + b"." + raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature[len("sha256="):])
```

Header names are case-insensitive; look them up the way your framework requires. The timestamp tolerance is not enforced by SentinelAI; it is a recommendation for receivers.

Slack channels receive a Slack-formatted message (`{"text": "..."}`) and are not signed. Email channels send a plain-text message to each recipient through the configured SMTP relay.
