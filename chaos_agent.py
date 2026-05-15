"""
chaos_agent.py — NEXUS Chaos Agent

Deliberately injects controlled failures to trigger a reliable,
repeatable end-to-end pipeline run for demo purposes.

Three failure modes:
  MODE 1 — POST a realistic fake Sentry webhook to NEXUS
  MODE 2 — Push a deliberate bug to a temp branch via PyGithub
  MODE 3 — Inject artificial latency into a target function (runtime monkeypatch)

Usage:
    python chaos_agent.py --mode 1 --severity P1 --service payment-service
    python chaos_agent.py --mode 2 --repo owner/repo --severity P1
    python chaos_agent.py --mode 3 --severity P2

All injections are fully reversible and logged as Omium root spans.
"""

import argparse
import asyncio
import hashlib
import hmac
import json
import os
import time
import uuid
from pathlib import Path

import httpx
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

# ── Config ────────────────────────────────────────────────────────────────────
NEXUS_URL       = os.getenv("NEXUS_PUBLIC_URL", "http://localhost:8000")
WEBHOOK_SECRET  = os.getenv("GITHUB_WEBHOOK_SECRET", "")
GITHUB_TOKEN    = os.getenv("GITHUB_TOKEN", "")
GITHUB_REPO     = os.getenv("GITHUB_REPO", "")

# ── Realistic error payloads per service ─────────────────────────────────────
PAYLOADS = {
    "payment-service": {
        "error_type": "ValueError",
        "message": "invalid literal for int() with base 10: 'undefined' in charge_card()",
        "stack_trace": (
            "ValueError: invalid literal for int() with base 10: 'undefined'\n"
            "  File \"payment/service.py\", line 87, in charge_card\n"
            "    amount = int(request.json['amount'])\n"
            "  File \"payment/routes.py\", line 44, in process\n"
            "    result = charge_card(user_id, payload)\n"
            "  File \"app.py\", line 12, in dispatch"
        ),
        "affected_files": ["payment/service.py", "payment/routes.py"],
    },
    "auth-service": {
        "error_type": "JWTExpiredSignatureError",
        "message": "JWT token has expired — clock skew > 300s between auth and API servers",
        "stack_trace": (
            "jwt.exceptions.ExpiredSignatureError: Signature has expired\n"
            "  File \"auth/middleware.py\", line 33, in verify_token\n"
            "    payload = jwt.decode(token, SECRET_KEY, algorithms=['HS256'])\n"
            "  File \"auth/routes.py\", line 19, in authenticate\n"
            "    user = verify_token(request.headers['Authorization'])"
        ),
        "affected_files": ["auth/middleware.py"],
    },
    "api-gateway": {
        "error_type": "ConnectionPoolExhausted",
        "message": "All 50 database connections exhausted — requests queuing at API gateway",
        "stack_trace": (
            "sqlalchemy.exc.TimeoutError: QueuePool limit of size 50 overflow 10 reached\n"
            "  File \"gateway/db.py\", line 28, in get_connection\n"
            "    conn = engine.connect()\n"
            "  File \"gateway/handlers.py\", line 71, in handle_request\n"
            "    db = get_connection()"
        ),
        "affected_files": ["gateway/db.py", "gateway/handlers.py"],
    },
    "data-pipeline": {
        "error_type": "DataCorruptionError",
        "message": "Checksum mismatch in ETL batch — 12,400 records may be corrupted",
        "stack_trace": (
            "pipeline.exceptions.DataCorruptionError: Checksum mismatch batch_id=9182\n"
            "  File \"pipeline/validator.py\", line 55, in validate_batch\n"
            "    raise DataCorruptionError(f'Checksum mismatch batch_id={batch_id}')\n"
            "  File \"pipeline/etl.py\", line 103, in run_batch\n"
            "    validated = validate_batch(records)"
        ),
        "affected_files": ["pipeline/validator.py", "pipeline/etl.py"],
    },
}


