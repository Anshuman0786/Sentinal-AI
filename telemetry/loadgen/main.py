"""Demo load generator: steady checkout traffic with mild random variation.

Plain asyncio script. It keeps running through errors and target downtime,
prints a one-line summary every 30 seconds and stops cleanly on SIGTERM.
"""

import asyncio
import os
import random
import signal
import time
import uuid
from collections import Counter

import httpx

CHECKOUT_URL = os.getenv("CHECKOUT_URL", "http://checkout:8000").rstrip("/")
REQUESTS_PER_SECOND = max(0.1, float(os.getenv("REQUESTS_PER_SECOND", "5")))
MAX_CONCURRENCY = int(os.getenv("MAX_CONCURRENCY", "50"))
REQUEST_TIMEOUT_S = float(os.getenv("REQUEST_TIMEOUT_S", "10"))
SUMMARY_INTERVAL_S = 30.0
SKUS = ("sku-1001", "sku-1002", "sku-2001", "sku-3005")


async def send_checkout(client: httpx.AsyncClient, stats: Counter) -> None:
    """Send one checkout and record how it went; never raises."""
    order = {
        "order_id": f"ord-{uuid.uuid4().hex[:12]}",
        "amount": round(random.uniform(5.0, 250.0), 2),
        "sku": random.choice(SKUS),
        "quantity": random.randint(1, 3),
    }
    try:
        response = await client.post(f"{CHECKOUT_URL}/checkout", json=order)
        stats["ok" if response.status_code < 400 else "failed"] += 1
    except httpx.HTTPError:
        stats["unreachable"] += 1


def print_summary(stats: Counter, elapsed_s: float) -> None:
    sent = stats["ok"] + stats["failed"] + stats["unreachable"]
    print(
        f"loadgen: {sent} requests in {elapsed_s:.0f}s ({sent / elapsed_s:.1f}/s) "
        f"ok={stats['ok']} failed={stats['failed']} unreachable={stats['unreachable']} "
        f"skipped={stats['skipped']}",
        flush=True,
    )


async def main() -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signum, stop.set)

    print(f"loadgen: {REQUESTS_PER_SECOND:g} requests/s to {CHECKOUT_URL}", flush=True)
    stats: Counter = Counter()
    in_flight: set[asyncio.Task] = set()
    window_start = time.monotonic()

    async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_S) as client:
        while not stop.is_set():
            if len(in_flight) < MAX_CONCURRENCY:
                task = asyncio.create_task(send_checkout(client, stats))
                in_flight.add(task)
                task.add_done_callback(in_flight.discard)
            else:
                # The target is slow or down; do not pile up more work.
                stats["skipped"] += 1

            now = time.monotonic()
            if now - window_start >= SUMMARY_INTERVAL_S:
                print_summary(stats, now - window_start)
                stats.clear()
                window_start = now

            pause = random.uniform(0.7, 1.3) / REQUESTS_PER_SECOND
            try:
                await asyncio.wait_for(stop.wait(), timeout=pause)
            except asyncio.TimeoutError:
                pass

        for task in in_flight:
            task.cancel()
        await asyncio.gather(*in_flight, return_exceptions=True)
    print("loadgen: stopped", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
