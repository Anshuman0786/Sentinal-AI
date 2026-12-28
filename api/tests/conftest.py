"""Test fixtures. Tests run against a real PostgreSQL database (`sentinel_test`)
because the schema relies on partitioning, pgvector and full-text search."""

import os
import uuid

os.environ["SENTINEL_ENV"] = "test"
_base = os.environ.get("TEST_DATABASE_URL", "postgresql+psycopg://sentinel:sentinel_dev_password@localhost:5432/sentinel_test")
os.environ["DATABASE_URL"] = _base
os.environ["REDIS_URL"] = os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15")
os.environ.setdefault("KAFKA_BOOTSTRAP_SERVERS", "localhost:9092")
os.environ["SMTP_HOST"] = ""
os.environ["EMBEDDING_PROVIDER"] = "hash"
os.environ["LLM_PROVIDER"] = "none"
os.environ["AGG_BUCKET_SECONDS"] = "60"
os.environ["MODEL_DIR"] = "/tmp/sentinel-test-models"
os.environ["WEBHOOK_ALLOW_PRIVATE_NETWORKS"] = "false"

import pytest  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

from alembic import command  # noqa: E402


def _ensure_database() -> None:
    admin_url, name = _base.rsplit("/", 1)
    engine = create_engine(admin_url + "/postgres", isolation_level="AUTOCOMMIT")
    with engine.connect() as conn:
        if not conn.execute(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": name}).scalar():
            conn.execute(text(f'CREATE DATABASE "{name}"'))
    engine.dispose()


@pytest.fixture(scope="session", autouse=True)
def _schema():
    _ensure_database()
    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(os.path.dirname(__file__), "..", "alembic"))
    command.upgrade(cfg, "head")
    yield


@pytest.fixture(autouse=True)
def _clean(_schema):
    """Each test starts from empty tables and empty Redis test database."""
    from app.cache import get_redis, rate_limiter
    from app.db import engine

    with engine.begin() as conn:
        tables = conn.execute(
            text("SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'alembic_version' AND tablename !~ '_(p[0-9]{8}|default)$'")
        ).scalars().all()
        conn.execute(text("TRUNCATE " + ", ".join(f'"{t}"' for t in tables) + " RESTART IDENTITY CASCADE"))
    get_redis().flushdb()
    rate_limiter._local.clear()
    yield


@pytest.fixture
def db():
    from app.db import SessionLocal

    with SessionLocal() as session:
        yield session


@pytest.fixture
def client():
    from app.main import app

    with TestClient(app) as c:
        yield c


class Account:
    """A registered user with a bearer token and their first organization."""

    def __init__(self, client: TestClient, email: str | None = None, org_name: str = "Acme"):
        self.client = client
        self.email = email or f"user-{uuid.uuid4().hex[:8]}@example.com"
        self.password = "correct-horse-battery"
        r = client.post("/api/v1/auth/register", json={
            "email": self.email, "password": self.password, "full_name": "Test User",
            "organization_name": org_name, "issue_token": True,
        })
        assert r.status_code == 201, r.text
        body = r.json()
        self.token = body["token"]
        self.user_id = body["user"]["id"]
        self.org_id = body["memberships"][0]["org_id"] if body["memberships"] else None
        self.headers = {"Authorization": f"Bearer {self.token}"}

    def get(self, path, **kw):
        return self.client.get(f"/api/v1{path}", headers=self.headers, **kw)

    def post(self, path, json=None, **kw):
        return self.client.post(f"/api/v1{path}", headers=self.headers, json=json, **kw)

    def patch(self, path, json=None, **kw):
        return self.client.patch(f"/api/v1{path}", headers=self.headers, json=json, **kw)

    def delete(self, path, **kw):
        return self.client.delete(f"/api/v1{path}", headers=self.headers, **kw)

    def project(self, name="Shop API"):
        r = self.post(f"/orgs/{self.org_id}/projects", {"name": name})
        assert r.status_code == 201, r.text
        return r.json()

    def ingest_key(self, project, env_name="production"):
        env = next(e for e in project["environments"] if e["name"] == env_name)
        r = self.post(f"/orgs/{self.org_id}/projects/{project['id']}/keys", {"name": "test", "env_id": env["id"]})
        assert r.status_code == 201, r.text
        return r.json()["key"], env["id"]


@pytest.fixture
def account(client):
    return Account(client)


@pytest.fixture
def make_account(client):
    return lambda **kw: Account(client, **kw)


# ------------------------------------------------------------------ Kafka
os.environ["KAFKA_TOPIC_PREFIX"] = "sentineltest"
os.environ["INGEST_GRPC_PORT"] = "24317"


@pytest.fixture(scope="session")
def kafka_topics():
    """Create isolated test topics; skip Kafka tests when no broker is reachable."""
    from confluent_kafka.admin import AdminClient, NewTopic

    from app.streaming import topics

    admin = AdminClient(topics.client_config(**{"socket.timeout.ms": 3000}))
    try:
        existing = set(admin.list_topics(timeout=5).topics)
    except Exception:  # noqa: BLE001
        pytest.skip("Kafka broker not available")
    wanted = [topics.TRACES, topics.METRICS, topics.LOGS, topics.EVENTS, topics.DLQ]
    missing = [NewTopic(t, num_partitions=2, replication_factor=1) for t in wanted if t not in existing]
    for future in (admin.create_topics(missing) if missing else {}).values():
        future.result(timeout=15)
    return topics


@pytest.fixture
def ingest_client(kafka_topics):
    from app.ingest.server import app as ingest_app

    with TestClient(ingest_app) as c:
        yield c


@pytest.fixture
def writer(kafka_topics):
    """A telemetry writer on a fresh consumer group positioned at the end of every topic."""
    from confluent_kafka import TopicPartition

    from app.workers.telemetry_writer import TelemetryWriter

    w = TelemetryWriter(group_id=f"test-{uuid.uuid4().hex[:8]}")
    names = [kafka_topics.TRACES, kafka_topics.METRICS, kafka_topics.LOGS, kafka_topics.EVENTS]
    parts = []
    for name in names:
        for p in w.consumer.list_topics(name, timeout=5).topics[name].partitions:
            _low, high = w.consumer.get_watermark_offsets(TopicPartition(name, p), timeout=5)
            parts.append(TopicPartition(name, p, high))
    w.consumer.assign(parts)
    w.test_partitions = parts
    yield w
    w.consumer.close()


def drain(writer, *, max_polls: int = 20) -> int:
    """Run the writer until the topics are quiet. Returns the number of messages processed."""
    total, idle = 0, 0
    for _ in range(max_polls):
        messages = writer.poll_batch(timeout=0.5)
        if messages:
            writer.process(messages)
            total += len(messages)
            idle = 0
        else:
            idle += 1
            if idle >= 2 and total:
                break
    return total
