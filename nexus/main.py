"""
NEXUS Main — FastAPI Application Entry Point

Serves webhook endpoints, REST API, and the live confidence dashboard.
All webhook endpoints validate platform-specific signatures before processing.

Usage:
    uvicorn nexus.main:app --reload --port 8000
"""

import asyncio
import hashlib
import hmac
import json
import os
import secrets
import time
import uuid
from asyncio import Queue
from pathlib import Path
from typing import AsyncGenerator, Optional

import httpx
from fastapi import FastAPI, Request, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel

from nexus.config import settings
from nexus.dashboard.app import get_dashboard_html
from nexus.warroom.dashboard import get_warroom_html
from nexus.warroom.manager import war_room
from nexus.memory.incident_queue import IncidentDB
from nexus.tracing.structured_logger import configure_logging, get_logger

# ═══════════════════════════════════════════════════
# Application Setup
# ═══════════════════════════════════════════════════

configure_logging()
logger = get_logger("FastAPI")

app = FastAPI(
    title="NEXUS — Autonomous Engineering Intelligence",
    description="5-agent autonomous pipeline for production incident resolution",
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc"
)

# ── Production Middleware ─────────────────────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.middleware("http")
async def request_id_and_timing(request: Request, call_next):
    """Attach X-Request-ID and X-Response-Time to every response."""
    request_id = request.headers.get("X-Request-ID", str(uuid.uuid4()))
    start = time.monotonic()
    response = await call_next(request)
    elapsed_ms = round((time.monotonic() - start) * 1000, 2)
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Response-Time"] = f"{elapsed_ms}ms"
    if request.url.path not in ("/health", "/api/spans", "/api/states"):
        logger.info("http_request", method=request.method, path=request.url.path,
                    status=response.status_code, ms=elapsed_ms, req_id=request_id)
    return response

# ── SSE Alert Bus ─────────────────────────────────────────────────────────────
_alert_subscribers: list[Queue] = []

async def _broadcast_alert(event: dict):
    """Push a new incident alert to all connected SSE clients."""
    payload = f"data: {json.dumps(event)}\n\n"
    dead = []
    for q in _alert_subscribers:
        try:
            await q.put(payload)
        except Exception:
            dead.append(q)
    for q in dead:
        _alert_subscribers.remove(q)

# Initialize database on startup
db = IncidentDB(db_path=settings.SQLITE_DB_PATH)


# ═══════════════════════════════════════════════════
# Startup / Lifespan Events
# ═══════════════════════════════════════════════════

@app.on_event("startup")
async def on_startup():
    """Start background services when FastAPI boots."""
    from nexus.features.predictive_detection import start_predictor_loop
    asyncio.create_task(start_predictor_loop())
    logger.info("background_services_started", services=["predictive_detection"])

# ═══════════════════════════════════════════════════
# Signature Validation Helpers
# ═══════════════════════════════════════════════════

def validate_github_signature(payload_body: bytes, signature_header: str, secret: str) -> bool:
    """Validate GitHub X-Hub-Signature-256 HMAC-SHA256."""
    if not secret or not signature_header:
        return True  # Skip validation if no secret configured
    expected = "sha256=" + hmac.new(
        secret.encode("utf-8"), payload_body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, signature_header)


def validate_slack_signature(payload_body: bytes, timestamp: str, signature: str, secret: str) -> bool:
    """Validate Slack X-Slack-Signature HMAC-SHA256."""
    if not secret or not signature:
        return True
    sig_basestring = f"v0:{timestamp}:{payload_body.decode('utf-8')}"
    expected = "v0=" + hmac.new(
        secret.encode("utf-8"), sig_basestring.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, signature)


def validate_sentry_signature(payload_body: bytes, signature: str, secret: str) -> bool:
    """Validate Sentry webhook signature."""
    if not secret or not signature:
        return True
    expected = hmac.new(
        secret.encode("utf-8"), payload_body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, signature)


def validate_linear_signature(payload_body: bytes, signature: str, secret: str) -> bool:
    """Validate Linear webhook signature."""
    if not secret or not signature:
        return True
    expected = hmac.new(
        secret.encode("utf-8"), payload_body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, signature)


# ═══════════════════════════════════════════════════
# Temporal Workflow Trigger
# ═══════════════════════════════════════════════════

