"""
NEXUS Temporal Workflow — Crash-Safe Incident Orchestration

Defines the IncidentWorkflow with sequential (Signal → Investigator) then
parallel fan-out (Fix + Comms + Runbook) execution pattern.

Temporal persists activity results — kill the worker, restart it, and
Temporal replays from the last completed activity checkpoint.
"""

import asyncio
from datetime import timedelta
from typing import Dict, Any

from temporalio import workflow, activity
from temporalio.common import RetryPolicy

from nexus.tracing.structured_logger import get_logger

logger = get_logger("IncidentWorkflow")


# ═══════════════════════════════════════════════════
# Activity Definitions
# ═══════════════════════════════════════════════════

@activity.defn(name="signal_activity")
async def signal_activity(payload: dict) -> dict:
    """
    Temporal activity wrapping the Signal Agent.

    Args:
        payload: Raw webhook payload

    Returns:
        SignalState dict
    """
    from nexus.agents.signal_agent import SignalAgent
    agent = SignalAgent()
    result = await agent.run(payload)
    return dict(result)


@activity.defn(name="investigator_activity")
async def investigator_activity(signal_state: dict) -> dict:
    """
    Temporal activity wrapping the Investigator Agent.

    Args:
        signal_state: Output from Signal Agent

    Returns:
        InvestigationResult dict
    """
    from nexus.agents.investigator_agent import InvestigatorAgent
    agent = InvestigatorAgent()
    result = await agent.run(signal_state)
    return dict(result)


@activity.defn(name="fix_activity")
async def fix_activity(investigation: dict) -> dict:
    """
    Temporal activity wrapping the Fix Agent.

    Args:
        investigation: InvestigationResult from Investigator

    Returns:
        FixResult dict
    """
    from nexus.agents.fix_agent import FixAgent
    agent = FixAgent()
    result = await agent.run(investigation)
    return dict(result)


@activity.defn(name="comms_activity")
async def comms_activity(investigation: dict) -> dict:
    """
    Temporal activity wrapping the Comms Agent.

    Args:
        investigation: InvestigationResult from Investigator

    Returns:
        CommsResult dict
    """
    from nexus.agents.comms_agent import CommsAgent
    agent = CommsAgent()
    result = await agent.run(investigation)
    return dict(result)


@activity.defn(name="runbook_activity")
async def runbook_activity(investigation: dict) -> dict:
    """
    Temporal activity wrapping the Runbook Agent.

    Args:
        investigation: InvestigationResult from Investigator

    Returns:
        RunbookResult dict
    """
    from nexus.agents.runbook_agent import RunbookAgent
    agent = RunbookAgent()
    result = await agent.run(investigation)
    return dict(result)


# ═══════════════════════════════════════════════════
# Workflow Definition
# ═══════════════════════════════════════════════════

@workflow.defn(name="IncidentWorkflow")
class IncidentWorkflow:
    """
    Crash-safe incident resolution workflow.

    Execution pattern:
        Phase 1 (Sequential): Signal → must complete before investigation
        Phase 2 (Sequential): Investigator → must complete before fan-out
        Phase 3 (Parallel): Fix + Comms + Runbook run simultaneously

    Temporal persists activity results. Kill the worker at any point,
    restart it, and Temporal replays from the last checkpoint.
    """

    @workflow.run
    async def run(self, payload: dict) -> dict:
        """
        Execute the full incident resolution pipeline.

        Args:
            payload: Raw webhook payload dict

        Returns:
            Dict with final status, incident_id, pr_url, jira_key
        """
        # ─── Phase 1: Signal Classification (Sequential) ───
        signal_result = await workflow.execute_activity(
            signal_activity,
            payload,
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=RetryPolicy(
                maximum_attempts=3,
                initial_interval=timedelta(seconds=2),
                maximum_interval=timedelta(seconds=10),
                backoff_coefficient=2.0
            )
        )

        # Check deduplication — stop if duplicate
        if not signal_result.get("should_investigate", False):
            return {
                "status": "deduplicated",
                "incident_id": signal_result.get("incident_id", ""),
            }

        # ─── Phase 2: Investigation (Sequential) ───
        investigation = await workflow.execute_activity(
            investigator_activity,
            signal_result,
            start_to_close_timeout=timedelta(minutes=5),
            retry_policy=RetryPolicy(
                maximum_attempts=2,
                initial_interval=timedelta(seconds=10),
                maximum_interval=timedelta(seconds=60),
                backoff_coefficient=2.0
            )
        )

        # ─── Phase 3: Parallel Fan-Out ───
        # Fix + Comms + Runbook run simultaneously
        # Failures in one do not cancel others
        fix_handle = workflow.execute_activity(
            fix_activity,
            investigation,
            start_to_close_timeout=timedelta(minutes=3),
            retry_policy=RetryPolicy(
                maximum_attempts=3,
                initial_interval=timedelta(seconds=5),
                maximum_interval=timedelta(seconds=30),
                backoff_coefficient=2.0
            )
        )

        comms_handle = workflow.execute_activity(
            comms_activity,
            investigation,
            start_to_close_timeout=timedelta(minutes=2),
            retry_policy=RetryPolicy(
                maximum_attempts=5,
                initial_interval=timedelta(seconds=3),
                maximum_interval=timedelta(seconds=15),
                backoff_coefficient=2.0
            )
        )

        runbook_handle = workflow.execute_activity(
            runbook_activity,
            investigation,
            start_to_close_timeout=timedelta(minutes=2),
            retry_policy=RetryPolicy(
                maximum_attempts=3,
                initial_interval=timedelta(seconds=5),
                maximum_interval=timedelta(seconds=30),
                backoff_coefficient=2.0
            )
        )

        # Wait for all three — collect results or exceptions
        results = await asyncio.gather(
            fix_handle, comms_handle, runbook_handle,
            return_exceptions=True
        )

        fix_result = results[0] if not isinstance(results[0], Exception) else {}
        comms_result = results[1] if not isinstance(results[1], Exception) else {}
        runbook_result = results[2] if not isinstance(results[2], Exception) else {}

        # Log any failures in parallel activities
        for i, (name, res) in enumerate([
            ("fix", results[0]), ("comms", results[1]), ("runbook", results[2])
        ]):
            if isinstance(res, Exception):
                workflow.logger.error(f"Activity {name} failed: {res}")

        return {
            "status": "resolved",
            "incident_id": signal_result.get("incident_id", ""),
            "severity": signal_result.get("severity", ""),
            "confidence": investigation.get("confidence", 0.0),
            "hypothesis": investigation.get("hypothesis", ""),
            "pr_url": fix_result.get("pr_url") if isinstance(fix_result, dict) else None,
            "jira_key": comms_result.get("jira_key") if isinstance(comms_result, dict) else None,
            "notion_page_id": runbook_result.get("notion_page_id") if isinstance(runbook_result, dict) else None,
            "memory_stored": runbook_result.get("memory_stored") if isinstance(runbook_result, dict) else False,
        }
