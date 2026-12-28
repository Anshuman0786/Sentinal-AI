"""Shared worker plumbing: signal handling, heartbeats and metrics exposure."""

import logging
import os
import signal
import socket
import threading

from prometheus_client import start_http_server
from sqlalchemy.dialects.postgresql import insert

from app.config import settings
from app.db import SessionLocal
from app.models import WorkerHeartbeat, utcnow

logger = logging.getLogger(__name__)


class Worker:
    kind = "worker"

    def __init__(self) -> None:
        self.name = f"{self.kind}@{socket.gethostname()}:{os.getpid()}"
        self.stop_event = threading.Event()

    def install_signal_handlers(self) -> None:
        def handle(signum, _frame) -> None:
            logger.info("shutdown requested", extra={"signal": signal.Signals(signum).name, "worker": self.name})
            self.stop_event.set()

        signal.signal(signal.SIGTERM, handle)
        signal.signal(signal.SIGINT, handle)

    def start_metrics_server(self) -> None:
        if settings.metrics_port:
            start_http_server(settings.metrics_port)

    def heartbeat(self, info: dict | None = None) -> None:
        """Best-effort liveness record; a database outage must not crash the worker."""
        try:
            with SessionLocal() as db:
                stmt = insert(WorkerHeartbeat).values(name=self.name, kind=self.kind, info=info or {}, last_beat_at=utcnow())
                db.execute(
                    stmt.on_conflict_do_update(
                        index_elements=["name"], set_={"info": stmt.excluded.info, "last_beat_at": stmt.excluded.last_beat_at}
                    )
                )
                db.commit()
        except Exception as exc:  # noqa: BLE001
            logger.warning("heartbeat failed", extra={"error": str(exc)[:200]})

    def clear_heartbeat(self) -> None:
        """Called on clean shutdown so a replaced instance is not reported as unresponsive."""
        try:
            with SessionLocal() as db:
                db.query(WorkerHeartbeat).filter(WorkerHeartbeat.name == self.name).delete()
                db.commit()
        except Exception as exc:  # noqa: BLE001
            logger.warning("could not clear heartbeat", extra={"error": str(exc)[:200]})