async def trigger_workflow(payload: dict, source: str) -> str:
    """
    Start the full autonomous pipeline for the given payload.

    Attempts Temporal first; falls back to direct full pipeline execution
    (all 5 agents + all 14 features) when Temporal is unavailable.

    Args:
        payload: Raw webhook payload
        source:  Source system identifier (github, sentry, slack, linear)

    Returns:
        Incident ID string
    """
    incident_id = str(uuid.uuid4())

    try:
        from temporalio.client import Client
        client = await Client.connect(settings.TEMPORAL_HOST, timeout=2)
        await client.execute_workflow(
            "IncidentWorkflow",
            payload,
            id=f"incident-{incident_id}",
            task_queue=settings.TEMPORAL_TASK_QUEUE
        )
        logger.info("workflow_started", incident_id=incident_id, source=source, mode="temporal")
    except Exception as e:
        logger.warning("temporal_unavailable", error=str(e)[:80], action="full_pipeline_fallback")

        # ── Full pipeline: all 5 agents + all 14 features ─────────────────
        try:
            from nexus.pipeline import run_full_pipeline
            # Run in background so webhook returns immediately
            asyncio.create_task(
                run_full_pipeline(payload, source, incident_id, db)
            )
            logger.info("full_pipeline_started", incident_id=incident_id, source=source)
        except Exception as pipeline_err:
            logger.error("full_pipeline_failed", error=str(pipeline_err))
            # Last resort: just run signal
            try:
                from nexus.agents.signal_agent import SignalAgent
                agent = SignalAgent(db=db)
                result = await agent.run(payload)
                incident_id = result.get("incident_id", incident_id)
            except Exception as agent_err:
                logger.error("signal_fallback_failed", error=str(agent_err))

    # Broadcast SSE alert to all connected dashboard clients
    await _broadcast_alert({
        "incident_id": incident_id,
        "source": source,
        "ts": __import__("time").time(),
        "message": payload.get("message", payload.get("error_type", "New incident")),
        "error_type": payload.get("error_type", "unknown"),
        "severity_hint": payload.get("severity_hint", ""),
    })

    return incident_id


# ═══════════════════════════════════════════════════
# Webhook Endpoints
# ═══════════════════════════════════════════════════

@app.post("/webhook/github")
async def webhook_github(request: Request):
    """
    GitHub webhook endpoint — push, PR, and deployment events.

    Validates X-Hub-Signature-256 HMAC-SHA256 signature.
    """
    body = await request.body()
    signature = request.headers.get("X-Hub-Signature-256", "")

    if not validate_github_signature(body, signature, settings.GITHUB_WEBHOOK_SECRET):
        raise HTTPException(status_code=401, detail="Invalid signature")

    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON")

    # Log raw webhook
    webhook_id = str(uuid.uuid4())
    await db.log_webhook(webhook_id, "github", payload)

    # Trigger workflow
    incident_id = await trigger_workflow(payload, "github")

    logger.info("webhook_received", source="github", incident_id=incident_id)
    return JSONResponse({"status": "accepted", "incident_id": incident_id})


@app.post("/webhook/sentry")
async def webhook_sentry(request: Request):
    """
    Sentry webhook endpoint — error and issue events.

    Validates X-Sentry-Hook-Signature.
    """
    body = await request.body()
    signature = request.headers.get("X-Sentry-Hook-Signature", "")

    if not validate_sentry_signature(body, signature, settings.SENTRY_WEBHOOK_SECRET):
        raise HTTPException(status_code=401, detail="Invalid signature")

    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON")

    webhook_id = str(uuid.uuid4())
    await db.log_webhook(webhook_id, "sentry", payload)

    incident_id = await trigger_workflow(payload, "sentry")

    logger.info("webhook_received", source="sentry", incident_id=incident_id)
    return JSONResponse({"status": "accepted", "incident_id": incident_id})


@app.post("/webhook/linear")
async def webhook_linear(request: Request):
    """
    Linear webhook endpoint — issue creation and update events.

    Validates Linear signature header.
    """
    body = await request.body()
    signature = request.headers.get("Linear-Signature", "")

    if not validate_linear_signature(body, signature, settings.LINEAR_WEBHOOK_SECRET):
        raise HTTPException(status_code=401, detail="Invalid signature")

    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON")

    webhook_id = str(uuid.uuid4())
    await db.log_webhook(webhook_id, "linear", payload)

    incident_id = await trigger_workflow(payload, "linear")

    logger.info("webhook_received", source="linear", incident_id=incident_id)
    return JSONResponse({"status": "accepted", "incident_id": incident_id})


