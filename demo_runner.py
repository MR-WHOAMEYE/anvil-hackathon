"""
NEXUS Demo Runner — Direct Pipeline Execution

Runs the full 5-agent pipeline using real LLM calls via NVIDIA NIM.
A fresh UUID is injected into the payload each run to bypass deduplication.
"""

import asyncio
import json
import os
import uuid

from nexus.memory.incident_queue import IncidentDB
from nexus.agents.signal_agent import SignalAgent
from nexus.agents.investigator_agent import InvestigatorAgent
from nexus.agents.fix_agent import FixAgent
from nexus.agents.comms_agent import CommsAgent
from nexus.agents.runbook_agent import RunbookAgent
from nexus.tracing.structured_logger import configure_logging, get_logger

logger = get_logger("DemoRunner")


async def run_demo():
    configure_logging()
    db = IncidentDB()
    run_id = str(uuid.uuid4())

    # Fresh payload — run_id is embedded in the stack trace so the SHA-256
    # dedup hash is unique every run and never blocked as a duplicate.
    payload = {
        "source": "sentry",
        "error_type": "ValueError",
        "stack_trace": (
            f"ValueError: invalid literal for int() with base 10: 'abc' [run={run_id}]\n"
            "  File \"app/api/users.py\", line 42 in get_user\n"
            "  File \"app/api/users.py\", line 17 in handle_request\n"
            "  File \"app/server.py\", line 88 in dispatch"
        ),
        "affected_files": ["app/api/users.py"],
        "message": "Production ValueError in get_user — failing to parse user_id from query param",
        "environment": "production",
        "release": "v2.4.1",
    }

    print("\n" + "="*60)
    print("  NEXUS — AUTONOMOUS ENGINEERING INTELLIGENCE PLATFORM")
    print("  5-Agent Pipeline Demo (NVIDIA NIM)")
    print("="*60 + "\n")

    # ── Agent 1: Signal ───────────────────────────────────────────
    print("[Agent 1/5] Signal Agent — classify & deduplicate...")
    signal_agent = SignalAgent(db=db)
    signal_state = await signal_agent.run(payload)
    print(f"  signal_type : {signal_state['signal_type']}")
    print(f"  severity    : {signal_state['severity']}")
    print(f"  incident_id : {signal_state['incident_id']}")

    if not signal_state["should_investigate"]:
        print("  [SKIPPED] Duplicate incident — already being handled.")
        return

    # ── Agent 2: Investigator (LangGraph) ─────────────────────────
    print("\n[Agent 2/5] Investigator Agent — LangGraph reasoning loop...")
    investigator = InvestigatorAgent(db=db)
    investigation = await investigator.run(signal_state)
    print(f"  confidence  : {investigation['confidence']:.2f}")
    print(f"  action      : {investigation['action']}")
    print(f"  hypothesis  : {investigation['hypothesis']}")

    # ── Agent 3: Fix ──────────────────────────────────────────────
    print("\n[Agent 3/5] Fix Agent — generate code fix & open PR...")
    fix_agent = FixAgent(db=db)
    fix_result = await fix_agent.run(investigation)
    print(f"  pr_url      : {fix_result.get('pr_url') or 'N/A (no GitHub token)'}")

    # ── Agent 4: Comms ────────────────────────────────────────────
    print("\n[Agent 4/5] Comms Agent — Slack / Jira / PagerDuty...")
    comms_agent = CommsAgent(db=db)
    comms_result = await comms_agent.run(investigation, fix_result)
    print(f"  slack_ts    : {comms_result.get('slack_ts') or 'N/A (no Slack token)'}")
    print(f"  jira_key    : {comms_result.get('jira_key') or 'N/A (no Jira config)'}")

    # ── Agent 5: Runbook ──────────────────────────────────────────
    print("\n[Agent 5/5] Runbook Agent — Notion page & memory embed...")
    runbook_agent = RunbookAgent(db=db)
    runbook_result = await runbook_agent.run(investigation, fix_result)
    print(f"  notion_page : {runbook_result.get('notion_page_id') or 'N/A (no Notion token)'}")

    print("\n" + "="*60)
    print("  PIPELINE COMPLETE")
    print(f"  Dashboard   : http://localhost:8000/dashboard")
    print(f"  Incident ID : {signal_state['incident_id']}")
    print("="*60 + "\n")


if __name__ == "__main__":
    asyncio.run(run_demo())
