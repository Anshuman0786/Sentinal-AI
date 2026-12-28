# Security

This document describes SentinelAI's threat model, the controls that are implemented,
how each is verified, and what is known to be missing. It reflects a self-review by the
development team. **No independent security audit or penetration test has been
performed.** Do not treat the platform as production-hardened until one has.

To report a vulnerability, contact the maintainers privately (do not open a public issue)
with steps to reproduce.

## 1. Assets and trust boundaries

| Asset | Why it matters |
|---|---|
| Customer telemetry (logs, traces, metrics) | May contain business and personal data despite redaction |
| Incidents, reports, runbooks | Describe weaknesses of customer systems |
| Ingestion keys | Allow writing telemetry into a project |
| Sessions, password hashes | Account takeover |
| Channel secrets (webhook URLs, signing secrets) | Message forgery, information disclosure |
| The platform's own availability | Ingestion must keep working during customer incidents |

Boundaries:

1. **Internet → reverse proxy** (TLS termination).
2. **Proxy → ingestion gateway**: unauthenticated OTLP until the key is checked.
3. **Proxy → dashboard/API**: browser sessions.
4. **Platform → outside**: webhooks, Slack, SMTP, optional LLM provider.
5. **Telemetry content → LLM prompt**: untrusted text enters a model context.
6. **Internal network**: PostgreSQL, Redis, Kafka are not authenticated against each other
   in the Compose setup and must not be exposed.

## 2. Threats and controls

| # | Threat | Control | Verified by |
|---|---|---|---|
| T1 | A tenant reads or changes another tenant's data, including by guessing ids | All tenant routes go through `OrgContext`; rows are loaded with `org_id` in the query; telemetry SQL filters on `env_id` and `org_id`; search filters by organization in SQL; non-members get the same 404 as for a missing organization | `tests/test_tenant_isolation.py`, `test_api_workflow.py::test_other_tenant_cannot_see_or_touch_the_incident`, `test_investigation.py::test_search_never_returns_another_organizations_documents` |
| T2 | A client writes telemetry into another tenant | Scope comes only from the key, set by the gateway in Kafka headers; payload attributes cannot change it | `tests/test_ingestion.py` (scope assertions) |
| T3 | Privilege escalation within an organization | Server-side role checks on every mutating route; only owners change ownership; nobody grants above their own role; last owner cannot leave | `tests/test_rbac.py` |
| T4 | Credential theft from the database | Passwords: Argon2id (`argon2-cffi`). Session tokens, API keys, reset/verify/invite tokens: 256-bit random, stored as SHA-256 only. Channel secrets: Fernet-encrypted with a key derived from `SECRET_KEY` | `tests/test_auth.py` |
| T5 | Session theft / fixation | Opaque server-side sessions in an `HttpOnly`, `SameSite=Lax` cookie (`Secure` in production); absolute expiry and idle timeout; logout, per-session revoke, revoke-others; all sessions revoked on password reset | `tests/test_auth.py` |
| T6 | CSRF | Cookie-authenticated unsafe requests require `X-CSRF-Token` matching the session's token; bearer-token clients are exempt because browsers do not attach the header automatically; CORS allows listed origins only | `tests/test_auth.py::test_cookie_session_requires_csrf_token_for_unsafe_methods` |
| T7 | Brute force and enumeration | Rate limits on login (per IP + email), registration, reset, invitation preview; identical response for wrong password and unknown user (dummy hash verified to equalise timing); password-reset always returns 204 | `tests/test_auth.py` |
| T8 | SQL injection | SQLAlchemy with bound parameters everywhere; dynamic SQL is assembled only from constant fragments; inputs validated by Pydantic | Code review; `ruff` S-rules in CI |
| T9 | XSS | React escapes all rendered values; no `dangerouslySetInnerHTML`; API returns JSON with `nosniff`; dashboard CSP has no `unsafe-inline` for scripts (the one inline script is allowed by hash) | Code review; response headers checked in e2e setup |
| T10 | SSRF through webhooks | URLs must be https, without credentials; the host is resolved and every address must be public; the request connects to the validated IP with the original Host/SNI (no second DNS lookup); redirects are not followed; Slack URLs must be `hooks.slack.com` | `test_investigation.py::test_webhook_urls_to_internal_addresses_are_refused`, `::test_channel_api_rejects_unsafe_destinations_and_hides_secrets` |
| T11 | Forged or replayed webhooks at the receiver | HMAC-SHA256 over `timestamp.body` in `X-Sentinel-Signature`, timestamp in `X-Sentinel-Timestamp`; the signing secret is shown once | `test_investigation.py::test_webhook_delivery_is_signed_retried_and_deduplicated` |
| T12 | Resource exhaustion through ingestion | Authentication before the body is read; 4 MB body and 16 MB decompressed limits with bounded inflate; per-key rate limit; monthly quota; attribute, body and series-cardinality limits; bounded producer queue with 503 backpressure | `tests/test_ingestion.py` |
| T13 | Sensitive data stored from telemetry | Redaction of sensitive attribute keys and of secret/PII patterns (bearer tokens, JWTs, key=value secrets, URL credentials, cloud and vendor key shapes, emails, card numbers with Luhn check, SSNs) before storage | `tests/test_ingestion.py::test_sensitive_values_are_redacted_before_storage`, e2e onboarding test |
| T14 | Prompt injection through logs or runbooks | Untrusted text is delimited and neutralised; the model has no tools; output must validate against the schema, cite only supplied evidence, and name only services in the incident, or it is discarded; mitigations always require human approval; no remediation is executed | `tests/test_investigation.py` |
| T15 | Leaking internals in errors | Database errors return a generic 503; unhandled errors return a generic 500 with a request id; validation errors omit the submitted input; OpenAPI docs are disabled in production | `tests/test_auth.py::test_security_headers_and_sanitized_errors` |
| T16 | Deploying with development secrets | In production the process refuses to start with a default or short `SECRET_KEY`, a development database password, localhost or wildcard CORS, a non-https public URL, insecure cookies, fault injection, or private-network webhooks | `api/app/config.py` validator |
| T17 | Abuse of fault injection | Fault endpoints exist only in the demo services and can be locked off; the runner refuses non-local targets; SentinelAI itself only records labels, only for demo projects, only when `ALLOW_FAULT_INJECTION` is set (rejected in production) | Code review; agent-run checks of the runner |
| T18 | Missing accountability | Audit log of sign-ins (including failures), password and session events, membership, invitations, projects, keys, alert rules, channels, incident actions, feedback, plan and model changes | `tests/test_rbac.py::test_audit_log_records_security_actions` |