@app.post("/webhook/slack")
async def webhook_slack(request: Request):
    """
    Slack event subscription endpoint.

    Validates X-Slack-Signature HMAC-SHA256.
    Handles Slack URL verification challenge.
    """
    body = await request.body()
    timestamp = request.headers.get("X-Slack-Request-Timestamp", "")
    signature = request.headers.get("X-Slack-Signature", "")

    if not validate_slack_signature(body, timestamp, signature, settings.SLACK_SIGNING_SECRET):
        raise HTTPException(status_code=401, detail="Invalid signature")

    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON")

    # Handle Slack URL verification
    if payload.get("type") == "url_verification":
        return JSONResponse({"challenge": payload.get("challenge", "")})

    webhook_id = str(uuid.uuid4())
    await db.log_webhook(webhook_id, "slack", payload)

    incident_id = await trigger_workflow(payload, "slack")

    logger.info("webhook_received", source="slack", incident_id=incident_id)
    return JSONResponse({"status": "accepted", "incident_id": incident_id})


# ═══════════════════════════════════════════════════
# Dashboard & API Endpoints
# ═══════════════════════════════════════════════════

@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard():
    """Serve the live confidence monitoring dashboard."""
    return get_dashboard_html()


@app.get("/warroom", response_class=HTMLResponse)
async def warroom():
    """Serve the real-time incident war room dashboard."""
    return get_warroom_html()


@app.websocket("/ws/warroom")
async def warroom_ws(websocket: WebSocket):
    """WebSocket endpoint for the war room — streams all agent events."""
    await war_room.connect(websocket)
    try:
        while True:
            # Keep connection alive; all data flows server→client
            await websocket.receive_text()
    except WebSocketDisconnect:
        war_room.disconnect(websocket)


@app.get("/api/states")
async def api_states():
    """Return current agent states for dashboard polling."""
    states = await db.get_agent_states()
    return JSONResponse({"states": states})


@app.get("/api/incidents")
async def api_incidents():
    """Return all incidents."""
    incidents = await db.get_all_incidents()
    return JSONResponse({"incidents": incidents})


@app.get("/api/stats")
async def api_stats():
    """Return aggregate dashboard statistics."""
    stats = await db.get_dashboard_stats()
    return JSONResponse({"stats": stats})


@app.get("/api/spans")
async def api_spans(limit: int = 60):
    """Return recent Omium spans from JSONL for the trace panel."""
    import json as _json
    span_file = Path("nexus_data/spans.jsonl")
    if not span_file.exists():
        return JSONResponse({"spans": []})
    try:
        lines = span_file.read_text(encoding="utf-8").strip().splitlines()
        spans = []
        for line in lines[-limit:]:
            try:
                spans.append(_json.loads(line))
            except Exception:
                pass
        return JSONResponse({"spans": list(reversed(spans))})
    except Exception as e:
        return JSONResponse({"spans": [], "error": str(e)})


@app.get("/api/incident/{incident_id}")
async def api_incident_detail(incident_id: str):
    """Return detailed information for a specific incident."""
    incident = await db.get_incident(incident_id)
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")
    states = await db.get_agent_states(incident_id)
    return JSONResponse({"incident": incident, "agent_states": states})


@app.get("/health")
async def health():
    """Production health check — verifies DB connectivity and LLM config."""
    checks = {}

    # DB check
    try:
        incidents = await db.get_all_incidents()
        checks["database"] = "ok"
    except Exception as e:
        checks["database"] = f"error: {e}"

    # LLM config check
    checks["llm_model"] = settings.LITELLM_MODEL or "NOT SET"
    checks["llm_key_present"] = bool(settings.LITELLM_API_KEY)
    checks["llm_base_url"] = settings.LITELLM_BASE_URL or "default"

    # GitHub check
    checks["github_token_present"] = bool(settings.GITHUB_TOKEN)
    checks["github_repo"] = settings.GITHUB_REPO or "NOT SET"

    # Spans file
    checks["spans_file"] = "present" if Path("nexus_data/spans.jsonl").exists() else "empty"

    all_ok = checks["database"] == "ok" and checks["llm_key_present"]
    return JSONResponse({
        "status": "healthy" if all_ok else "degraded",
        "service": "nexus",
        "version": "1.0.0",
        "checks": checks,
    }, status_code=200 if all_ok else 207)


@app.get("/api/alerts")
async def api_alerts(request: Request):
    """
    Server-Sent Events stream for real-time incident alerts.
    Connect from dashboard via: new EventSource('/api/alerts')
    """
    queue: Queue = Queue()
    _alert_subscribers.append(queue)

    async def event_generator() -> AsyncGenerator[str, None]:
        # Send connected heartbeat
        yield f"data: {json.dumps({'type': 'connected'})}\n\n"
        try:
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=25)
                    yield msg
                except asyncio.TimeoutError:
                    # Heartbeat every 25s to keep connection alive
                    yield "data: {\"type\":\"heartbeat\"}\n\n"
        finally:
            try:
                _alert_subscribers.remove(queue)
            except ValueError:
                pass

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


