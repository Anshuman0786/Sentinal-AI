#!/usr/bin/env python3
"""Reset all injected faults across checkout, payment, and db-service."""

import urllib.request


SERVICES = {
    "checkout": "http://localhost:8001/fault/reset",
    "payment": "http://localhost:8002/fault/reset",
    "db-service": "http://localhost:8003/fault/reset",
}


def main() -> None:
    for name, url in SERVICES.items():
        req = urllib.request.Request(url, data=b"{}", method="POST")
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                print(f"{name}: {resp.status} {resp.read().decode('utf-8')}")
        except Exception as exc:
            print(f"{name}: failed ({exc})")


if __name__ == "__main__":
    main()
