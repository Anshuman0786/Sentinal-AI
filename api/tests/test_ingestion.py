"""Gateway -> Kafka -> writer -> PostgreSQL, including replay and failure handling."""

import gzip
import json

import pytest
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import ExportMetricsServiceRequest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from sqlalchemy import func, select

from app.models import EnvironmentState, LogSignature, MetricSeries, OperationalEvent, Service
from app.telemetry import factory
from app.telemetry.tables import logs, metric_points, spans
from tests.conftest import drain

pytestmark = pytest.mark.kafka
PROTO = {"Content-Type": "application/x-protobuf"}


def _auth(key):
    return {"Authorization": f"Bearer {key}", **PROTO}


def _trace_request(n=3, *, error=False):
    req = ExportTraceServiceRequest()
    for i in range(n):
        trace_id, root = factory.add_span(req, "checkout", "POST /checkout", http_status=500 if error else 200, error=error, version="1.0.0")
        factory.add_span(req, "payment", "POST /pay", trace_id=trace_id, parent_span_id=root, attributes={"order.id": f"ord-{i}"})
    return req


def _count(db, table, env_id):
    return db.scalar(select(func.count()).select_from(table).where(table.c.env_id == env_id))


def test_requires_valid_key(ingest_client, account):
    body = _trace_request().SerializeToString()
    assert ingest_client.post("/v1/traces", content=body, headers=PROTO).status_code == 401
    assert ingest_client.post("/v1/traces", content=body, headers=_auth("snt_" + "x" * 40)).status_code == 401
    assert ingest_client.post("/v1/traces", content=body, headers=_auth("not-a-key")).status_code == 401


def test_traces_logs_metrics_are_stored_under_the_keys_scope(ingest_client, writer, account, db):
    project = account.project()
    key, env_id = account.ingest_key(project)

    logs_req = ExportLogsServiceRequest()
    factory.add_log(logs_req, "payment", "PoolExhaustedError: timeout waiting for connection (active=10/10, order_id=ord-77)", severity_number=17)
    factory.add_log(logs_req, "payment", "payment authorized for order_id=ord-78")
    metrics_req = ExportMetricsServiceRequest()
    factory.add_gauge(metrics_req, "db-service", "db_pool_active_connections", 9, attributes={"pool": "primary"})

    assert ingest_client.post("/v1/traces", content=_trace_request().SerializeToString(), headers=_auth(key)).status_code == 200
    assert ingest_client.post("/v1/logs", content=logs_req.SerializeToString(), headers=_auth(key)).status_code == 200
    assert ingest_client.post("/v1/metrics", content=metrics_req.SerializeToString(), headers={"X-Sentinel-Key": key, **PROTO}).status_code == 200
    assert drain(writer) == 3

    assert _count(db, spans, env_id) == 6 and _count(db, logs, env_id) == 2 and _count(db, metric_points, env_id) == 1
    row = db.execute(select(spans).where(spans.c.env_id == env_id, spans.c.service == "payment").limit(1)).mappings().one()
    assert str(row["org_id"]) == account.org_id and str(row["project_id"]) == project["id"] and row["parent_span_id"]
    assert {s.name for s in db.scalars(select(Service).where(Service.env_id == env_id))} == {"checkout", "payment", "db-service"}
    assert db.scalar(select(MetricSeries.name).where(MetricSeries.env_id == env_id)) == "db_pool_active_connections"
    sig = db.scalar(select(LogSignature).where(LogSignature.env_id == env_id))
    assert sig.severity == "ERROR" and "ord-77" not in sig.template and "<" in sig.template
    state = db.get(EnvironmentState, env_id)
    assert state.first_event_at and state.last_event_at >= state.first_event_at
    onboarding = account.get(f"/orgs/{account.org_id}/projects/{project['id']}/onboarding").json()
    assert next(e for e in onboarding["environments"] if e["id"] == env_id)["connected"] is True


