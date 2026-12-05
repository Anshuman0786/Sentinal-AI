# SentinelAI Data Contracts

This document defines the canonical JSON payloads exchanged between the SentinelAI backend (`api/`), streaming/ML pipelines (`streaming/`, `ml/`, `retrieval/`), and frontend (`dashboard/`).

---

## 1. Incident

Represents a grouped set of telemetry anomalies affecting one or more services.

### Schema

| Field | Type | Required | Description |
|---|---|---|---|
| `id` | `string` | Yes | Unique incident identifier (e.g., `"inc-1001"`) |
| `title` | `string` | Yes | Short human-readable incident headline |
| `summary` | `string` | Yes | High-level description of symptoms and scope |
| `severity` | `"critical" \| "high" \| "medium" \| "low"` | Yes | Impact severity |
| `status` | `"open" \| "investigating" \| "resolved"` | Yes | Current lifecycle state |
| `affected_services` | `string[]` | Yes | List of impacted service names |
| `started_at` | `string (ISO-8601)` | Yes | Timestamp when the first anomaly was detected |
| `resolved_at` | `string (ISO-8601) \| null` | No | Timestamp when the incident was resolved |
| `created_at` | `string (ISO-8601)` | Yes | Record creation timestamp |

### Example JSON

```json
{
  "id": "inc-1001",
  "title": "Checkout 504 timeouts due to DB connection-pool exhaustion",
  "summary": "Checkout and payment requests began timing out after db-service exhausted its 20-connection pool.",
  "severity": "critical",
  "status": "investigating",
  "affected_services": ["checkout", "payment", "db-service"],
  "started_at": "2026-12-05T14:12:00Z",
  "resolved_at": null,
  "created_at": "2026-12-05T14:12:30Z"
}
```

---

## 2. Root Cause (with Evidence)

Represents a ranked candidate root cause for an incident, backed by telemetry evidence.

### Schema

| Field | Type | Required | Description |
|---|---|---|---|
| `id` | `string` | Yes | Unique root cause identifier |
| `incident_id` | `string` | Yes | Parent incident ID |
| `rank` | `integer` | Yes | 1-indexed likelihood rank (`1` = most probable) |
| `title` | `string` | Yes | Concise root cause statement |
| `service` | `string` | Yes | Primary suspect microservice |
| `confidence` | `number (0.0–1.0)` | Yes | Model/ranking confidence score |
| `category` | `"database" \| "deployment" \| "network" \| "resource" \| "unknown"` | Yes | Failure category |
| `description` | `string` | Yes | Detailed explanation of how this caused the incident |
| `evidence` | `Evidence[]` | Yes | Supporting logs, metrics, traces, or deployment events |

#### `Evidence` Object

| Field | Type | Required | Description |
|---|---|---|---|
| `id` | `string` | Yes | Evidence item ID |
| `type` | `"log" \| "metric" \| "trace" \| "deployment"` | Yes | Telemetry signal type |
| `source_service` | `string` | Yes | Service that emitted the signal |
| `timestamp` | `string (ISO-8601)` | Yes | Signal timestamp |
| `summary` | `string` | Yes | One-line takeaway |
| `snippet` | `string` | Yes | Raw log line, metric reading, trace span, or commit hash |
| `metadata` | `object` | No | Extra structured attributes (e.g., `trace_id`, `status_code`) |

### Example JSON

```json
{
  "id": "rc-2001",
  "incident_id": "inc-1001",
  "rank": 1,
  "title": "PostgreSQL connection pool exhausted in db-service",
  "service": "db-service",
  "confidence": 0.91,
  "category": "database",
  "description": "Active DB connections reached max_pool_size=20 due to unclosed long-running queries, causing upstream payment and checkout requests to block and time out.",
  "evidence": [
    {
      "id": "ev-3001",
      "type": "log",
      "source_service": "db-service",
      "timestamp": "2026-12-05T14:12:04Z",
      "summary": "Connection pool acquisition timeout logged",
      "snippet": "ERROR [db-service] PoolExhaustedError: Timeout waiting for connection (active=20/20, wait_ms=5000)",
      "metadata": {
        "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736",
        "pool_size": 20
      }
    },
    {
      "id": "ev-3002",
      "type": "metric",
      "source_service": "db-service",
      "timestamp": "2026-12-05T14:12:10Z",
      "summary": "DB pool utilization hit 100%",
      "snippet": "db_pool_active_connections{service=\"db-service\"} = 20 (100% of limit)",
      "metadata": {
        "metric_name": "db_pool_active_connections",
        "value": 20
      }
    }
  ]
}
```

---

## 3. Report

Represents an evidence-backed postmortem / triage report generated for an incident.

### Schema

| Field | Type | Required | Description |
|---|---|---|---|
| `id` | `string` | Yes | Unique report identifier |
| `incident_id` | `string` | Yes | Parent incident ID |
| `summary` | `string` | Yes | Executive summary of the incident and top root cause |
| `impact` | `string` | Yes | User-facing and system impact description |
| `timeline` | `TimelineEvent[]` | Yes | Chronological sequence of key events |
| `recommended_actions` | `string[]` | Yes | Concrete remediation and follow-up steps |
| `generated_by` | `string` | Yes | Generator identifier (e.g., `"sentinel-mock-generator"`) |
| `created_at` | `string (ISO-8601)` | Yes | Report generation timestamp |

#### `TimelineEvent` Object

| Field | Type | Required | Description |
|---|---|---|---|
| `timestamp` | `string (ISO-8601)` | Yes | Event timestamp |
| `event` | `string` | Yes | Description of what happened |
| `service` | `string` | No | Associated service name |

### Example JSON

```json
{
  "id": "rep-4001",
  "incident_id": "inc-1001",
  "summary": "Checkout experienced a 14-minute surge in HTTP 504 errors caused by connection-pool exhaustion in db-service.",
  "impact": "Approximately 38% of checkout attempts failed between 14:12Z and 14:26Z.",
  "timeline": [
    {
      "timestamp": "2026-12-05T14:11:45Z",
      "event": "Long-running analytical query held 12 connections open",
      "service": "db-service"
    },
    {
      "timestamp": "2026-12-05T14:12:04Z",
      "event": "Connection pool reached 20/20; new queries began timing out",
      "service": "db-service"
    },
    {
      "timestamp": "2026-12-05T14:12:12Z",
      "event": "Checkout error rate crossed 5% threshold, triggering incident inc-1001",
      "service": "checkout"
    }
  ],
  "recommended_actions": [
    "Terminate idle-in-transaction queries exceeding 10 seconds.",
    "Increase db-service connection pool limit or add PgBouncer pooling.",
    "Add circuit breaking in payment before calling db-service."
  ],
  "generated_by": "sentinel-mock-generator",
  "created_at": "2026-12-05T14:13:00Z"
}
```

---

## 4. Feedback

Human-in-the-loop verification submitted from the Dashboard.

### Request Schema (`POST /feedback`)

| Field | Type | Required | Description |
|---|---|---|---|
| `incident_id` | `string` | Yes | Target incident ID |
| `root_cause_id` | `string \| null` | No | Optional specific root cause being rated |
| `verdict` | `"correct" \| "incorrect" \| "uncertain"` | Yes | Engineer assessment |
| `comment` | `string \| null` | No | Optional explanation or notes |
