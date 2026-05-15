"""
NEXUS GitHub OAuth — Device Flow Authentication

Authenticates with GitHub using the Device Authorization Grant (RFC 8628).
No redirect URL or web server needed — works entirely in the terminal.

Usage:
    python -m nexus.auth.github_oauth

After authorization, the GITHUB_TOKEN is written to .env automatically.

Requirements:
    - A GitHub OAuth App with "Device Flow" enabled
    - Create one at: https://github.com/settings/applications/new
      * Application name: NEXUS Local
      * Homepage URL: http://localhost:8000
      * Callback URL: http://localhost:8000/auth/github/callback
      * Enable Device Flow: YES (checkbox in advanced settings)
    - Set GITHUB_CLIENT_ID in .env (client_secret not needed for device flow)
"""

import asyncio
import os
import sys
import time
from pathlib import Path

import httpx

# ── Config ────────────────────────────────────────────────────────────────────
ENV_PATH = Path(__file__).parent.parent.parent / ".env"
DEVICE_CODE_URL = "https://github.com/login/device/code"
TOKEN_URL = "https://github.com/login/oauth/access_token"
SCOPES = "repo,read:org"

# NEXUS public OAuth App — users can also set their own via GITHUB_CLIENT_ID
# This is a public client_id (safe to ship — device flow doesn't use client_secret)
DEFAULT_CLIENT_ID = os.getenv("GITHUB_CLIENT_ID", "")


def _update_env(key: str, value: str):
    """Write or update a key=value line in the .env file."""
    lines = []
    found = False

    if ENV_PATH.exists():
        with open(ENV_PATH, "r") as f:
            lines = f.readlines()

    new_lines = []
    for line in lines:
        if line.startswith(f"{key}="):
            new_lines.append(f"{key}={value}\n")
            found = True
        else:
            new_lines.append(line)

    if not found:
        new_lines.append(f"{key}={value}\n")

    with open(ENV_PATH, "w") as f:
        f.writelines(new_lines)

    print(f"  -> {key} written to .env")


async def run_device_flow(client_id: str):
    """Execute the GitHub Device Authorization Flow."""
    async with httpx.AsyncClient() as client:

        # Step 1: Request device code
        print("\n[1/3] Requesting device authorization from GitHub...")
        resp = await client.post(
            DEVICE_CODE_URL,
            headers={"Accept": "application/json"},
            data={"client_id": client_id, "scope": SCOPES},
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()

        if "error" in data:
            print(f"\nError: {data.get('error_description', data['error'])}")
            sys.exit(1)

        device_code = data["device_code"]
        user_code = data["user_code"]
        verification_uri = data["verification_uri"]
        expires_in = data.get("expires_in", 900)
        interval = data.get("interval", 5)

        # Step 2: Show user the code
        print("\n" + "=" * 60)
        print("  GITHUB AUTHORIZATION REQUIRED")
        print("=" * 60)
        print(f"\n  1. Open this URL in your browser:")
        print(f"     {verification_uri}")
        print(f"\n  2. Enter this code when prompted:")
        print(f"     {user_code}")
        print(f"\n  Waiting for authorization (expires in {expires_in}s)...")
        print("=" * 60)

        # Step 3: Poll for token
        deadline = time.time() + expires_in
        while time.time() < deadline:
            await asyncio.sleep(interval)

            token_resp = await client.post(
                TOKEN_URL,
                headers={"Accept": "application/json"},
                data={
                    "client_id": client_id,
                    "device_code": device_code,
                    "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                },
                timeout=15,
            )
            token_resp.raise_for_status()
            token_data = token_resp.json()

            error = token_data.get("error")
            if error == "authorization_pending":
                print("  . waiting...", end="\r")
                continue
            elif error == "slow_down":
                interval += 5
                continue
            elif error == "expired_token":
                print("\nExpired — please run this script again.")
                sys.exit(1)
            elif error == "access_denied":
                print("\nAccess denied by user.")
                sys.exit(1)
            elif error:
                print(f"\nUnexpected error: {error}")
                sys.exit(1)

            # Success
            token = token_data.get("access_token", "")
            if token:
                print(f"\n[2/3] Authorization successful!")
                print(f"  Token type : {token_data.get('token_type')}")
                print(f"  Scope      : {token_data.get('scope')}")

                # Verify token works
                print("\n[3/3] Verifying token with GitHub API...")
                me = await client.get(
                    "https://api.github.com/user",
                    headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
                    timeout=10,
                )
                me.raise_for_status()
                user = me.json()
                print(f"  Authenticated as : {user.get('login')} ({user.get('name', 'N/A')})")

                # Write to .env
                _update_env("GITHUB_TOKEN", token)

                print("\n  GITHUB_TOKEN saved to .env")
                print("  NEXUS GitHub tools are now active (PR creation, blame, deploys).")
                print()
                return token

        print("\nTimeout — authorization window expired.")
        sys.exit(1)


async def main():
    client_id = DEFAULT_CLIENT_ID
    if not client_id:
        print("\nGITHUB_CLIENT_ID not set.")
        print("\nTo use GitHub OAuth Device Flow:")
        print("  1. Go to: https://github.com/settings/applications/new")
        print("  2. Fill in:")
        print("       Application name : NEXUS Local")
        print("       Homepage URL     : http://localhost:8000")
        print("       Callback URL     : http://localhost:8000/auth/github/callback")
        print("  3. After creating, go to Advanced -> Enable Device Flow")
        print("  4. Copy the Client ID and add it to .env:")
        print("       GITHUB_CLIENT_ID=Ov23li...")
        print("  5. Re-run: python -m nexus.auth.github_oauth")
        print()
        client_id = input("Or paste your Client ID now: ").strip()
        if not client_id:
            sys.exit(1)
        _update_env("GITHUB_CLIENT_ID", client_id)

    await run_device_flow(client_id)


if __name__ == "__main__":
    asyncio.run(main())