def test_json_and_gzip_encodings_are_accepted(ingest_client, writer, account, db):
    key, env_id = account.ingest_key(account.project())
    payload = {"resourceSpans": [{"resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "web"}}]},
               "scopeSpans": [{"spans": [{"traceId": "5b8efff798038103d269b633813fc60c", "spanId": "eee19b7ec3c1b174", "name": "GET /", "kind": 2,
                                          "startTimeUnixNano": str(factory.now_ns()), "endTimeUnixNano": str(factory.now_ns() + 5_000_000)}]}]}]}
    r = ingest_client.post("/v1/traces", content=gzip.compress(json.dumps(payload).encode()),
                           headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", "Content-Encoding": "gzip"})
    assert r.status_code == 200 and r.json() == {}
    drain(writer)
    row = db.execute(select(spans.c.trace_id, spans.c.span_id).where(spans.c.env_id == env_id)).one()
    assert row == ("5b8efff798038103d269b633813fc60c", "eee19b7ec3c1b174")


def test_malformed_and_oversized_payloads_are_rejected(ingest_client, account):
    key, _ = account.ingest_key(account.project())
    assert ingest_client.post("/v1/traces", content=b"\xff\xfe not protobuf", headers=_auth(key)).status_code == 400
    assert ingest_client.post("/v1/logs", content=b"{not json", headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"}).status_code == 400
    assert ingest_client.post("/v1/traces", content=b"x", headers={"Authorization": f"Bearer {key}", "Content-Type": "text/plain"}).status_code == 415
    assert ingest_client.post("/v1/traces", content=b"0" * (4 * 1024 * 1024 + 1), headers=_auth(key)).status_code == 413
    bomb = gzip.compress(b"\0" * (17 * 1024 * 1024))
    assert ingest_client.post("/v1/traces", content=bomb, headers={**_auth(key), "Content-Encoding": "gzip"}).status_code == 413


def test_revoked_key_stops_working(ingest_client, account):
    project = account.project()
    key, _ = account.ingest_key(project)
    body = _trace_request().SerializeToString()
    assert ingest_client.post("/v1/traces", content=body, headers=_auth(key)).status_code == 200
    key_id = account.get(f"/orgs/{account.org_id}/projects/{project['id']}/keys").json()[0]["id"]
    assert account.delete(f"/orgs/{account.org_id}/projects/{project['id']}/keys/{key_id}").status_code == 204
    from app.ingest import server

    server.gateway.auth._local.clear()  # the in-process cache would otherwise hold the key for LOCAL_TTL seconds
    assert ingest_client.post("/v1/traces", content=body, headers=_auth(key)).status_code == 401


def test_replaying_messages_does_not_duplicate_rows(ingest_client, writer, account, db):
    """At-least-once delivery: the same Kafka messages processed twice store one copy."""
    key, env_id = account.ingest_key(account.project())
    logs_req = ExportLogsServiceRequest()
    factory.add_log(logs_req, "api", "request failed with status 500", severity_number=17)
    metrics_req = ExportMetricsServiceRequest()
    factory.add_gauge(metrics_req, "api", "queue_depth", 12)
    ingest_client.post("/v1/traces", content=_trace_request(4).SerializeToString(), headers=_auth(key))
    ingest_client.post("/v1/logs", content=logs_req.SerializeToString(), headers=_auth(key))
    ingest_client.post("/v1/metrics", content=metrics_req.SerializeToString(), headers=_auth(key))
    assert drain(writer) == 3
    before = (_count(db, spans, env_id), _count(db, logs, env_id), _count(db, metric_points, env_id))
    assert before == (8, 1, 1)

    writer.consumer.assign(writer.test_partitions)  # rewind to the offsets from before this test
    assert drain(writer) == 3, "the same three messages are redelivered"
    db.expire_all()
    assert (_count(db, spans, env_id), _count(db, logs, env_id), _count(db, metric_points, env_id)) == before
    assert db.scalar(select(func.count()).select_from(Service).where(Service.env_id == env_id)) == 3


def test_poison_message_goes_to_dlq_and_does_not_block_the_batch(ingest_client, writer, account, db, kafka_topics):
    from confluent_kafka import Consumer, Producer, TopicPartition

    key, env_id = account.ingest_key(account.project())
    dlq = Consumer(kafka_topics.client_config(**{"group.id": "dlq-test", "enable.auto.commit": False}))
    dlq.assign([
        TopicPartition(kafka_topics.DLQ, p, dlq.get_watermark_offsets(TopicPartition(kafka_topics.DLQ, p), timeout=5)[1])
        for p in dlq.list_topics(kafka_topics.DLQ, timeout=5).topics[kafka_topics.DLQ].partitions
    ])

    producer = Producer(kafka_topics.client_config())
    good_headers = kafka_topics.encode_headers(schema=kafka_topics.SCHEMA, signal="traces", org_id=account.org_id, project_id="x", env_id=env_id, received_ms=1)
    producer.produce(kafka_topics.TRACES, value=b"\x00garbage\xff", headers=good_headers)  # undecodable payload
    producer.produce(kafka_topics.TRACES, value=b"", headers=[("schema", b"sentinel.otlp/99")])  # unknown schema
    producer.flush(5)
    ingest_client.post("/v1/traces", content=_trace_request(1).SerializeToString(), headers=_auth(key))

    assert drain(writer) == 3
    assert _count(db, spans, env_id) == 2, "valid message in the same batch is still stored"
    reasons = []
    for _ in range(20):
        msg = dlq.poll(0.5)
        if msg is not None and not msg.error():  # an empty-value Message is falsy
            reasons.append(kafka_topics.decode_headers(msg.headers())["dlq_reason"])
        if len(reasons) == 2:
            break
    dlq.close()
    assert len(reasons) == 2 and any("schema" in r for r in reasons) and any("undecodable" in r for r in reasons)


def test_database_outage_is_retried_without_losing_the_batch(ingest_client, writer, account, db, monkeypatch):
    """A temporary database failure must not dead-letter or drop telemetry."""
    from sqlalchemy.exc import OperationalError

    from app.telemetry import storage

    key, env_id = account.ingest_key(account.project())
    ingest_client.post("/v1/traces", content=_trace_request(2).SerializeToString(), headers=_auth(key))
    real, calls = storage.persist, {"n": 0}

    def flaky(session, batch):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise OperationalError("INSERT", {}, Exception("connection refused"))
        return real(session, batch)

    monkeypatch.setattr(storage, "persist", flaky)
    monkeypatch.setattr(writer, "wait_paused", lambda seconds: False)
    assert drain(writer) == 1
    assert calls["n"] == 3 and _count(db, spans, env_id) == 4


def test_worker_crash_before_commit_redelivers_without_duplicates(ingest_client, kafka_topics, account, db):
    """Crash after the database commit but before the offset commit, then restart."""
    from confluent_kafka import TopicPartition

    from app.workers.telemetry_writer import TelemetryWriter

    key, env_id = account.ingest_key(account.project())
    group = "crash-test-" + env_id[:8]
    first = TelemetryWriter(group_id=group)
    parts = []
    for name in (kafka_topics.TRACES,):
        for p in first.consumer.list_topics(name, timeout=5).topics[name].partitions:
            parts.append(TopicPartition(name, p, first.consumer.get_watermark_offsets(TopicPartition(name, p), timeout=5)[1]))
    first.consumer.assign(parts)
    first.consumer.commit(offsets=parts, asynchronous=False)  # the group's starting position
    ingest_client.post("/v1/traces", content=_trace_request(5).SerializeToString(), headers=_auth(key))

    first.commit = lambda messages: (_ for _ in ()).throw(SystemExit("crash before offset commit"))
    with pytest.raises(SystemExit):
        drain(first)
    first.consumer.close()
    assert _count(db, spans, env_id) == 10, "rows were committed before the crash"

    second = TelemetryWriter(group_id=group)
    second.consumer.assign([TopicPartition(tp.topic, tp.partition) for tp in parts])  # resume from committed offsets
    assert drain(second) == 1, "the uncommitted message is redelivered to the restarted worker"
    second.consumer.close()
    db.expire_all()
    assert _count(db, spans, env_id) == 10


def test_deployment_events_and_version_change_detection(ingest_client, writer, account, db):
    key, env_id = account.ingest_key(account.project())
    event = {"kind": "deployment", "service": "payment", "version": "2.0.0", "description": "release 2.0.0", "idempotency_key": "deploy-42"}
    for _ in range(2):  # reported twice by a retrying CI job
        assert ingest_client.post("/v1/events", json=event, headers={"Authorization": f"Bearer {key}"}).status_code == 202
    assert ingest_client.post("/v1/events", json={"kind": "nonsense"}, headers={"Authorization": f"Bearer {key}"}).status_code == 400
    for version in ("1.0.0", "1.1.0"):
        req = ExportTraceServiceRequest()
        factory.add_span(req, "checkout", "GET /", version=version)
        ingest_client.post("/v1/traces", content=req.SerializeToString(), headers=_auth(key))
        drain(writer)
    events = db.scalars(select(OperationalEvent).where(OperationalEvent.env_id == env_id).order_by(OperationalEvent.source)).all()
    assert [(e.source, e.service, e.version) for e in events] == [("api", "payment", "2.0.0"), ("detected", "checkout", "1.1.0")]


def test_sensitive_values_are_redacted_before_storage(ingest_client, writer, account, db):
    key, env_id = account.ingest_key(account.project())
    req = ExportLogsServiceRequest()
    factory.add_log(req, "auth", "login failed for jane.doe@example.com password=hunter2secret card 4111 1111 1111 1111",
                    severity_number=17, attributes={"http.request.header.authorization": "Bearer abc.def.ghi", "user.note": "token=sk_live_abcdefghijklmnop1234"})
    ingest_client.post("/v1/logs", content=req.SerializeToString(), headers=_auth(key))
    drain(writer)
    row = db.execute(select(logs.c.body, logs.c.attributes).where(logs.c.env_id == env_id)).one()
    stored = row.body + json.dumps(row.attributes)
    for secret in ("jane.doe@example.com", "hunter2secret", "4111 1111 1111 1111", "abc.def.ghi", "sk_live_abcdefghijklmnop1234"):
        assert secret not in stored
    assert "[EMAIL]" in row.body and "[CARD]" in row.body and row.attributes["http.request.header.authorization"] == "[REDACTED]"


def test_series_cardinality_limit(ingest_client, writer, account, db, monkeypatch):
    from app.models import Subscription

    sub = db.get(Subscription, account.org_id)
    sub.overrides = {"max_series_per_env": 5}
    db.commit()
    key, env_id = account.ingest_key(account.project())
    req = ExportMetricsServiceRequest()
    for i in range(20):
        factory.add_gauge(req, "api", "requests_by_user", 1.0, attributes={"user_id": f"u{i}"})
    ingest_client.post("/v1/metrics", content=req.SerializeToString(), headers=_auth(key))
    drain(writer)
    assert db.scalar(select(func.count()).select_from(MetricSeries).where(MetricSeries.env_id == env_id)) == 5
    assert _count(db, metric_points, env_id) == 5


def test_monthly_quota_is_enforced_at_the_gateway(ingest_client, account, db):
    from app.models import Subscription

    sub = db.get(Subscription, account.org_id)
    sub.overrides = {"monthly_events": 6}
    db.commit()
    key, _ = account.ingest_key(account.project())
    body = _trace_request(2).SerializeToString()  # 4 spans per request
    assert ingest_client.post("/v1/traces", content=body, headers=_auth(key)).status_code == 200
    assert ingest_client.post("/v1/traces", content=body, headers=_auth(key)).status_code == 200  # 8 >= 6 only after this
    blocked = ingest_client.post("/v1/traces", content=body, headers=_auth(key))
    assert blocked.status_code == 429 and "quota" in blocked.json()["message"].lower()


def test_grpc_export_is_authenticated_and_stored(ingest_client, writer, account, db):
    """OTLP/gRPC goes through the same key check and Kafka path as OTLP/HTTP."""
    import grpc
    from opentelemetry.proto.collector.trace.v1.trace_service_pb2_grpc import TraceServiceStub

    key, env_id = account.ingest_key(account.project())
    with grpc.insecure_channel("127.0.0.1:24317") as channel:
        stub = TraceServiceStub(channel)
        for metadata in ((), (("x-sentinel-key", "snt_" + "x" * 40),)):
            with pytest.raises(grpc.RpcError) as denied:
                stub.Export(_trace_request(1), metadata=metadata, timeout=10)
            assert denied.value.code() == grpc.StatusCode.UNAUTHENTICATED
        stub.Export(_trace_request(2), metadata=(("x-sentinel-key", key),), timeout=10)
        stub.Export(_trace_request(1), metadata=(("authorization", f"Bearer {key}"),), timeout=10, compression=grpc.Compression.Gzip)
    assert drain(writer) == 2
    assert _count(db, spans, env_id) == 6
