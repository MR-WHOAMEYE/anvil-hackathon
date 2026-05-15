# NEXUS — Autonomous Engineering Intelligence Platform

[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688.svg)](https://fastapi.tiangolo.com)
[![LangGraph](https://img.shields.io/badge/LangGraph-0.2-purple.svg)](https://langchain-ai.github.io/langgraph)
[![NVIDIA NIM](https://img.shields.io/badge/LLM-NVIDIA%20NIM-76b900.svg)](https://build.nvidia.com)

> **Autonomous incident resolution. Zero human intervention. Production-grade.**

NEXUS is a 5-agent autonomous pipeline that monitors your engineering stack and
responds to production incidents without human intervention — detecting, investigating,
fixing, notifying, and learning, all within minutes of first signal.

---

## Demo (5 minutes)

```powershell
# 1. Start the server
.\start.ps1

# 2. Open the War Room dashboard (WebSocket live monitoring)
start http://localhost:8000/warroom

# 3. Open the main dashboard
start http://localhost:8000/dashboard

# 4. Trigger a P1 incident (Chaos Agent, no GitHub needed)
python chaos_agent.py --mode 1 --service payment-service --severity P1

# Watch the war room: 5 agent cards animate in sequence,
# confidence meter rises from 0% to 85%+, fix PR opens automatically.
```

---

## Architecture

```
Signal     (classify, route, deduplicate)
    │
    ▼
Investigator  (LangGraph reasoning loop: fetch_context → reason → critique → revise)
    │                   ↑ memory_retrieval (ChromaDB past incidents)
    ▼
Blast Radius  (LLM estimates affected services + ₹/min revenue loss)
    │
    ▼
Fix Agent     (generate patch → open GitHub PR if confidence ≥ 0.82)
    │
    ├──→ Comms Agent    (Slack + Jira + Voice call for P1)
    ├──→ Runbook Agent  (Notion runbook update with lessons-learned)
    └──→ Rollback Agent (revert if PR unreviewed after 10 min)
```

---

## Quickstart

### Prerequisites

- Python 3.11+
- pip packages: `pip install -r nexus/requirements.txt`
- Playwright browsers: `playwright install chromium`

### Environment Setup

```bash
cp .env.example .env
# Edit .env with your keys (minimum: LITELLM_API_KEY, LITELLM_BASE_URL)
```

### Minimum `.env` for local demo

```env
LITELLM_MODEL=openai/meta/llama-3.3-70b-instruct
LITELLM_BASE_URL=https://integrate.api.nvidia.com/v1
LITELLM_API_KEY=nvapi-...
GITHUB_TOKEN=ghp_...
GITHUB_REPO=owner/repo
```

### Run

```powershell
.\start.ps1
# OR
python -m uvicorn nexus.main:app --reload --port 8000
```

### Register GitHub Webhook (production)

```bash
# Set NEXUS_PUBLIC_URL in .env to your ngrok/tunnel URL first
python scripts/setup_github_webhook.py
```

---

## URLs

| URL | Description |
|---|---|
| `http://localhost:8000/dashboard` | Main incident dashboard (polling) |
| `http://localhost:8000/warroom`   | Live agent war room (WebSocket) |
| `http://localhost:8000/health`    | Production health check |
| `http://localhost:8000/docs`      | FastAPI Swagger UI |
| `http://localhost:8000/auth/github` | GitHub OAuth start |

---

## Chaos Agent (Demo Trigger)

```bash
# Mode 1: Fake webhook (instant, no GitHub needed)
python chaos_agent.py --mode 1 --service payment-service --severity P1

# Mode 2: Push real bug to GitHub (triggers actual CI)
python chaos_agent.py --mode 2 --repo owner/repo --severity P1

# Mode 3: Latency injection webhook
python chaos_agent.py --mode 3 --service api-gateway --severity P2
```

---

## 14 Production Features

| # | Feature | File |
|---|---|---|
| F01 | Predictive Incident Detection (15-min cron) | `nexus/features/predictive_detection.py` |
| F02 | Blast Radius Estimator | `nexus/features/blast_radius.py` |
| F03 | Autonomous Rollback Decision Agent | `nexus/features/rollback_agent.py` |
| F04 | Incident Memory (ChromaDB + LlamaIndex) | `nexus/features/incident_memory.py` |
| F05 | Runbook Auto-Improvement Loop | `nexus/features/runbook_improvement.py` |
| F06 | On-Call Engineer Skill Profiling | `nexus/features/engineer_profiling.py` |
| F07 | Live Incident War Room (WebSocket) | `nexus/warroom/` |
| F08 | Playwright Evidence PDF | `nexus/features/evidence_pdf.py` |
| F09 | Twilio Voice Incident Briefing | `nexus/features/voice_briefing.py` |
| F10 | Multi-Repo Intelligence | `nexus/features/multi_repo.py` |
| F11 | Autonomous SLA Tracker | `nexus/features/sla_tracker.py` |
| F12 | Chaos Agent (3 injection modes) | `chaos_agent.py` |
| F13 | Confidence Score Timeline in Omium | `nexus/tracing/omium_wrapper.py` |
| F14 | Causal Incident Graph in Omium | `nexus/features/causal_graph.py` |

---

## Webhook Endpoints

| Endpoint | Source | Auth |
|---|---|---|
| `POST /webhook/github` | GitHub, CI failures | HMAC-SHA256 |
| `POST /webhook/sentry`  | Sentry error alerts | Sentry signature |
| `POST /webhook/slack`   | Slack events | Slack signing secret |
| `POST /webhook/linear`  | Linear issues | Header token |

---

## Test App

`test_app/` is a deliberately buggy Flask application with 5 real vulnerabilities
(ValueError, SQL injection, ZeroDivisionError, missing auth, no input validation).
Push to this folder → GitHub Actions runs pytest → 8 tests fail → NEXUS receives
the CI failure webhook → full pipeline fires → alert appears on dashboard.

```bash
# Run tests locally to verify bugs:
python -m pytest test_app/tests/ -v
```

---

## Project Structure

```
anvil-hackathon/
├── nexus/
│   ├── main.py                    FastAPI app, all endpoints
│   ├── config.py                  All settings via pydantic-settings
│   ├── agents/                    5 core agents
│   │   ├── signal_agent.py
│   │   ├── investigator_agent.py
│   │   ├── fix_agent.py
│   │   ├── comms_agent.py
│   │   └── runbook_agent.py
│   ├── features/                  14 hackathon features
│   │   ├── blast_radius.py
│   │   ├── causal_graph.py
│   │   ├── engineer_profiling.py
│   │   ├── evidence_pdf.py
│   │   ├── incident_memory.py
│   │   ├── multi_repo.py
│   │   ├── predictive_detection.py
│   │   ├── rollback_agent.py
│   │   ├── runbook_improvement.py
│   │   ├── sla_tracker.py
│   │   └── voice_briefing.py
│   ├── warroom/                   WebSocket war room
│   │   ├── manager.py
│   │   └── dashboard.py
│   ├── graph/                     LangGraph state machine
│   ├── memory/                    SQLite incident store
│   ├── tools/                     GitHub, Slack, Jira tools
│   └── tracing/                   Omium + structlog
├── test_app/                      Monitored test application
│   ├── app.py                     Buggy Flask app
│   └── tests/test_app.py          8 failing tests
├── scripts/
│   └── setup_github_webhook.py    Webhook registration
├── .github/workflows/
│   └── test_app_ci.yml            CI → NEXUS webhook on failure
├── chaos_agent.py                 3-mode chaos injection CLI
├── demo_runner.py                 Direct pipeline runner
├── start.ps1                      Production startup
├── .env.example                   All env vars documented
└── .gitignore
```

---

## Security

- All webhook endpoints validate HMAC-SHA256 signatures
- GitHub OAuth with CSRF protection (state token)
- All secrets via `.env` — never hardcoded
- `.gitignore` excludes `.env`, `nexus_data/`, evidence PDFs