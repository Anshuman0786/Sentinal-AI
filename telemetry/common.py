"""Shared plumbing for the demo services: telemetry wiring, runtime gauges and fault toggles.

Fault injection exists only in these demo services. Every `/fault` route
returns 403 unless DEMO_FAULTS_ENABLED is "true".
"""

import asyncio
import os
import random
import resource
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from opentelemetry.metrics import CallbackOptions, Observation

from otel_setup import SERVICE_VERSION, setup_telemetry

FAULTS_ENABLED = os.getenv("DEMO_FAULTS_ENABLED", "true").strip().lower() == "true"
MAX_LATENCY_MS = 10_000
_PAGE_SIZE = os.sysconf("SC_PAGE_SIZE")

BeforeSend = Callable[[httpx.Request], Awaitable[None]]


def require_faults_enabled() -> None:
    """Dependency guarding every fault route."""
    if not FAULTS_ENABLED:
        raise HTTPException(
            status_code=403,
            detail="Fault injection is disabled (DEMO_FAULTS_ENABLED is not 'true')",
        )


def memory_usage_mb() -> float:
    """Resident set size of this process in MB."""
    try:
        with open("/proc/self/statm", encoding="ascii") as statm:
            return int(statm.read().split()[1]) * _PAGE_SIZE / 1_048_576
    except OSError:
        # No procfs: fall back to the peak RSS (kilobytes on Linux).
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


class _CpuSampler:
    """CPU time used since the previous observation, as a share of one core."""

    def __init__(self) -> None:
        self._last_cpu = self._cpu_seconds()
        self._last_wall = time.monotonic()

    @staticmethod
    def _cpu_seconds() -> float:
        times = os.times()
        return times.user + times.system

    def sample(self) -> float:
        cpu, wall = self._cpu_seconds(), time.monotonic()
        elapsed = wall - self._last_wall
        used = cpu - self._last_cpu
        self._last_cpu, self._last_wall = cpu, wall
        return min(1.0, max(0.0, used / elapsed)) if elapsed > 0 else 0.0


class _FaultInjectingTransport(httpx.AsyncBaseTransport):
    """Runs a hook before each outgoing request so a service can break its own calls.

    The hook raises or sleeps inside the instrumented client, so the failure
    still shows up as an errored CLIENT span, exactly like a real network fault.
    """

    def __init__(self, before_send: BeforeSend | None) -> None:
        # Demo services talk plain HTTP to each other; skipping CA loading keeps
        # a per-call transport cheap.
        self._inner = httpx.AsyncHTTPTransport(verify=False)
        self._before_send = before_send

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if self._before_send is not None:
            await self._before_send(request)
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


