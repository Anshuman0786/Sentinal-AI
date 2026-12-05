#!/usr/bin/env python3
"""
Fault Injection Scenario 2: Bad Deployment Regression.

Simulates rolling out a broken release (v1.4.0-broken) on the payment service,
sends checkout traffic to observe HTTP 500/502 errors, and optionally rolls back.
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
    parser = argparse.ArgumentParser(description="Inject bad deployment fault on payment service")
    parser.add_argument("--payment-url", default="http://localhost:8002")
    parser.add_argument("--checkout-url", default="http://localhost:8001")
    parser.add_argument("--version", default="v1.4.0-broken")
    parser.add_argument("--requests", type=int, default=5)
    parser.add_argument("--no-reset", action="store_true", help="Keep bad deployment active")
    args = parser.parse_args()

    print(f"[1/3] Deploying broken version '{args.version}' to payment service...")
    status, body = post_json(
        f"{args.payment_url}/fault/bad-deployment?enabled=true&version={args.version}"
    )
    print(f"      -> {status}: {body}")

    print(f"[2/3] Sending {args.requests} checkout requests...")
    for i in range(1, args.requests + 1):
        code, resp = post_json(
            f"{args.checkout_url}/checkout",
            {"order_id": f"ord-deploy-{i}", "amount": 89.50},
        )
        print(f"      Request {i}: HTTP {code} -> {resp}")
        time.sleep(0.3)

    if not args.no_reset:
        print("[3/3] Rolling back payment service to healthy version...")
        status, body = post_json(f"{args.payment_url}/fault/reset")
        print(f"      -> {status}: {body}")
    else:
        print("[3/3] Leaving bad deployment active (--no-reset specified).")


if __name__ == "__main__":
    main()
