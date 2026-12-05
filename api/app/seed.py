"""
Database seeder for SentinelAI.
Populates demo users (admin, engineer, viewer) and realistic mock incidents
when the database is empty.
"""

from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.auth import hash_password
from app.models import Feedback, Incident, Report, RootCause, User


def seed_database(db: Session) -> None:
    """Idempotently seed demo users and mock incidents."""
    if db.query(User).count() == 0:
        users = [
            User(
                id="usr-admin",
                username="admin",
                password_hash=hash_password("admin123"),
                role="admin",
                full_name="Aarav Sharma (Admin)",
            ),
            User(
                id="usr-engineer",
                username="engineer",
                password_hash=hash_password("engineer123"),
                role="engineer",
                full_name="Maya Chen (SRE)",
            ),
            User(
                id="usr-viewer",
                username="viewer",
                password_hash=hash_password("viewer123"),
                role="viewer",
                full_name="Jordan Patel (Viewer)",
            ),
        ]
        db.add_all(users)
        db.flush()

    if db.query(Incident).count() > 0:
        db.commit()
        return

    now = datetime.now(timezone.utc)

    # --- Incident 1: DB Connection-Pool Exhaustion ---
    inc1 = Incident(
        id="inc-1001",
        title="Checkout 504 timeouts due to DB connection-pool exhaustion",
        summary=(
            "Checkout and payment requests began timing out after db-service exhausted "
            "its 10-connection pool during peak traffic."
        ),
        severity="critical",
        status="investigating",
        affected_services=["checkout", "payment", "db-service"],
        started_at=now - timedelta(minutes=38),
        resolved_at=None,
        created_at=now - timedelta(minutes=37),
    )

    rc1_1 = RootCause(
        id="rc-1001-1",
        incident_id="inc-1001",
        rank=1,
        title="PostgreSQL connection pool exhausted in db-service",
        service="db-service",
        confidence=0.92,
        category="database",
        description=(
            "Active DB connections reached max_pool_size=10 due to unclosed long-running "
            "queries, causing upstream payment and checkout requests to block and time out."
        ),
        evidence=[
            {
                "id": "ev-1001-1",
                "type": "log",
                "source_service": "db-service",
                "timestamp": (now - timedelta(minutes=38)).isoformat(),
                "summary": "Connection pool acquisition timeout logged",
                "snippet": "ERROR [db-service] PoolExhaustedError: Timeout waiting for connection (active=10/10, order_id=ord-pool-3)",
                "metadata": {"trace_id": "4bf92f3577b34da6a3ce929d0e0e4736", "pool_size": 10},
            },
            {
                "id": "ev-1001-2",
                "type": "metric",
                "source_service": "db-service",
                "timestamp": (now - timedelta(minutes=37, seconds=30)).isoformat(),
                "summary": "DB pool utilization hit 100%",
                "snippet": 'db_pool_active_connections{service="db-service"} = 10 (100% of limit)',
                "metadata": {"metric": "db_pool_active_connections", "value": 10},
            },
            {
                "id": "ev-1001-3",
                "type": "trace",
                "source_service": "checkout",
                "timestamp": (now - timedelta(minutes=37)).isoformat(),
                "summary": "Distributed trace failed at db.acquire_connection span",
                "snippet": "span=checkout.process_order -> payment.authorize -> db.acquire_connection [HTTP 503]",
                "metadata": {"duration_ms": 5012.4, "http_status": 502},
            },
        ],
    )

    rc1_2 = RootCause(
        id="rc-1001-2",
        incident_id="inc-1001",
        rank=2,
        title="Missing retry backoff in payment -> db-service client",
        service="payment",
        confidence=0.41,
        category="network",
        description=(
            "The payment service retried failed DB queries immediately without jitter, "
            "amplifying contention on the already saturated pool."
        ),
        evidence=[
            {
                "id": "ev-1001-4",
                "type": "log",
                "source_service": "payment",
                "timestamp": (now - timedelta(minutes=36)).isoformat(),
                "summary": "Repeated upstream 503 errors from db-service",
                "snippet": "ERROR [payment] Upstream db-service failure: Server error '503 Service Unavailable'",
                "metadata": {"upstream": "db-service"},
            }
        ],
    )

    rep1 = Report(
        id="rep-1001",
        incident_id="inc-1001",
        summary=(
            "Checkout experienced a surge in HTTP 502/504 errors caused by connection-pool "
            "exhaustion inside db-service."
        ),
        impact="Approximately 38% of checkout attempts failed during the anomaly window.",
        timeline=[
            {
                "timestamp": (now - timedelta(minutes=39)).isoformat(),
                "event": "Long-running analytical query held 7 connections open",
                "service": "db-service",
            },
            {
                "timestamp": (now - timedelta(minutes=38)).isoformat(),
                "event": "Connection pool reached 10/10; new queries began returning HTTP 503",
                "service": "db-service",
            },
            {
                "timestamp": (now - timedelta(minutes=37)).isoformat(),
                "event": "Checkout error rate crossed 5% threshold, opening inc-1001",
                "service": "checkout",
            },
        ],
        recommended_actions=[
            "Terminate idle-in-transaction queries exceeding 10 seconds.",
            "Increase DB_MAX_POOL_SIZE or introduce PgBouncer connection pooling.",
            "Add exponential backoff and circuit breaking in payment before calling db-service.",
        ],
        generated_by="sentinel-mock-generator",
    )

    # --- Incident 2: Bad Deployment Regression ---
    inc2 = Incident(
        id="inc-1002",
        title="Payment 500 error spike immediately following v1.4.0-broken rollout",
        summary=(
            "100% of payment authorization requests began failing with KeyError 'currency_rate' "
            "right after deploying payment v1.4.0-broken."
        ),
        severity="high",
        status="open",
        affected_services=["checkout", "payment"],
        started_at=now - timedelta(hours=3, minutes=15),
        resolved_at=None,
        created_at=now - timedelta(hours=3, minutes=14),
    )

    rc2_1 = RootCause(
        id="rc-1002-1",
        incident_id="inc-1002",
        rank=1,
        title="Broken deployment v1.4.0-broken in payment service",
        service="payment",
        confidence=0.96,
        category="deployment",
        description=(
            "Release v1.4.0-broken introduced a required config lookup for 'currency_rate' "
            "without providing a default value or updating environment variables."
        ),
        evidence=[
            {
                "id": "ev-1002-1",
                "type": "deployment",
                "source_service": "payment",
                "timestamp": (now - timedelta(hours=3, minutes=16)).isoformat(),
                "summary": "Deployment event recorded 60s before error spike",
                "snippet": "deploy payment:v1.3.0 -> payment:v1.4.0-broken (sha=8c3a91d)",
                "metadata": {"previous_version": "v1.3.0", "new_version": "v1.4.0-broken"},
            },
            {
                "id": "ev-1002-2",
                "type": "log",
                "source_service": "payment",
                "timestamp": (now - timedelta(hours=3, minutes=15)).isoformat(),
                "summary": "Unhandled KeyError logged on /pay",
                "snippet": "ERROR [payment] DeploymentRegressionError in v1.4.0-broken: KeyError 'currency_rate'",
                "metadata": {"http_status": 500},
            },
        ],
    )

    rc2_2 = RootCause(
        id="rc-1002-2",
        incident_id="inc-1002",
        rank=2,
        title="Downstream db-service schema mismatch",
        service="db-service",
        confidence=0.18,
        category="database",
        description="Checked db-service health and query latency; no anomalies detected in DB layer.",
        evidence=[
            {
                "id": "ev-1002-3",
                "type": "metric",
                "source_service": "db-service",
                "timestamp": (now - timedelta(hours=3, minutes=14)).isoformat(),
                "summary": "db-service traffic dropped to near zero due to upstream failures",
                "snippet": 'db_queries_total{service="db-service"} = 0 req/s',
                "metadata": {"value": 0},
            }
        ],
    )

    rep2 = Report(
        id="rep-1002",
        incident_id="inc-1002",
        summary=(
            "A faulty deployment (v1.4.0-broken) of the payment service caused immediate "
            "HTTP 500 errors on all checkout attempts."
        ),
        impact="All card payment authorizations failed until rollback.",
        timeline=[
            {
                "timestamp": (now - timedelta(hours=3, minutes=16)).isoformat(),
                "event": "payment rolled out v1.4.0-broken",
                "service": "payment",
            },
            {
                "timestamp": (now - timedelta(hours=3, minutes=15)).isoformat(),
                "event": "payments_processed_total{status='error'} spiked to 100%",
                "service": "payment",
            },
            {
                "timestamp": (now - timedelta(hours=3, minutes=14)).isoformat(),
                "event": "Checkout returned 502 Bad Gateway to end users",
                "service": "checkout",
            },
        ],
        recommended_actions=[
            "Roll back payment service immediately to v1.3.0.",
            "Add startup config validation so missing env keys fail readiness probes before traffic shifts.",
            "Enable canary deployment checks on payments_processed_total error rate.",
        ],
        generated_by="sentinel-mock-generator",
    )

    # --- Incident 3: High Latency Cascade (Resolved) ---
    inc3 = Incident(
        id="inc-1003",
        title="P99 checkout latency exceeded 2.5s due to slow DB queries",
        summary=(
            "End-to-end checkout latency climbed from 65ms to 2,650ms caused by an "
            "unindexed table scan in db-service."
        ),
        severity="medium",
        status="resolved",
        affected_services=["checkout", "payment", "db-service"],
        started_at=now - timedelta(days=1, hours=2),
        resolved_at=now - timedelta(days=1, hours=1, minutes=30),
        created_at=now - timedelta(days=1, hours=1, minutes=58),
    )

    rc3_1 = RootCause(
        id="rc-1003-1",
        incident_id="inc-1003",
        rank=1,
        title="Elevated query execution latency in db-service",
        service="db-service",
        confidence=0.88,
        category="resource",
        description=(
            "db_query_duration_ms P99 jumped by 40x, directly propagating 2.5s of delay "
            "into payment.authorize and checkout.process_order spans."
        ),
        evidence=[
            {
                "id": "ev-1003-1",
                "type": "metric",
                "source_service": "db-service",
                "timestamp": (now - timedelta(days=1, hours=2)).isoformat(),
                "summary": "DB query latency histogram shifted above 2500ms",
                "snippet": "histogram_quantile(0.99, db_query_duration_ms) = 2540.2 ms",
                "metadata": {"baseline_ms": 32.0, "observed_ms": 2540.2},
            },
            {
                "id": "ev-1003-2",
                "type": "trace",
                "source_service": "checkout",
                "timestamp": (now - timedelta(days=1, hours=1, minutes=55)).isoformat(),
                "summary": "95% of checkout span time spent waiting on db-service",
                "snippet": "checkout (2610ms) -> payment (2565ms) -> db-service (2520ms)",
                "metadata": {"trace_id": "9a71c44b2f8d4e1ab1c2d3e4f5061728"},
            },
        ],
    )

    rep3 = Report(
        id="rep-1003",
        incident_id="inc-1003",
        summary=(
            "Checkout P99 latency degraded to 2.6s for 30 minutes due to slow database queries "
            "in db-service."
        ),
        impact="No dropped orders, but 1,240 checkouts experienced >2s delay.",
        timeline=[
            {
                "timestamp": (now - timedelta(days=1, hours=2)).isoformat(),
                "event": "db_query_duration_ms P99 crossed 2,000ms threshold",
                "service": "db-service",
            },
            {
                "timestamp": (now - timedelta(days=1, hours=1, minutes=30)).isoformat(),
                "event": "Query plan stabilized and latency returned to <50ms",
                "service": "db-service",
            },
        ],
        recommended_actions=[
            "Add composite index on ledger(order_id, created_at).",
            "Set statement_timeout=1500ms on db-service transactions.",
        ],
        generated_by="sentinel-mock-generator",
    )

    seed_feedback = Feedback(
        id="fb-1003-1",
        incident_id="inc-1003",
        root_cause_id="rc-1003-1",
        user_id="usr-engineer",
        verdict="correct",
        comment="Confirmed via EXPLAIN ANALYZE on the ledger table.",
    )

    db.add_all([inc1, inc2, inc3, rc1_1, rc1_2, rc2_1, rc2_2, rc3_1, rep1, rep2, rep3, seed_feedback])
    db.commit()