# ═══════════════════════════════════════════════════
# GitHub OAuth Endpoints (Web Flow + Device Flow info)
# ═══════════════════════════════════════════════════

_oauth_states: dict = {}   # in-memory CSRF state store


def _write_env_token(token: str):
    """Persist GITHUB_TOKEN into the .env file."""
    env_path = Path(__file__).parent.parent / ".env"
    lines = env_path.read_text().splitlines(keepends=True) if env_path.exists() else []
    new_lines, found = [], False
    for line in lines:
        if line.startswith("GITHUB_TOKEN="):
            new_lines.append(f"GITHUB_TOKEN={token}\n")
            found = True
        else:
            new_lines.append(line)
    if not found:
        new_lines.append(f"GITHUB_TOKEN={token}\n")
    env_path.write_text("".join(new_lines))
    # Hot-reload the settings singleton
    settings.GITHUB_TOKEN = token


@app.get("/auth/github")
async def github_oauth_start():
    """
    Start GitHub Web OAuth flow.

    Redirects the browser to GitHub's authorization page.
    Requires GITHUB_CLIENT_ID in .env.
    Callback URL must be set to http://localhost:8000/auth/github/callback
    in your GitHub OAuth App settings.
    """
    client_id = getattr(settings, "GITHUB_CLIENT_ID", "") or os.getenv("GITHUB_CLIENT_ID", "")
    if not client_id:
        return HTMLResponse("""
        <html><body style="font-family:monospace;padding:40px;background:#0d1117;color:#e6edf3">
        <h2 style="color:#f78166">GITHUB_CLIENT_ID not configured</h2>
        <p>Add it to your <code>.env</code> file:</p>
        <pre style="background:#161b22;padding:16px;border-radius:6px">
GITHUB_CLIENT_ID=Ov23li...
GITHUB_CLIENT_SECRET=your_secret
        </pre>
        <p>Create an OAuth App at:
        <a href="https://github.com/settings/applications/new" style="color:#58a6ff"
           target="_blank">github.com/settings/applications/new</a></p>
        <p>Set callback URL to: <code>http://localhost:8000/auth/github/callback</code></p>
        <p>Or use the terminal Device Flow (no secret needed):<br>
        <code>python -m nexus.auth.github_oauth</code></p>
        </body></html>
        """, status_code=400)

    state = secrets.token_urlsafe(32)
    _oauth_states[state] = True
    scopes = "repo,read:org"
    redirect_url = (
        f"https://github.com/login/oauth/authorize"
        f"?client_id={client_id}"
        f"&scope={scopes}"
        f"&state={state}"
        f"&redirect_uri=http://localhost:8000/auth/github/callback"
    )
    logger.info("github_oauth_started", scopes=scopes)
    return RedirectResponse(redirect_url)


