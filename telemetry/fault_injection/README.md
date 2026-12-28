# Fault scenarios for the demo system

`run_scenario.py` breaks one of the bundled demo services on purpose, holds the
fault for a while, undoes it, and records which service was really at fault.
It needs only Python 3 (standard library).

**Demo only.** The fault endpoints exist only in the demo services under
`telemetry/` and answer 403 unless `DEMO_FAULTS_ENABLED=true`. The runner
refuses any target that is not on `localhost`, `127.0.0.1` or `::1` unless you
pass `--i-know-this-is-a-test-environment`.

## Usage

Start the demo (`docker compose --profile demo up -d --build`), then from the
repository root:

```bash
python3 telemetry/fault_injection/run_scenario.py list
python3 telemetry/fault_injection/run_scenario.py run db_pool_exhaustion --duration 120
python3 telemetry/fault_injection/run_scenario.py reset
```

`run` enables the fault, waits for `--duration` seconds (default 120) and
always resets it, also on Ctrl-C or SIGTERM. `reset` clears every fault on all
four services. Service URLs default to the demo's published ports and can be
changed with `--checkout-url`, `--payment-url`, `--db-url` and
`--inventory-url`.

Exit codes: 0 success, 1 a fault could not be enabled or undone, 130 interrupted.

## Scenarios

| Scenario | Root service | Category | What happens |
| --- | --- | --- | --- |
| `db_pool_exhaustion` | db-service | database | queries fail fast with 503 and `PoolExhaustedError`, pool gauge pinned at max |
| `db_latency` | db-service | database | every query takes 600 ms longer |
| `payment_bad_deployment` | payment | deployment | payment "1.4.0" fails with `KeyError: 'currency_rate'` |
| `payment_cpu_saturation` | payment | resource | 120 ms of real CPU work per request |
| `payment_queue_backlog` | payment | resource | `work_queue_depth` grows, requests wait behind it |
| `inventory_errors` | inventory | unknown | half of the requests fail with HTTP 500 |
| `inventory_memory_pressure` | inventory | resource | 90 MB allocated in 10 MB steps, slower responses |
| `payment_dependency_failure` | payment | dependency | payment's calls to db-service fail before they are sent |
| `checkout_network_issues` | checkout | network | 40% of checkout's outgoing calls fail or are delayed |
| `db_unavailable` | db-service | network | `docker compose --profile demo stop db-service`, then `start` |

The CPU and latency scenarios are sized for the default demo load of 5
requests per second. At a much higher `DEMO_RPS` they overload the service
instead of merely slowing it down.

## Deployment events

`payment_bad_deployment` also reports a `deployment` event when the fault
starts and a `rollback` event when it ends, if both variables are set:

```bash
export SENTINEL_INGEST_URL=http://localhost:4318
export SENTINEL_INGEST_KEY=<the demo project's ingest key>
```

## Ground-truth labels

Each completed or interrupted run appends one line to
`telemetry/fault_injection/labels.jsonl` (gitignored):

```json
{"scenario": "db_latency", "root_service": "db-service", "category": "database", "started_at": "2026-01-01T10:00:00Z", "ended_at": "2026-01-01T10:02:00Z"}
```

If `SENTINEL_API_URL`, `SENTINEL_API_TOKEN`, `SENTINEL_ORG_ID` and
`SENTINEL_ENV_ID` are all set, the same JSON is also sent to
`{SENTINEL_API_URL}/api/v1/orgs/{org}/envs/{env}/fault-labels` with
`Authorization: Bearer <token>`. A failure there is printed as a warning and
does not fail the run.

## Fault endpoints

The runner uses these; they can also be called directly.

| Service | Endpoint |
| --- | --- |
| all | `GET /fault`, `POST /fault/reset`, `POST /fault/latency?latency_ms=`, `POST /fault/errors?ratio=` |
| db-service | `POST /fault/pool-exhaustion?enabled=` |
| payment | `POST /fault/cpu-saturation?burn_ms=` (max 150), `POST /fault/bad-deployment?enabled=`, `POST /fault/dependency-failure?enabled=`, `POST /fault/queue-backlog?enabled=` |
| inventory | `POST /fault/memory-pressure?mb=` (max 90), `POST /fault/dependency-failure?enabled=` |
| checkout | `POST /fault/network-issues?ratio=` |