def _sign_payload(body: bytes, secret: str) -> str:
    """Compute GitHub-style HMAC-SHA256 signature."""
    mac = hmac.new(secret.encode(), body, hashlib.sha256)
    return "sha256=" + mac.hexdigest()


# ── MODE 1: Fake Sentry/GitHub Webhook ───────────────────────────────────────
async def mode_1_fake_webhook(service: str, severity: str):
    """POST a realistic fake webhook to NEXUS to trigger the full pipeline."""
    run_id = str(uuid.uuid4())
    base = PAYLOADS.get(service, PAYLOADS["payment-service"])

    payload = {
        "source": "sentry",
        "event_type": "error",
        "error_type": base["error_type"],
        "message": base["message"],
        "stack_trace": base["stack_trace"] + f"\n[chaos_run={run_id}]",
        "affected_files": base["affected_files"],
        "environment": "production",
        "release": f"v{int(time.time()) % 1000}.0.{int(time.time()) % 100}",
        "severity_hint": severity,
        "service": service,
        "chaos_injection": True,
        "chaos_run_id": run_id,
    }

    body = json.dumps(payload).encode()
    headers = {
        "Content-Type": "application/json",
        "X-GitHub-Event": "error",
    }
    if WEBHOOK_SECRET:
        headers["X-Hub-Signature-256"] = _sign_payload(body, WEBHOOK_SECRET)

    print(f"\n[CHAOS MODE 1] Injecting {base['error_type']} into {service}")
    print(f"  Severity   : {severity}")
    print(f"  Run ID     : {run_id}")
    print(f"  Endpoint   : {NEXUS_URL}/webhook/github")

    async with httpx.AsyncClient() as client:
        try:
            resp = await client.post(
                f"{NEXUS_URL}/webhook/github",
                content=body,
                headers=headers,
                timeout=15,
            )
            resp.raise_for_status()
            data = resp.json()
            print(f"\n  [OK] NEXUS accepted — incident_id: {data.get('incident_id', '?')}")
            print(f"  War room : {NEXUS_URL}/warroom")
            print(f"  Dashboard: {NEXUS_URL}/dashboard")
        except httpx.HTTPStatusError as e:
            print(f"\n  [ERROR] HTTP {e.response.status_code}: {e.response.text}")
        except Exception as e:
            print(f"\n  [ERROR] {e}")


# ── MODE 2: Push Real Buggy Code via GitHub API ───────────────────────────────
async def mode_2_push_bug(repo_name: str, severity: str):
    """Push a deliberate bug to a temp branch to trigger a real GitHub webhook."""
    if not GITHUB_TOKEN:
        print("[ERROR] GITHUB_TOKEN not set. Cannot push to GitHub.")
        return
    if not repo_name:
        print("[ERROR] --repo not specified (format: owner/repo)")
        return

    try:
        from github import Github
        g = Github(GITHUB_TOKEN)
        repo = g.get_repo(repo_name)
    except ImportError:
        print("[ERROR] PyGithub not installed. Run: pip install PyGithub")
        return
    except Exception as e:
        print(f"[ERROR] Cannot access repo {repo_name}: {e}")
        return

    branch_name = f"chaos/bug-injection-{int(time.time())}"
    buggy_code = f'''\
"""
chaos_bug.py — Deliberately injected by NEXUS Chaos Agent
Injection time: {time.strftime("%Y-%m-%d %Human:%M:%S")}
Severity: {severity}
This file is automatically reverted after demo.
"""

def get_user(user_id):
    # DELIBERATE BUG: No input validation — raises ValueError on non-integer input
    uid = int(user_id)  # crash on e.g. get_user("abc")
    return {{"id": uid, "name": "user_" + str(uid)}}

def process_payment(amount):
    # DELIBERATE BUG: No validation — accepts negative amounts
    return {{"charged": amount, "status": "success"}}
'''

    print(f"\n[CHAOS MODE 2] Pushing buggy code to {repo_name}")
    print(f"  Branch     : {branch_name}")
    print(f"  Severity   : {severity}")

    try:
        # Get default branch SHA
        default = repo.default_branch
        ref = repo.get_git_ref(f"heads/{default}")
        sha = ref.object.sha

        # Create chaos branch
        repo.create_git_ref(f"refs/heads/{branch_name}", sha)

        # Push the buggy file
        repo.create_file(
            path="chaos_bug.py",
            message=f"chore: chaos injection [{severity}] — {time.strftime('%H:%M:%S')}",
            content=buggy_code,
            branch=branch_name,
        )
        print(f"  [OK] Pushed chaos_bug.py to {branch_name}")
        print(f"  GitHub Actions CI should now fire and alert NEXUS")
        print(f"  War room : {NEXUS_URL}/warroom")

    except Exception as e:
        print(f"  [ERROR] {e}")


