#!/usr/bin/env python3
"""
Fault Injection Scenario 3: High Latency Cascade.

Injects artificial latency into db-service (and optionally payment),
causing slow responses or upstream timeouts in checkout.
"""

import argparse
import time

if __package__:
    from .http_client import post_json
else:
    from http_client import post_json


def main() -> None:
    parser = argparse.ArgumentParser(description="Inject high latency fault")
    parser.add_argument("--db-url", default="http://localhost:8003")
    parser.add_argument("--checkout-url", default="http://localhost:8001")
    parser.add_argument("--latency-ms", type=int, default=2500)
    parser.add_argument("--requests", type=int, default=4)
    parser.add_argument("--no-reset", action="store_true", help="Keep high latency active")
    args = parser.parse_args()

    print(f"[1/3] Injecting {args.latency_ms}ms latency on db-service...")
    status, body = post_json(f"{args.db_url}/fault/high-latency?latency_ms={args.latency_ms}", timeout=15)
    print(f"      -> {status}: {body}")

    print(f"[2/3] Sending {args.requests} checkout requests to observe tail latency...")
    for i in range(1, args.requests + 1):
        t0 = time.perf_counter()
        code, resp = post_json(
            f"{args.checkout_url}/checkout",
            {"order_id": f"ord-lat-{i}", "amount": 24.00},
            timeout=15,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        print(f"      Request {i}: HTTP {code} in {elapsed_ms:.1f}ms -> {resp}")

    if not args.no_reset:
        print("[3/3] Resetting db-service latency...")
        status, body = post_json(f"{args.db_url}/fault/reset", timeout=15)
        print(f"      -> {status}: {body}")
    else:
        print("[3/3] Leaving high latency active (--no-reset specified).")


if __name__ == "__main__":
    main()
