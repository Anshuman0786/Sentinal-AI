"""Kafka -> PostgreSQL telemetry writer.

Delivery semantics: at-least-once. Offsets are committed only after the
database transaction for a batch commits. A crash between the two causes the
batch to be redelivered, and the idempotent writes in `app.telemetry.storage`
make that redelivery a no-op. Nothing here claims exactly-once.

Failure handling:
  * undecodable or unknown-schema message  -> dead-letter topic, offset advances
  * database unavailable / deadlock        -> keep the batch, back off, retry forever
                                              (partitions paused, no new data pulled)
  * batch rejected by the database         -> retry message-by-message to isolate
                                              the poison message, dead-letter it
"""

import json
import logging
import time
from datetime import UTC, datetime

from confluent_kafka import Consumer, KafkaError, KafkaException, Message, Producer, TopicPartition
from google.protobuf.message import DecodeError
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError

from app.config import settings
from app.db import SessionLocal
from app.ingest.otlp import REQUEST_TYPES
from app.observability import (
    CONSUMER_LAG,
    PROCESSING_DELAY,
    WRITER_BATCH_SECONDS,
    WRITER_DLQ,
    WRITER_FAILURES,
    configure_logging,
)
from app.streaming import topics
from app.telemetry import normalize, storage
from app.telemetry.schema import ensure_partitions
from app.workers.base import Worker

logger = logging.getLogger("sentinel.writer")
_NORMALIZERS = {"traces": normalize.normalize_traces, "metrics": normalize.normalize_metrics, "logs": normalize.normalize_logs}


class PoisonMessage(Exception):
    """The message can never be processed; it belongs in the dead-letter topic."""


def decode_into(batch: normalize.Batch, msg_topic: str, value: bytes, raw_headers) -> int | None:
    """Decode one Kafka message into `batch`. Returns the gateway receive time (ms)."""
    headers = topics.decode_headers(raw_headers)
    if headers.get("schema") != topics.SCHEMA:
        raise PoisonMessage(f"unsupported schema {headers.get('schema')!r}")
    signal = topics.TOPIC_SIGNALS.get(msg_topic)
    try:
        scope = normalize.Scope(headers["org_id"], headers["project_id"], headers["env_id"], int(headers.get("max_series") or 2000))
        received_ms = int(headers["received_ms"])
    except (KeyError, ValueError) as exc:
        raise PoisonMessage(f"missing or invalid header: {exc}") from exc
    received = datetime.fromtimestamp(received_ms / 1000, tz=UTC)
    try:
        if signal == "events":
            normalize.normalize_event(json.loads(value), scope, received, batch)
        elif signal in _NORMALIZERS:
            request = REQUEST_TYPES[signal]()
            request.ParseFromString(value)
            _NORMALIZERS[signal](request, scope, received, batch)
        else:
            raise PoisonMessage(f"unexpected topic {msg_topic}")
    except (DecodeError, json.JSONDecodeError, KeyError, ValueError, TypeError) as exc:
        raise PoisonMessage(f"undecodable payload: {type(exc).__name__}: {exc}") from exc
    return received_ms


def is_transient(exc: Exception) -> bool:
    """Connection loss, failover, deadlock and serialization failures are worth retrying."""
    if isinstance(exc, (OperationalError, InterfaceError)):
        return True
    sqlstate = getattr(getattr(exc, "orig", None), "sqlstate", None) or ""
    return sqlstate.startswith(("08", "40", "53", "57"))