HTTP security headers on the API: `X-Content-Type-Options`, `X-Frame-Options: DENY`,
`Referrer-Policy`, `Permissions-Policy`, `Cross-Origin-Opener-Policy`,
`Content-Security-Policy: default-src 'none'`, `Cache-Control: no-store`, and HSTS in
production. The dashboard's nginx sends the same family plus its own CSP.

## 3. Key handling

- Ingestion keys (`snt_…`) are generated with `secrets.token_urlsafe(32)`, shown once,
  and stored as a hash with a display prefix.
- Keys are bound to one project and environment and are write-only: they cannot read
  anything.
- **Rotation** issues a replacement and lets the old key live for a chosen grace period
  (or revokes it immediately). **Revocation** takes effect within about 5 seconds (the
  gateway's in-process cache lifetime; the shared cache entry is deleted immediately).
- Optional expiry per key. The connection test uses a key that expires in 3 minutes and is
  revoked when the test ends.

## 4. Secrets

All secrets come from environment variables; none are committed. `.env`,
`.demo-credentials.json` and backups are gitignored. `SECRET_KEY` encrypts channel
secrets: rotating it makes stored webhook URLs unreadable (they must be re-entered).
Sessions and API keys do not depend on it.

## 5. Dependency scanning

CI runs `pip-audit` and `npm audit`. Results at the time of writing:

| Ecosystem | Result |
|---|---|
| npm (dashboard, production and development dependencies) | 0 known vulnerabilities after upgrading `react-router-dom` to 7.x and the Vite/Vitest toolchain |
| Python (backend) | 1 advisory: `pillow` 13.0.0 (CVE-2026-137940), a transitive dependency of `fastembed` with no fixed version listed by the scanner. SentinelAI does not process images; the package is imported but no image-decoding path is reachable from user input. Track and upgrade when a fix is published, or set `EMBEDDING_PROVIDER=hash` and remove `fastembed` if this is unacceptable |

## 6. Findings from the self-review

Fixed during development:

| Finding | Resolution |
|---|---|
| `GET …/envs/{id}/bucket` required no authentication (exposed two configuration values) | Now requires membership and environment ownership |
| Redaction treated any attribute key containing "pass" as sensitive (for example `passenger_count`) | Pattern narrowed to password/passwd/passphrase/pwd |
| Notification counts relied on driver row counts that are not reported for `ON CONFLICT` inserts | Switched to `RETURNING` |
| The in-app connection test reported gateway URLs in error text | Messages no longer echo internal URLs |
| `react-router` advisories (open redirect, ReDoS) | Upgraded to a patched major version |

Open (accepted for the release candidate, must be addressed before production):

| # | Finding | Risk | Recommended action |
|---|---|---|---|
| O1 | No independent audit or penetration test | Unknown unknowns | Commission one before handling customer data |
| O2 | PostgreSQL, Redis and Kafka have no authentication or TLS between services in Compose | Anyone on the internal network has full access | Network isolation at minimum; enable authentication and TLS in a real deployment |
| O3 | Tenant isolation is enforced in application code only | A future query that forgets the scope would leak | Add PostgreSQL row-level security as defence in depth; keep the isolation tests mandatory for new endpoints |
| O4 | Registration reveals whether an email is registered (409) | Account enumeration, rate-limited | Switch to "check your email" responses if this matters for your users |
| O5 | No multi-factor authentication or SSO | Password-only accounts | Add TOTP/WebAuthn and OIDC |
| O6 | Client IP for rate limiting comes from forwarded headers | Spoofable if the API is reachable without the proxy | Keep the API unreachable except through the proxy (production overlay does this) |
| O7 | Rate limiting and quotas fail open when Redis is down | Limits unenforced during a Redis outage | Deliberate for ingestion availability; alert on Redis health |
| O8 | Redaction is pattern-based | Secrets in unusual formats are stored | Customer guidance (INTEGRATION_GUIDE.md); consider field allow-lists per project |
| O9 | Model artifacts are joblib (pickle) files | Code execution if the model volume is writable by an attacker | Volume is written only by the platform's workers; keep it private; consider signed artifacts |
| O10 | Fonts are loaded from Google Fonts | Third-party request from the dashboard | Self-host the fonts |
| O11 | Deleting an organization removes relational rows by cascade, but its rows in the partitioned telemetry tables remain until retention removes them | Data outlives deletion by up to the retention period | Add an explicit purge job |
| O12 | LLM providers receive incident evidence (log lines, span data) | Data leaves the platform when an external provider is configured | Off by default; document to customers; prefer a self-hosted endpoint for sensitive data |
| O13 | `pillow` advisory (section 5) | Low in this usage | Upgrade when fixed |
| O14 | Audit log is in the same database and can be deleted with the organization | Not tamper-evident | Ship audit events to external storage |

## 7. Review checklist

Use this for every change that touches an endpoint, a query or an integration.

- [ ] New tenant route is under `/orgs/{org_id}` and takes `Org`, `Developer`, `Admin` or `Owner`.
- [ ] Rows are loaded with `ctx.get(...)`, `ctx.project(...)`, `ctx.environment(...)` or an explicit `org_id` predicate, never by id alone.
- [ ] A test accesses the new resource from a second organization, through both path styles, and expects 404.
- [ ] Mutations are role-checked on the server and write an audit entry.
- [ ] Request bodies are Pydantic models with length and range limits; list endpoints are paginated with a maximum page size.
- [ ] SQL uses bound parameters; any dynamic fragment is a constant.
- [ ] No secret, token, key or hash appears in a response, log line or error message.
- [ ] Outbound requests to user-supplied destinations go through `resolve_public_url`.
- [ ] Text from telemetry, runbooks or users that reaches an LLM is treated as data and the output is validated.
- [ ] Pipeline steps are idempotent (natural keys, unique constraints) and safe to run concurrently.
- [ ] New configuration with a development default is rejected in production if unsafe.
- [ ] `ruff check`, backend tests, dashboard type-check and tests pass; `pip-audit` and `npm audit` reviewed.