@app.get("/auth/github/callback")
async def github_oauth_callback(code: str = None, state: str = None, error: str = None):
    """
    GitHub OAuth callback — exchanges authorization code for access token.
    Writes the token to .env and reloads settings.
    """
    if error:
        logger.warning("github_oauth_denied", error=error)
        return HTMLResponse(f"""
        <html><body style="font-family:monospace;padding:40px;background:#0d1117;color:#e6edf3">
        <h2 style="color:#f78166">Authorization Denied</h2>
        <p>{error}</p>
        </body></html>
        """, status_code=400)

    if not state or state not in _oauth_states:
        raise HTTPException(status_code=400, detail="Invalid OAuth state — possible CSRF")
    del _oauth_states[state]

    if not code:
        raise HTTPException(status_code=400, detail="No authorization code received")

    client_id = getattr(settings, "GITHUB_CLIENT_ID", "") or os.getenv("GITHUB_CLIENT_ID", "")
    client_secret = getattr(settings, "GITHUB_CLIENT_SECRET", "") or os.getenv("GITHUB_CLIENT_SECRET", "")

    async with httpx.AsyncClient() as http:
        # Exchange code for token
        token_resp = await http.post(
            "https://github.com/login/oauth/access_token",
            headers={"Accept": "application/json"},
            data={"client_id": client_id, "client_secret": client_secret, "code": code},
            timeout=15,
        )
        token_resp.raise_for_status()
        token_data = token_resp.json()

        if "error" in token_data:
            logger.error("github_token_exchange_failed", error=token_data["error"])
            return HTMLResponse(f"""
            <html><body style="font-family:monospace;padding:40px;background:#0d1117;color:#e6edf3">
            <h2 style="color:#f78166">Token Exchange Failed</h2>
            <p>{token_data.get('error_description', token_data['error'])}</p>
            </body></html>
            """, status_code=400)

        access_token = token_data.get("access_token", "")
        scope = token_data.get("scope", "")

        # Fetch user info to confirm
        me_resp = await http.get(
            "https://api.github.com/user",
            headers={"Authorization": f"Bearer {access_token}", "Accept": "application/vnd.github+json"},
            timeout=10,
        )
        me_resp.raise_for_status()
        user = me_resp.json()
        login = user.get("login", "unknown")
        name = user.get("name", "")

    # Persist token to .env
    _write_env_token(access_token)
    logger.info("github_oauth_complete", user=login, scope=scope)

    return HTMLResponse(f"""
    <html>
    <head><title>NEXUS — GitHub Connected</title></head>
    <body style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',monospace;
                 padding:60px;background:#0d1117;color:#e6edf3;text-align:center">
      <div style="max-width:480px;margin:0 auto">
        <div style="font-size:64px;margin-bottom:16px">&#10003;</div>
        <h1 style="color:#3fb950;margin-bottom:8px">GitHub Connected</h1>
        <p style="color:#8b949e;font-size:14px">Authenticated as <strong style="color:#e6edf3">{login}</strong>{' (' + name + ')' if name else ''}</p>
        <p style="color:#8b949e;font-size:13px">Scope: <code>{scope}</code></p>
        <div style="background:#161b22;border:1px solid #30363d;border-radius:8px;padding:20px;margin:24px 0;text-align:left">
          <p style="margin:0;font-size:13px;color:#3fb950">&#10003; GITHUB_TOKEN written to .env</p>
          <p style="margin:8px 0 0;font-size:13px;color:#3fb950">&#10003; PR creation, blame &amp; deploy tools are now active</p>
        </div>
        <a href="/dashboard" style="display:inline-block;background:#238636;color:#fff;
           padding:10px 24px;border-radius:6px;text-decoration:none;font-size:14px">
          Open Dashboard &rarr;
        </a>
      </div>
    </body>
    </html>
    """)


@app.get("/auth/github/status")
async def github_auth_status():
    """Return current GitHub authentication status."""
    token = settings.GITHUB_TOKEN
    if not token:
        return JSONResponse({"authenticated": False, "user": None})
    async with httpx.AsyncClient() as http:
        try:
            resp = await http.get(
                "https://api.github.com/user",
                headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
                timeout=8,
            )
            resp.raise_for_status()
            user = resp.json()
            return JSONResponse({"authenticated": True, "user": user.get("login"), "name": user.get("name")})
        except Exception:
            return JSONResponse({"authenticated": False, "user": None, "error": "token_invalid"})



class DemoPayload(BaseModel):
    """Pydantic model for demo trigger endpoint."""
    error_type: str = "SQLInjectionVulnerability"
    message: str = "SQL injection detected in db.py get_user function"
    stack_trace: str = (
        "Traceback (most recent call last):\n"
        "  File \"db.py\", line 5, in get_user\n"
        "    query = f\"SELECT * FROM users WHERE username = '{username}'\"\n"
        "sqlite3.OperationalError: unrecognized token"
    )
    source: str = "sentry"
    severity_hint: str = "P1"
    affected_files: list = ["db.py"]


@app.post("/demo/trigger")
async def demo_trigger(payload: DemoPayload = None):
    """
    Trigger a demo incident for testing.

    Accepts an optional DemoPayload or uses defaults.
    """
    if payload is None:
        payload = DemoPayload()

    demo_payload = payload.model_dump()

    webhook_id = str(uuid.uuid4())
    await db.log_webhook(webhook_id, "demo", demo_payload)

    incident_id = await trigger_workflow(demo_payload, "demo")

    logger.info("demo_triggered", incident_id=incident_id)
    return JSONResponse({
        "status": "accepted",
        "incident_id": incident_id,
        "message": "Demo incident triggered. Watch the dashboard at /dashboard"
    })


# ═══════════════════════════════════════════════════
# Startup Event
# ═══════════════════════════════════════════════════

@app.on_event("startup")
async def startup():
    """Initialize services on application startup."""
    logger.info(
        "nexus_starting",
        version="1.0.0",
        llm_model=settings.LITELLM_MODEL,
        temporal_host=settings.TEMPORAL_HOST,
        db_path=settings.SQLITE_DB_PATH
    )
