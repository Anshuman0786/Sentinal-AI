#!/usr/bin/env python3
"""Live evaluation: inject each demo fault scenario and score what SentinelAI reports.

    python3 scripts/demo_bootstrap.py
    CORRELATION_WINDOW_SECONDS=120 docker compose --profile demo up -d --build
    # wait at least 6 minutes for baselines, then:
    python3 scripts/live_eval.py --duration 120 --settle 240

Runs against the bundled demo services only (fault injection refuses other targets).
Scenarios run back to back, so the stack should run with a short correlation window
(CORRELATION_WINDOW_SECONDS=120) and this script sets the demo project's automatic
resolution to 60 seconds; otherwise consecutive faults would be merged into one
incident by design. Both settings are recorded in the output.
"""

import argparse
import json
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNNER = ROOT / "telemetry/fault_injection/run_scenario.py"
STATE = json.loads((ROOT / ".demo-credentials.json").read_text())
API = "http://localhost:8000/api/v1"
ORG = f"/orgs/{STATE['org_id']}"


def call(method: str, path: str, body: dict | None = None):
    request = urllib.request.Request(API + path, method=method, data=json.dumps(body or {}).encode() if method != "GET" else None,
                                     headers={"Authorization": f"Bearer {STATE['api_token']}", "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read() or b"{}")


def parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts)


def scenarios() -> dict[str, tuple[str, str]]:
    out = subprocess.run([sys.executable, str(RUNNER), "list"], capture_output=True, text=True, check=True).stdout
    return {parts[0]: (parts[1], parts[2]) for parts in (line.split() for line in out.splitlines()) if len(parts) >= 3}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--duration", type=int, default=120)
    parser.add_argument("--settle", type=int, default=240, help="seconds to wait after each fault for recovery and re-analysis")
    parser.add_argument("--only", default="", help="comma-separated scenario names")
    parser.add_argument("--out", default=str(ROOT / "eval/results"))
    args = parser.parse_args()

    call("PATCH", f"{ORG}/projects/{STATE['project_id']}", {"settings": {"auto_resolve": True, "auto_resolve_seconds": 60}})
    truth = scenarios()
    selected = [s for s in args.only.split(",") if s] or list(truth)
    env = {"SENTINEL_API_URL": "http://localhost:8000", "SENTINEL_API_TOKEN": STATE["api_token"], "SENTINEL_ORG_ID": STATE["org_id"], "SENTINEL_ENV_ID": STATE["env_id"]}
    runs = []
    for name in selected:
        root, category = truth[name]
        started = datetime.now(timezone.utc)
        print(f"[{started:%H:%M:%S}] {name}: injecting for {args.duration}s (truth: {root}/{category})", flush=True)
        proc = subprocess.run([sys.executable, str(RUNNER), "run", name, "--duration", str(args.duration)], cwd=ROOT, env={**__import__("os").environ, **env},
                              capture_output=True, text=True, check=False)
        ended = datetime.now(timezone.utc)
        time.sleep(args.settle)

        incidents = [i for i in call("GET", f"{ORG}/incidents?env_id={STATE['env_id']}&sort=recent&limit=50")["items"]
                     if started - timedelta(seconds=45) <= parse(i["started_at"]) <= ended + timedelta(seconds=60)]
        run = {"scenario": name, "truth": root, "truth_category": category, "fault_started": started.isoformat(), "fault_ended": ended.isoformat(),
               "runner_exit": proc.returncode, "incidents": len(incidents), "detected": bool(incidents)}
        if incidents:
            first = min(incidents, key=lambda i: i["started_at"])
            detail = call("GET", f"{ORG}/incidents/{first['id']}")
            ranked = [c["service"] for c in detail["candidates"]]
            opened = next((t for t in detail["timeline"] if t["kind"] == "opened"), None)
            run.update(
                incident_number=first["number"], title=first["title"], severity=first["severity"], status=detail["status"],
                affected_services=first["affected_services"], ranked=ranked, rca_rank=ranked.index(root) + 1 if root in ranked else None,
                top_category=detail["candidates"][0]["category"] if detail["candidates"] else None, uncertain=first["root_cause_uncertain"],
                uncertainty=(detail["report"] or {}).get("content", {}).get("uncertainty", []),
                detection_latency_s=round((parse(opened["created_at"]) - started).total_seconds(), 1) if opened else None,
                signals=sorted({f"{a['service']}:{a['signal'].split(':')[0]}:{a['detector']}" for a in detail["anomalies"]}),
                evidence_kinds=sorted({e["kind"] for e in detail["evidence"]}),
            )
        print(f"    -> detected={run['detected']} incidents={run['incidents']} rank={run.get('rca_rank')} top={run.get('ranked', [])[:2]} "
              f"latency={run.get('detection_latency_s')}s uncertain={run.get('uncertain')}", flush=True)
        runs.append(run)

    detected = [r for r in runs if r["detected"]]
    ranks = [r["rca_rank"] for r in detected]
    latencies = [r["detection_latency_s"] for r in detected if r.get("detection_latency_s") is not None]
    summary = {
        "scenarios": len(runs), "detected": len(detected), "exactly_one_incident": sum(1 for r in runs if r["incidents"] == 1),
        "top1": sum(1 for r in ranks if r == 1), "top3": sum(1 for r in ranks if r and r <= 3),
        "mrr": round(sum(1 / r if r else 0 for r in ranks) / len(ranks), 4) if ranks else None,
        "category_match": sum(1 for r in detected if r.get("top_category") == r["truth_category"]),
        "detection_latency_s": {"mean": round(sum(latencies) / len(latencies), 1), "max": max(latencies)} if latencies else None,
    }
    result = {"generated_at": datetime.now(timezone.utc).isoformat(), "kind": "live fault injection on bundled demo services",
              "settings": {"fault_duration_s": args.duration, "settle_s": args.settle, "auto_resolve_seconds": 60,
                           "note": "stack must run with CORRELATION_WINDOW_SECONDS=120 for back-to-back scenarios"},
              "summary": summary, "runs": runs}
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"live-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.json"
    path.write_text(json.dumps(result, indent=2))
    print(json.dumps(summary, indent=2))
    print(f"wrote {path}")


if __name__ == "__main__":
    main()
