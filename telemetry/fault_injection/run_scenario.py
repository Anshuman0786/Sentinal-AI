#!/usr/bin/env python3
"""Run a fault scenario against the bundled SentinelAI demo services.

    run_scenario.py list
    run_scenario.py run <scenario> --duration 120
    run_scenario.py reset

Standard library only. A scenario enables one fault, holds it for the given
duration, always resets it (also on Ctrl-C) and records a ground-truth label
that says which service was really at fault.

Fault injection is for the bundled demo only: targets that are not on
localhost are refused unless --i-know-this-is-a-test-environment is passed.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
LABELS_FILE = HERE / "labels.jsonl"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
DEFAULT_URLS = {
    "checkout": "http://localhost:8001",
    "payment": "http://localhost:8002",
    "db-service": "http://localhost:8003",
    "inventory": "http://localhost:8004",
}
OVERRIDE_FLAG = "--i-know-this-is-a-test-environment"
HEALTHY_VERSION = "1.3.0"
BAD_VERSION = "1.4.0"


@dataclass(frozen=True)
class Scenario:
    """One fault and its ground truth. `fault_path` is None for container-level faults."""

    root_service: str
    category: str
    summary: str
    fault_path: str | None = None
    params: dict[str, object] = field(default_factory=dict)


SCENARIOS: dict[str, Scenario] = {
    "db_pool_exhaustion": Scenario(
        "db-service", "database", "db-service connection pool is exhausted; queries fail with 503",
        "pool-exhaustion", {"enabled": "true"},
    ),
    "db_latency": Scenario(
        "db-service", "database", "every db-service query takes 600 ms longer",
        "latency", {"latency_ms": 600},
    ),
    "payment_bad_deployment": Scenario(
        "payment", "deployment", f"payment {BAD_VERSION} fails with KeyError: 'currency_rate'",
        "bad-deployment", {"enabled": "true"},
    ),
    "payment_cpu_saturation": Scenario(
        "payment", "resource", "payment burns CPU on every request",
        "cpu-saturation", {"burn_ms": 120},
    ),
    "payment_queue_backlog": Scenario(
        "payment", "resource", "payment work queue grows and requests wait behind it",
        "queue-backlog", {"enabled": "true"},
    ),
    "inventory_errors": Scenario(
        "inventory", "unknown", "half of inventory requests fail with HTTP 500",
        "errors", {"ratio": 0.5},
    ),
    "inventory_memory_pressure": Scenario(
        "inventory", "resource", "inventory leaks memory in steps and slows down",
        "memory-pressure", {},
    ),
    "payment_dependency_failure": Scenario(
        "payment", "dependency", "payment cannot connect to db-service (fault is in payment's client)",
        "dependency-failure", {"enabled": "true"},
    ),
    "checkout_network_issues": Scenario(
        "checkout", "network", "40% of checkout's outgoing calls fail or are delayed",
        "network-issues", {"ratio": 0.4},
    ),
    "db_unavailable": Scenario(
        "db-service", "network", "db-service container is stopped (docker compose stop/start)",
    ),
}


class Interrupted(Exception):
    """Raised from the signal handler so SIGTERM is cleaned up like Ctrl-C."""


def log(message: str) -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {message}", flush=True)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def post(url: str, body: dict | None = None, headers: dict[str, str] | None = None) -> tuple[int, str]:
    """POST JSON and return (status, body). Raises OSError when the target is unreachable."""
    request = urllib.request.Request(
        url,
        data=json.dumps(body or {}).encode(),
        headers={"Content-Type": "application/json", **(headers or {})},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()


def check_targets_are_local(urls: dict[str, str], override: bool) -> None:
    """Exit unless every target is on this machine or the operator overrode the check."""
    remote = {
        name: url for name, url in urls.items()
        if urllib.parse.urlsplit(url).hostname not in LOCAL_HOSTS
    }
    if not remote:
        return
    listing = ", ".join(f"{name}={url}" for name, url in remote.items())
    if override:
        log(f"WARNING: acting on non-local targets because {OVERRIDE_FLAG} was passed: {listing}")
        return
    sys.exit(
        f"Refusing to run: {listing} is not on localhost.\n"
        "Fault injection breaks the target on purpose and is meant only for the bundled demo "
        "services on this machine.\n"
        f"If this really is a disposable test environment, pass {OVERRIDE_FLAG}."
    )


def docker_compose(action: str, service: str) -> None:
    command = ["docker", "compose", "--profile", "demo", action, service]
    log(f"$ {' '.join(command)}")
    subprocess.run(command, cwd=REPO_ROOT, check=True)


def enable_fault(scenario: Scenario, urls: dict[str, str]) -> None:
    if scenario.fault_path is None:
        docker_compose("stop", scenario.root_service)
        return
    query = urllib.parse.urlencode(scenario.params)
    url = f"{urls[scenario.root_service]}/fault/{scenario.fault_path}" + (f"?{query}" if query else "")
    status, body = post(url)
    if status != 200:
        raise RuntimeError(f"POST {url} returned HTTP {status}: {body}")
    log(f"fault enabled: POST {url}")


def reset_service(name: str, url: str, attempts: int = 1) -> bool:
    """POST /fault/reset, retrying because a service under a fault can be slow to answer."""
    for attempt in range(1, attempts + 1):
        try:
            status, body = post(f"{url}/fault/reset")
        except OSError as exc:
            log(f"reset {name}: unreachable ({exc}), attempt {attempt}/{attempts}")
        else:
            log(f"reset {name}: HTTP {status}" + ("" if status == 200 else f" {body}"))
            if status == 200:
                return True
        if attempt < attempts:
            time.sleep(3)
    return False


def disable_fault(scenario: Scenario, urls: dict[str, str], attempts: int) -> None:
    if scenario.fault_path is None:
        docker_compose("start", scenario.root_service)
    elif not reset_service(scenario.root_service, urls[scenario.root_service], attempts):
        raise RuntimeError(f"{scenario.root_service} did not confirm the reset")


def report_deployment_event(kind: str, service: str, version: str, description: str, key: str) -> None:
    """Tell SentinelAI about a deployment or rollback, if ingest credentials are configured."""
    ingest_url, ingest_key = os.getenv("SENTINEL_INGEST_URL"), os.getenv("SENTINEL_INGEST_KEY")
    if not (ingest_url and ingest_key):
        log(f"{kind} event not reported (SENTINEL_INGEST_URL / SENTINEL_INGEST_KEY not set)")
        return
    event = {
        "kind": kind,
        "service": service,
        "version": version,
        "description": description,
        "idempotency_key": key,
    }
    try:
        status, body = post(
            f"{ingest_url.rstrip('/')}/v1/events", event, {"x-sentinel-key": ingest_key}
        )
    except OSError as exc:
        log(f"WARNING: could not report {kind} event: {exc}")
        return
    log(f"{kind} event reported: HTTP {status}" + ("" if status == 202 else f" {body}"))


def record_label(label: dict[str, str]) -> None:
    """Append the ground-truth label locally and, if configured, send it to the API."""
    with LABELS_FILE.open("a", encoding="utf-8") as labels:
        labels.write(json.dumps(label) + "\n")
    log(f"label appended to {LABELS_FILE}")

    names = ("SENTINEL_API_URL", "SENTINEL_API_TOKEN", "SENTINEL_ORG_ID", "SENTINEL_ENV_ID")
    api_url, token, org_id, env_id = (os.getenv(name) for name in names)
    if not (api_url and token and org_id and env_id):
        return
    url = f"{api_url.rstrip('/')}/api/v1/orgs/{org_id}/envs/{env_id}/fault-labels"
    try:
        status, body = post(url, label, {"Authorization": f"Bearer {token}"})
    except OSError as exc:
        log(f"WARNING: could not send label to {url}: {exc}")
        return
    if 200 <= status < 300:
        log(f"label sent to SentinelAI: HTTP {status}")
    else:
        log(f"WARNING: SentinelAI rejected the label: HTTP {status} {body}")


def hold(duration_s: int) -> None:
    """Wait for the scenario duration, printing progress."""
    deadline = time.monotonic() + duration_s
    while (remaining := deadline - time.monotonic()) > 0:
        log(f"fault active, {remaining:.0f}s remaining (Ctrl-C to stop early)")
        time.sleep(min(15.0, remaining))


def run(name: str, duration_s: int, urls: dict[str, str]) -> int:
    scenario = SCENARIOS[name]
    log(f"scenario {name}: {scenario.summary}")
    log(f"ground truth: root_service={scenario.root_service} category={scenario.category}")

    started_at = utc_now()
    enabled = False
    exit_code = 0
    try:
        enable_fault(scenario, urls)
        enabled = True
        if name == "payment_bad_deployment":
            report_deployment_event(
                "deployment", "payment", BAD_VERSION,
                "Demo fault injection: bad payment release", f"demo-{name}-{started_at}-deploy",
            )
        hold(duration_s)
    except (KeyboardInterrupt, Interrupted):
        log("interrupted, cleaning up")
        exit_code = 130
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        log(f"ERROR: {exc}")
        exit_code = 1
    finally:
        try:
            disable_fault(scenario, urls, attempts=5 if enabled else 1)
        except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
            log(f"ERROR: the fault may still be active, undo it by hand: {exc}")
            exit_code = 1
        if enabled:
            if name == "payment_bad_deployment":
                report_deployment_event(
                    "rollback", "payment", HEALTHY_VERSION,
                    "Demo fault injection: rollback of bad payment release",
                    f"demo-{name}-{started_at}-rollback",
                )
            record_label(
                {
                    "scenario": name,
                    "root_service": scenario.root_service,
                    "category": scenario.category,
                    "started_at": started_at,
                    "ended_at": utc_now(),
                }
            )
    log("done" if exit_code == 0 else f"finished with exit code {exit_code}")
    return exit_code


def reset_all(urls: dict[str, str]) -> int:
    results = [reset_service(name, url) for name, url in urls.items()]
    return 0 if all(results) else 1


def list_scenarios() -> None:
    width = max(map(len, SCENARIOS))
    for name, scenario in SCENARIOS.items():
        print(f"{name:<{width}}  {scenario.root_service:<10}  {scenario.category:<10}  {scenario.summary}")


def build_parser() -> argparse.ArgumentParser:
    targets = argparse.ArgumentParser(add_help=False)
    for service, default in DEFAULT_URLS.items():
        flag = "--db-url" if service == "db-service" else f"--{service}-url"
        targets.add_argument(flag, dest=service, default=default, help=f"default: {default}")
    targets.add_argument(
        OVERRIDE_FLAG, dest="override", action="store_true",
        help="allow targets that are not on localhost",
    )

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="show the available scenarios")
    run_parser = commands.add_parser("run", parents=[targets], help="run one scenario")
    run_parser.add_argument("scenario", choices=sorted(SCENARIOS))
    run_parser.add_argument("--duration", type=int, default=120, help="seconds to hold the fault")
    commands.add_parser("reset", parents=[targets], help="reset faults on all demo services")
    return parser


def raise_interrupted(_signum: int, _frame: object) -> None:
    raise Interrupted


def main() -> int:
    args = build_parser().parse_args()
    if args.command == "list":
        list_scenarios()
        return 0

    urls = {service: getattr(args, service).rstrip("/") for service in DEFAULT_URLS}
    check_targets_are_local(urls, args.override)
    signal.signal(signal.SIGTERM, raise_interrupted)
    if args.command == "reset":
        return reset_all(urls)
    if args.duration <= 0:
        sys.exit("--duration must be positive")
    return run(args.scenario, args.duration, urls)


if __name__ == "__main__":
    sys.exit(main())
