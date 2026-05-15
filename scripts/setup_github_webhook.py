"""
scripts/setup_github_webhook.py

Registers the NEXUS webhook on your GitHub repository so that push,
PR, and CI events fire the NEXUS pipeline automatically.

Usage:
    python scripts/setup_github_webhook.py

Requires in .env:
    GITHUB_TOKEN      - Personal Access Token with repo scope (or OAuth token)
    GITHUB_REPO       - owner/repo  e.g. thasu6786/anvil-hackathon
    NEXUS_PUBLIC_URL  - Public URL where NEXUS is reachable (e.g. ngrok URL)
    GITHUB_WEBHOOK_SECRET - Shared HMAC secret (auto-generated if not set)
"""

import asyncio
import os
import secrets
import sys
from pathlib import Path

import httpx
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent.parent / ".env")

GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "")
GITHUB_REPO  = os.getenv("GITHUB_REPO", "")
NEXUS_URL    = os.getenv("NEXUS_PUBLIC_URL", "http://localhost:8000")
WEBHOOK_SECRET = os.getenv("GITHUB_WEBHOOK_SECRET", "")

EVENTS = ["push", "pull_request", "check_run", "check_suite", "workflow_run"]


def _update_env(key: str, value: str):
    env_path = Path(__file__).parent.parent / ".env"
    lines = env_path.read_text(encoding="utf-8").splitlines(keepends=True) if env_path.exists() else []
    new_lines, found = [], False
    for line in lines:
        if line.startswith(f"{key}="):
            new_lines.append(f"{key}={value}\n")
            found = True
        else:
            new_lines.append(line)
    if not found:
        new_lines.append(f"{key}={value}\n")
    env_path.write_text("".join(new_lines), encoding="utf-8")
    print(f"  -> {key} written to .env")


async def main():
    if not GITHUB_TOKEN:
        print("ERROR: GITHUB_TOKEN not set. Run 'python -m nexus.auth.github_oauth' first.")
        sys.exit(1)

    if not GITHUB_REPO:
        repo = input("Enter GitHub repo (owner/repo): ").strip()
        if not repo:
            sys.exit(1)
        _update_env("GITHUB_REPO", repo)
    else:
        repo = GITHUB_REPO

    webhook_secret = WEBHOOK_SECRET
    if not webhook_secret:
        webhook_secret = secrets.token_hex(32)
        _update_env("GITHUB_WEBHOOK_SECRET", webhook_secret)
        print(f"  Generated new GITHUB_WEBHOOK_SECRET")

    nexus_url = NEXUS_URL
    if nexus_url == "http://localhost:8000":
        print("\n  WARNING: NEXUS_PUBLIC_URL is localhost — GitHub cannot reach it.")
        print("  Use ngrok: ngrok http 8000")
        print("  Then set NEXUS_PUBLIC_URL=https://your-ngrok-url.ngrok.io in .env")
        override = input("  Override URL now (or press Enter to continue with localhost): ").strip()
        if override:
            nexus_url = override.rstrip("/")
            _update_env("NEXUS_PUBLIC_URL", nexus_url)

    webhook_url = f"{nexus_url}/webhook/github"

    headers = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    async with httpx.AsyncClient() as client:
        # Check existing webhooks
        print(f"\nChecking existing webhooks on {repo}...")
        list_resp = await client.get(
            f"https://api.github.com/repos/{repo}/hooks",
            headers=headers, timeout=10
        )
        if list_resp.status_code == 404:
            print("ERROR: Repo not found or no access. Check GITHUB_REPO and token scopes.")
            sys.exit(1)
        list_resp.raise_for_status()
        existing = list_resp.json()

        for hook in existing:
            if hook.get("config", {}).get("url", "") == webhook_url:
                print(f"  Webhook already exists (id={hook['id']}) — updating events...")
                patch = await client.patch(
                    f"https://api.github.com/repos/{repo}/hooks/{hook['id']}",
                    headers=headers,
                    json={"events": EVENTS, "active": True},
                    timeout=10
                )
                patch.raise_for_status()
                print(f"  Updated. Events: {EVENTS}")
                return

        # Create new webhook
        print(f"  Creating webhook -> {webhook_url}")
        create_resp = await client.post(
            f"https://api.github.com/repos/{repo}/hooks",
            headers=headers,
            json={
                "name": "web",
                "active": True,
                "events": EVENTS,
                "config": {
                    "url": webhook_url,
                    "content_type": "json",
                    "secret": webhook_secret,
                    "insecure_ssl": "0",
                },
            },
            timeout=10,
        )
        if create_resp.status_code == 422:
            print(f"  ERROR: {create_resp.json()}")
            sys.exit(1)
        create_resp.raise_for_status()
        hook = create_resp.json()

    print(f"\n  Webhook created (id={hook['id']})")
    print(f"  URL    : {webhook_url}")
    print(f"  Events : {EVENTS}")
    print(f"\n  NEXUS will now receive alerts for every push/PR/CI event on {repo}")
    print(f"  Dashboard: http://localhost:8000/dashboard")


if __name__ == "__main__":
    asyncio.run(main())
