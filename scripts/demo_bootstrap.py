#!/usr/bin/env python3
"""Create a local demo account, organization, demo project and ingestion key.

    python3 scripts/demo_bootstrap.py            # then: docker compose --profile demo up -d --build

Uses only the public API (the same calls the dashboard makes) and the standard
library. Writes DEMO_INGEST_KEY to .env so the demo Collector can authenticate,
and prints the sign-in details. Requires the API to run with ALLOW_FAULT_INJECTION=true.
Local development only: it creates an account with a generated password.
"""

import json
import os
import re
import secrets
import sys
import urllib.error
import urllib.request
from pathlib import Path

API = os.environ.get("SENTINEL_API_URL", "http://localhost:8000").rstrip("/") + "/api/v1"
ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / ".demo-credentials.json"  # gitignored


def call(method: str, path: str, body: dict | None = None, token: str | None = None) -> dict:
    request = urllib.request.Request(API + path, method=method, data=json.dumps(body or {}).encode() if method != "GET" else None)
    request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        sys.exit(f"{method} {path} failed: HTTP {exc.code} {exc.read().decode()[:300]}")
    except urllib.error.URLError as exc:
        sys.exit(f"Cannot reach the API at {API}: {exc.reason}. Start it with: docker compose up -d")


def set_env(key: str, value: str) -> None:
    env_file = ROOT / ".env"
    text = env_file.read_text() if env_file.exists() else ""
    line = f"{key}={value}"
    text = re.sub(rf"^{key}=.*$", line, text, flags=re.M) if re.search(rf"^{key}=", text, flags=re.M) else text.rstrip("\n") + ("\n" if text else "") + line + "\n"
    env_file.write_text(text)
    env_file.chmod(0o600)


def main() -> None:
    if STATE.exists():
        state = json.loads(STATE.read_text())
        session = call("POST", "/auth/login", {"email": state["email"], "password": state["password"], "issue_token": True})
    else:
        state = {"email": f"demo-{secrets.token_hex(3)}@demo.example.com", "password": secrets.token_urlsafe(18)}
        session = call("POST", "/auth/register", {**state, "full_name": "Demo Operator", "organization_name": "Demo Organization", "issue_token": True})
    token, org_id = session["token"], session["memberships"][0]["org_id"]

    projects = call("GET", f"/orgs/{org_id}/projects", token=token)
    project = next((p for p in projects if p["is_demo"]), None) or call("POST", f"/orgs/{org_id}/projects", {"name": "Demo shop", "description": "Bundled sample microservices", "is_demo": True}, token)
    env = next(e for e in project["environments"] if e["name"] == "production")
    key = call("POST", f"/orgs/{org_id}/projects/{project['id']}/keys", {"name": "demo collector", "env_id": env["id"]}, token)["key"]

    state.update(org_id=org_id, project_id=project["id"], env_id=env["id"], api_token=token)
    STATE.write_text(json.dumps(state, indent=2))
    STATE.chmod(0o600)
    set_env("DEMO_INGEST_KEY", key)
    set_env("ALLOW_FAULT_INJECTION", "true")
    print(f"""Demo workspace ready.

  Dashboard   http://localhost:3000/login
  Email       {state['email']}
  Password    {state['password']}        (also saved in {STATE.name}, gitignored)

Next:
  docker compose --profile demo up -d --build
  # to record ground truth when injecting faults:
  export SENTINEL_API_URL=http://localhost:8000 SENTINEL_API_TOKEN={token} SENTINEL_ORG_ID={org_id} SENTINEL_ENV_ID={env['id']}
  python3 telemetry/fault_injection/run_scenario.py list
""")


if __name__ == "__main__":
    main()