class TelemetryWriter(Worker):
    kind = "telemetry-writer"

    def __init__(self, group_id: str = topics.WRITER_GROUP) -> None:
        super().__init__()
        self.consumer = Consumer(
            topics.client_config(
                **{
                    "group.id": group_id,
                    "client.id": self.name,
                    "enable.auto.commit": False,
                    "auto.offset.reset": "earliest",
                    "max.poll.interval.ms": 600_000,
                    "session.timeout.ms": 30_000,
                    "partition.assignment.strategy": "cooperative-sticky",
                    "fetch.max.bytes": 32 * 1024 * 1024,
                }
            )
        )
        self.dlq = Producer(topics.client_config(**{"acks": "all", "enable.idempotence": True}))
        self.batches = 0
        self._last_maintenance = 0.0

    # ------------------------------------------------------------ lifecycle
    def run(self) -> None:
        configure_logging("telemetry-writer")
        self.install_signal_handlers()
        self.start_metrics_server()
        self.consumer.subscribe([topics.TRACES, topics.METRICS, topics.LOGS, topics.EVENTS])
        logger.info("telemetry writer started", extra={"worker": self.name})
        try:
            while not self.stop_event.is_set():
                self.maintenance()
                messages = self.poll_batch()
                if messages:
                    self.process(messages)
        finally:
            # Leaving the group cleanly lets another instance take the partitions immediately.
            self.dlq.flush(10)
            self.consumer.close()
            self.clear_heartbeat()
            logger.info("telemetry writer stopped", extra={"worker": self.name, "batches": self.batches})

    def poll_batch(self, timeout: float = 1.0) -> list[Message]:
        messages = []
        for msg in self.consumer.consume(num_messages=settings.writer_batch_size, timeout=timeout):
            if msg.error():
                if msg.error().code() != KafkaError._PARTITION_EOF:
                    logger.warning("consumer error", extra={"error": str(msg.error())})
                continue
            messages.append(msg)
        return messages

    def maintenance(self) -> None:
        now = time.monotonic()
        if now - self._last_maintenance < 15:
            return
        self._last_maintenance = now
        lag = self.report_lag()
        self.heartbeat({"lag": lag, "batches": self.batches})
        try:
            with SessionLocal() as db:
                ensure_partitions(db.connection())
                db.commit()
        except DBAPIError as exc:
            logger.warning("partition maintenance failed", extra={"error": str(exc)[:200]})

    def report_lag(self) -> int:
        total = 0
        try:
            assignment = self.consumer.assignment()
            for tp in self.consumer.committed(assignment, timeout=5) if assignment else []:
                _low, high = self.consumer.get_watermark_offsets(tp, timeout=5, cached=False)
                lag = max(0, high - tp.offset) if tp.offset >= 0 else high - _low
                CONSUMER_LAG.labels(tp.topic, tp.partition).set(lag)
                total += lag
        except KafkaException as exc:
            logger.warning("lag check failed", extra={"error": str(exc)})
        return total

    # ----------------------------------------------------------- processing
    def process(self, messages: list[Message]) -> None:
        started = time.perf_counter()
        batch = normalize.Batch()
        good: list[Message] = []
        received_times: list[int] = []
        for msg in messages:
            try:
                received_times.append(decode_into(batch, msg.topic(), msg.value(), msg.headers()))
                good.append(msg)
            except PoisonMessage as exc:
                self.dead_letter(msg, str(exc))

        if len(batch):
            self.persist_with_retry(batch, good)
        # Dead-lettered messages must be durable before their offsets are committed.
        if len(self.dlq) and self.dlq.flush(15):
            raise KafkaException(KafkaError(KafkaError._TIMED_OUT, "dead-letter topic unavailable"))
        self.commit(messages)
        self.batches += 1
        elapsed = time.perf_counter() - started
        WRITER_BATCH_SECONDS.observe(elapsed)
        now_ms = time.time() * 1000
        for received_ms in received_times:
            PROCESSING_DELAY.observe(max(0.0, (now_ms - received_ms) / 1000))
        logger.debug("batch stored", extra={"messages": len(messages), "rows": len(batch), "seconds": round(elapsed, 3)})

    def persist_with_retry(self, batch: normalize.Batch, messages: list[Message]) -> None:
        attempt = 0
        while True:
            try:
                self._persist(batch)
                return
            except DBAPIError as exc:
                attempt += 1
                if is_transient(exc):
                    WRITER_FAILURES.labels("transient").inc()
                    delay = min(30.0, 0.5 * 2 ** min(attempt, 6))
                    logger.warning(
                        "database unavailable; retrying batch", extra={"attempt": attempt, "delay": delay, "error": str(exc)[:200]}
                    )
                    if self.wait_paused(delay):
                        raise  # shutting down: offsets stay uncommitted, the batch is redelivered later
                    continue
                WRITER_FAILURES.labels("rejected").inc()
                logger.error("batch rejected by database; isolating poison message", extra={"error": str(exc)[:300]})
                self.persist_individually(messages)
                return

    def _persist(self, batch: normalize.Batch) -> None:
        with SessionLocal() as db:
            storage.persist(db, batch)
            db.commit()

    def persist_individually(self, messages: list[Message]) -> None:
        for msg in messages:
            single = normalize.Batch()
            try:
                decode_into(single, msg.topic(), msg.value(), msg.headers())
                if len(single):
                    self._persist(single)
            except DBAPIError as exc:
                if is_transient(exc):
                    raise
                self.dead_letter(msg, f"rejected by database: {str(exc)[:200]}")
            except PoisonMessage as exc:
                self.dead_letter(msg, str(exc))

    def wait_paused(self, seconds: float) -> bool:
        """Sleep while keeping group membership alive without fetching new data. Returns True on shutdown."""
        assignment = self.consumer.assignment()
        self.consumer.pause(assignment)
        try:
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                if self.stop_event.wait(0.5):
                    return True
                self.consumer.poll(0)
        finally:
            self.consumer.resume(assignment)
        return False

    def commit(self, messages: list[Message]) -> None:
        offsets: dict[tuple[str, int], int] = {}
        for msg in messages:
            key = (msg.topic(), msg.partition())
            offsets[key] = max(offsets.get(key, -1), msg.offset() + 1)
        try:
            self.consumer.commit(offsets=[TopicPartition(t, p, o) for (t, p), o in offsets.items()], asynchronous=False)
        except KafkaException as exc:
            # E.g. partitions were reassigned mid-batch. The rows are stored; the new owner
            # re-reads them and the idempotent writes absorb the duplicate.
            logger.warning("offset commit failed; batch may be redelivered", extra={"error": str(exc)})

    def dead_letter(self, msg: Message, reason: str) -> None:
        WRITER_DLQ.labels(reason.split(":")[0][:40]).inc()
        headers = (msg.headers() or []) + topics.encode_headers(
            dlq_reason=reason[:500], dlq_topic=msg.topic(), dlq_partition=msg.partition(), dlq_offset=msg.offset()
        )
        self.dlq.produce(topics.DLQ, value=msg.value(), key=msg.key(), headers=headers)
        self.dlq.poll(0)
        logger.error(
            "message dead-lettered",
            extra={"reason": reason[:300], "topic": msg.topic(), "partition": msg.partition(), "offset": msg.offset()},
        )


def main() -> None:
    TelemetryWriter().run()


if __name__ == "__main__":
    main()