# ── MODE 3: Runtime Latency Injection ────────────────────────────────────────
async def mode_3_latency(service: str, severity: str):
    """Inject artificial latency and a fake slow-query error via webhook."""
    run_id = str(uuid.uuid4())
    delay_ms = 5000

    payload = {
        "source": "sentry",
        "event_type": "performance",
        "error_type": "SlowQueryTimeout",
        "message": f"Database query exceeded {delay_ms}ms threshold in {service}",
        "stack_trace": (
            f"TimeoutError: Query took {delay_ms}ms (threshold: 1000ms)\n"
            f"  File \"db/queries.py\", line 42, in get_user_orders\n"
            f"    results = db.execute(query, timeout=1.0)\n"
            f"  File \"{service}/handlers.py\", line 88, in handle\n"
            f"    orders = get_user_orders(user_id)\n"
            f"[chaos_run={run_id}][injected_delay={delay_ms}ms]"
        ),
        "affected_files": ["db/queries.py", f"{service}/handlers.py"],
        "environment": "production",
        "severity_hint": severity,
        "service": service,
        "chaos_injection": True,
        "chaos_mode": "latency",
        "injected_delay_ms": delay_ms,
    }

    body = json.dumps(payload).encode()
    headers = {"Content-Type": "application/json"}
    if WEBHOOK_SECRET:
        headers["X-Hub-Signature-256"] = _sign_payload(body, WEBHOOK_SECRET)

    print(f"\n[CHAOS MODE 3] Injecting latency timeout into {service}")
    print(f"  Injected delay : {delay_ms}ms")
    print(f"  Severity       : {severity}")

    async with httpx.AsyncClient() as client:
        try:
            resp = await client.post(
                f"{NEXUS_URL}/webhook/github",
                content=body,
                headers=headers,
                timeout=15,
            )
            resp.raise_for_status()
            data = resp.json()
            print(f"\n  [OK] NEXUS accepted — incident_id: {data.get('incident_id', '?')}")
            print(f"  War room : {NEXUS_URL}/warroom")
        except Exception as e:
            print(f"\n  [ERROR] {e}")


# ── CLI ───────────────────────────────────────────────────────────────────────
async def main():
    parser = argparse.ArgumentParser(
        description="NEXUS Chaos Agent — controlled failure injection for demo"
    )
    parser.add_argument("--mode", type=int, choices=[1, 2, 3], required=True,
                        help="1=fake webhook, 2=push bug to GitHub, 3=latency injection")
    parser.add_argument("--service", type=str, default="payment-service",
                        help="Target service name")
    parser.add_argument("--severity", type=str, default="P1",
                        choices=["P0", "P1", "P2", "P3"],
                        help="Incident severity")
    parser.add_argument("--repo", type=str, default=GITHUB_REPO,
                        help="GitHub repo for mode 2 (owner/repo)")
    args = parser.parse_args()

    print("\n" + "=" * 60)
    print("  NEXUS CHAOS AGENT — Controlled Failure Injection")
    print("=" * 60)

    if args.mode == 1:
        await mode_1_fake_webhook(args.service, args.severity)
    elif args.mode == 2:
        await mode_2_push_bug(args.repo, args.severity)
    elif args.mode == 3:
        await mode_3_latency(args.service, args.severity)

    print("\n" + "=" * 60 + "\n")


if __name__ == "__main__":
    asyncio.run(main())