class DemoService:
    """A FastAPI demo service with telemetry, request metrics and the common fault toggles.

    `extra_faults` declares service-specific fault state with its healthy
    defaults; `/fault/reset` restores every value and runs the reset hooks.
    """

    def __init__(
        self, title: str, default_name: str, *, instrument_httpx: bool = False, **extra_faults: Any
    ) -> None:
        self.name = os.getenv("SERVICE_NAME", default_name)
        self.version = SERVICE_VERSION
        self.app = FastAPI(title=title, version=self.version)
        self.tracer, self.meter, self.logger = setup_telemetry(
            self.app, self.name, instrument_httpx=instrument_httpx
        )
        self._defaults: dict[str, Any] = {"latency_ms": 0, "error_ratio": 0.0, **extra_faults}
        self.faults: dict[str, Any] = dict(self._defaults)
        self._reset_hooks: list[Callable[[], None]] = []

        self._requests = self.meter.create_counter(
            "http_server_requests_total", description="Handled requests by route and status"
        )
        self._duration = self.meter.create_histogram(
            "http_server_request_duration_ms", unit="ms", description="Request duration"
        )
        cpu = _CpuSampler()
        self.gauge("process_cpu_utilization", cpu.sample, "CPU used, as a share of one core (0..1)")
        self.gauge("process_memory_usage_mb", memory_usage_mb, "Resident memory in MB")

        self.app.middleware("http")(self._record_request)
        self._register_common_routes()

    # ------------------------------------------------------------- metrics
    def gauge(self, name: str, read: Callable[[], float], description: str) -> None:
        """Register an observable gauge that reports `read()` on every export."""

        def callback(_options: CallbackOptions) -> list[Observation]:
            return [Observation(read())]

        self.meter.create_observable_gauge(name, callbacks=[callback], description=description)

    async def _record_request(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        path = request.url.path
        if path == "/health" or path.startswith("/fault"):
            return await call_next(request)
        start = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            attributes = {"http.route": path, "http.response.status_code": status}
            self._requests.add(1, attributes)
            self._duration.record((time.perf_counter() - start) * 1000.0, attributes)

    # -------------------------------------------------------------- faults
    def fault(self, path: str) -> Callable:
        """Decorator registering `POST /fault/<path>` behind the demo-only guard."""
        return self.app.post(f"/fault/{path}", dependencies=[Depends(require_faults_enabled)])

    def set_fault(self, **values: Any) -> dict[str, Any]:
        """Update fault state, log the change and return the new state."""
        self.faults.update(values)
        self.logger.warning("Fault toggle on %s: %s", self.name, values)
        return self.fault_state()

    def fault_state(self) -> dict[str, Any]:
        return {"service": self.name, "faults": dict(self.faults)}

    def on_reset(self, hook: Callable[[], None]) -> None:
        """Run `hook` whenever faults are reset (to release held resources)."""
        self._reset_hooks.append(hook)

    async def apply_common_faults(self, order_id: str) -> None:
        """Apply the latency and HTTP 500 faults that every service supports."""
        if self.faults["latency_ms"] > 0:
            await asyncio.sleep(self.faults["latency_ms"] / 1000.0)
        if random.random() < self.faults["error_ratio"]:
            self.logger.error(
                "InternalServerError: unhandled exception in %s request handler (order_id=%s)",
                self.name,
                order_id,
            )
            raise HTTPException(status_code=500, detail="Internal server error")

    def _register_common_routes(self) -> None:
        guard = [Depends(require_faults_enabled)]

        @self.app.get("/health")
        async def health() -> dict[str, str]:
            return {"status": "ok", "service": self.name, "version": self.version}

        @self.app.get("/fault", dependencies=guard)
        async def get_faults() -> dict[str, Any]:
            return self.fault_state()

        @self.fault("latency")
        async def set_latency(latency_ms: int = Query(2000, ge=0, le=MAX_LATENCY_MS)) -> dict[str, Any]:
            return self.set_fault(latency_ms=latency_ms)

        @self.fault("errors")
        async def set_errors(ratio: float = Query(0.5, ge=0.0, le=1.0)) -> dict[str, Any]:
            return self.set_fault(error_ratio=ratio)

        @self.fault("reset")
        async def reset() -> dict[str, Any]:
            self.faults = dict(self._defaults)
            for hook in self._reset_hooks:
                hook()
            self.logger.info("All faults reset on %s", self.name)
            return self.fault_state()

    # ------------------------------------------------------ outgoing calls
    async def call(
        self,
        dependency: str,
        url: str,
        payload: dict[str, Any],
        *,
        before_send: BeforeSend | None = None,
        timeout: float = 5.0,
    ) -> dict[str, Any]:
        """POST to a downstream service, turning failures into 502/504 with an error log.

        `before_send` lets the caller fail or delay the request (fault injection).
        A client per call keeps one aborted request from affecting later ones.
        """
        order_id = payload.get("order_id")
        transport = _FaultInjectingTransport(before_send)
        try:
            async with httpx.AsyncClient(transport=transport, timeout=timeout) as client:
                response = await client.post(url, json=payload)
                response.raise_for_status()
                return response.json()
        except httpx.TimeoutException as exc:
            self.logger.error(
                "TimeoutError: %s did not respond in time (order_id=%s)", dependency, order_id
            )
            raise HTTPException(status_code=504, detail=f"{dependency} timed out") from exc
        except httpx.HTTPStatusError as exc:
            self.logger.error(
                "UpstreamError: %s returned HTTP %d (order_id=%s)",
                dependency,
                exc.response.status_code,
                order_id,
            )
            raise HTTPException(status_code=502, detail=f"{dependency} failed") from exc
        except httpx.HTTPError as exc:
            self.logger.error(
                "ConnectionError: cannot reach %s: %s (order_id=%s)", dependency, exc, order_id
            )
            raise HTTPException(status_code=502, detail=f"{dependency} unreachable") from exc
