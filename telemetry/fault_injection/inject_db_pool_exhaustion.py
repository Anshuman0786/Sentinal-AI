#!/usr/bin/env python3
"""
Fault Injection Scenario 1: DB Connection-Pool Exhaustion.

Enables pool exhaustion on db-service, sends checkout traffic so failures cascade
through payment -> checkout, and then leaves/resets based on --no-reset flag.
"""

import argparse
import json
import time
import urllib.error
import urllib.request


def post_json(url: str, payload: dict | None = None) -> tuple[int, str]:
    data = json.dumps(payload or {}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Inject DB connection-pool exhaustion fault")
    parser.add_argument("--db-url", default="http://localhost:8003")
    parser.add_argument("--checkout-url", default="http://localhost:8001")
    parser.add_argument("--requests", type=int, default=5, help="Number of checkout requests to send")
    parser.add_argument("--no-reset", action="store_true", help="Keep fault active after script exits")
    args = parser.parse_args()

    print("[1/3] Enabling DB pool exhaustion on db-service...")
    status, body = post_json(f"{args.db_url}/fault/pool-exhaustion?enabled=true")
    print(f"      -> {status}: {body}")

    print(f"[2/3] Sending {args.requests} checkout requests to generate cascading errors...")
    for i in range(1, args.requests + 1):
        code, resp = post_json(
            f"{args.checkout_url}/checkout",
            {"order_id": f"ord-pool-{i}", "amount": 49.99},
        )
        print(f"      Request {i}: HTTP {code} -> {resp}")
        time.sleep(0.3)

    if not args.no_reset:
        print("[3/3] Resetting db-service fault state...")
        status, body = post_json(f"{args.db_url}/fault/reset")
        print(f"      -> {status}: {body}")
    else:
        print("[3/3] Leaving fault active (--no-reset specified).")


if __name__ == "__main__":
    main()
