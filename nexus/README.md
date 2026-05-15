# NEXUS — Autonomous Engineering Intelligence

> 5-agent autonomous pipeline that investigates and resolves production incidents end-to-end. Zero human in the loop from detection to fix.

## Architecture

NEXUS uses a **5-agent sequential→parallel pipeline** orchestrated by Temporal for crash-safety:

1. **Signal Agent** — Receives webhooks from GitHub/Sentry/Linear/Slack, deduplicates via SHA-256 hashing, classifies severity (P0–P3) and signal type using LLM
2. **Investigator Agent** — 5-node LangGraph state machine with self-critique loop: fetches context (git blame, deploys, memory recall), performs web research (Tavily + Firecrawl), generates hypothesis, critiques it adversarially, revises with confidence scoring
3. **Fix Agent** — Generates code fix via LLM, creates GitHub branch + PR, captures PR screenshot with Playwright
4. **Comms Agent** — Posts Slack Block Kit message with screenshot, creates Jira ticket with priority mapping, fires PagerDuty for P0
5. **Runbook Agent** — Updates Notion runbook, embeds incident into ChromaDB vector memory for future recall

**Flow:** Signal → Investigator → (Fix ∥ Comms ∥ Runbook)

## Tech Stack

| Layer | Technologies |
|-------|-------------|
| Orchestration | Temporal, LangGraph, FastAPI, uvicorn |
| Intelligence | LiteLLM, Tavily, Firecrawl, LlamaIndex, ChromaDB |
| Side Effects | PyGithub, Slack SDK, Jira, Playwright, Notion |
| Observability | Omium SDK, structlog, SQLite |

## Setup (5 commands)

```bash
git clone https://github.com/your-org/nexus && cd nexus
cp .env.example .env
pip install -r requirements.txt && playwright install chromium
docker run --name temporal -p 7233:7233 -p 8233:8233 temporalio/auto-setup
python -m nexus.workflows.worker &
```

## Start the System

```bash
# Terminal 1: Temporal worker
python -m nexus.workflows.worker

# Terminal 2: FastAPI server
uvicorn nexus.main:app --reload --port 8000

# Terminal 3: ngrok tunnel (for webhook testing)
ngrok http 8000
```

## Trigger the Demo

```bash
# Option 1: Use the demo endpoint
curl -X POST http://localhost:8000/demo/trigger

# Option 2: Use the demo payload fixture
curl -X POST http://localhost:8000/webhook/github \
  -H "Content-Type: application/json" \
  -d @tests/fixtures/demo_pr_payload.json
```

## Watch It Run

| Dashboard | URL |
|-----------|-----|
| Live confidence dashboard | http://localhost:8000/dashboard |
| Temporal UI | http://localhost:8233 |
| API docs | http://localhost:8000/docs |
| Health check | http://localhost:8000/health |

## Crash-Resume Demo

```bash
# 1. Trigger an incident
curl -X POST http://localhost:8000/demo/trigger

# 2. Watch Signal + Investigator start in terminal

# 3. Kill the worker mid-investigation
kill -9 $(pgrep -f worker.py)    # or Ctrl+C on Windows

# 4. Wait 5 seconds — worker is dead

# 5. Restart — Temporal resumes from last checkpoint
python -m nexus.workflows.worker

# 6. Remaining activities complete automatically
```

## What NEXUS Produces Per Incident

- ✅ 1x GitHub PR with actual code fix diff
- ✅ 1x Slack message with PR screenshot attached
- ✅ 1x Jira ticket with root cause and priority
- ✅ 1x Notion runbook page updated
- ✅ 1x ChromaDB embedding for future memory recall
- ✅ 1x Complete Omium causal trace

## Project Structure

```
nexus/
├── main.py                     # FastAPI entry point
├── config.py                   # Pydantic BaseSettings
├── workflows/
│   ├── incident_workflow.py    # Temporal workflow + activities
│   └── worker.py               # Temporal worker
├── agents/
│   ├── base_agent.py           # Base class
│   ├── signal_agent.py         # Agent 1: Classify + Deduplicate
│   ├── investigator_agent.py   # Agent 2: LangGraph reasoning
│   ├── fix_agent.py            # Agent 3: GitHub PR + Screenshot
│   ├── comms_agent.py          # Agent 4: Slack + Jira + PagerDuty
│   └── runbook_agent.py        # Agent 5: Notion + ChromaDB
├── graph/
│   └── nexus_graph.py          # LangGraph state machine
├── tools/
│   ├── github_tools.py         # PR, blame, branches
│   ├── research_tools.py       # Tavily + Firecrawl
│   ├── screenshot_tools.py     # Playwright screenshots
│   ├── slack_tools.py          # Block Kit + file upload
│   ├── jira_tools.py           # Ticket creation
│   └── notion_tools.py         # Runbook management
├── memory/
│   ├── incident_queue.py       # SQLite database
│   └── runbook_store.py        # ChromaDB vector memory
├── tracing/
│   ├── omium_wrapper.py        # @omium_span decorator
│   └── structured_logger.py    # structlog JSON config
├── dashboard/
│   └── app.py                  # Live HTML dashboard
└── tests/
    ├── test_signal.py
    ├── test_investigator.py
    └── fixtures/
        └── demo_pr_payload.json
```

## Key Features

| Feature | Description |
|---------|-------------|
| Multi-source webhooks | GitHub, Sentry, Linear, Slack with signature validation |
| SHA-256 deduplication | Same error 50x = 1 investigation + 49 skips |
| Self-critique reasoning | 2-pass hypothesis with adversarial critique loop |
| Confidence gating | ≥82% → act, <82% → retry, 3 loops + <60% → escalate |
| Crash-safe execution | Temporal replays from last checkpoint on restart |
| Vector memory recall | Future similar incidents skip research, reach 91% instantly |
| Live dashboard | Auto-refreshing confidence bars, severity badges, agent status |
| Parallel fan-out | Fix + Comms + Runbook run simultaneously |

---

*NEXUS — 5 Agents | 4 Data Sources | 4 Side-Effects | Crash-Safe | Self-Learning | Full Omium Trace*
