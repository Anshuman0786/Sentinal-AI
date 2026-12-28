"""Kafka producer wrapper used by the ingestion gateway.

The gateway answers a client only after the broker acknowledged the message
(acks=all), so an accepted request is durable in Kafka. The local queue is
bounded: when it is full the gateway returns 503 instead of buffering without
limit, which pushes backpressure to OTLP clients (they retry with backoff).
"""

import asyncio
import logging
import threading

from confluent_kafka import KafkaError, KafkaException, Producer

from app.observability import PRODUCER_QUEUE
from app.streaming.topics import client_config

logger = logging.getLogger(__name__)


class Backpressure(Exception):
    """The producer queue is full or the broker did not acknowledge in time."""


class AckProducer:
    def __init__(self, *, queue_limit: int = 20_000, ack_timeout: float = 8.0) -> None:
        self._ack_timeout = ack_timeout
        self._producer = Producer(
            client_config(
                **{
                    "client.id": "sentinel-ingest",
                    "acks": "all",
                    "enable.idempotence": True,
                    "linger.ms": 10,
                    "compression.type": "lz4",
                    "queue.buffering.max.messages": queue_limit,
                    "queue.buffering.max.kbytes": 262_144,
                    "message.max.bytes": 6_000_000,
                    "message.timeout.ms": int(ack_timeout * 1000),
                }
            )
        )
        self._running = True
        self._thread = threading.Thread(target=self._poll_loop, name="kafka-poll", daemon=True)
        self._thread.start()

    def _poll_loop(self) -> None:
        while self._running:
            self._producer.poll(0.1)
            PRODUCER_QUEUE.set(len(self._producer))

    async def send(self, topic: str, key: str, value: bytes, headers: list[tuple[str, bytes]]) -> None:
        """Produce one message and wait for the broker acknowledgement."""
        loop = asyncio.get_running_loop()
        future: asyncio.Future[None] = loop.create_future()

        def on_delivery(err: KafkaError | None, _msg) -> None:
            def resolve() -> None:
                if future.done():
                    return
                if err is None:
                    future.set_result(None)
                else:
                    future.set_exception(Backpressure(str(err)))

            loop.call_soon_threadsafe(resolve)

        try:
            self._producer.produce(topic, value=value, key=key.encode(), headers=headers, on_delivery=on_delivery)
        except BufferError as exc:
            raise Backpressure("producer queue full") from exc
        except KafkaException as exc:
            raise Backpressure(str(exc)) from exc
        try:
            await asyncio.wait_for(future, timeout=self._ack_timeout + 1)
        except TimeoutError as exc:
            raise Backpressure("broker acknowledgement timed out") from exc

    def healthy(self) -> bool:
        try:
            self._producer.list_topics(timeout=2.0)
            return True
        except KafkaException:
            return False

    def close(self) -> None:
        self._running = False
        self._thread.join(timeout=2)
        remaining = self._producer.flush(10)
        if remaining:
            logger.warning("producer closed with undelivered messages", extra={"count": remaining})
