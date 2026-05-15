"""
NEXUS Comms Agent — Agent 4: Slack + Jira + PagerDuty Notifications

Notifies stakeholders: Slack Block Kit message with PR screenshot upload,
Jira ticket with priority mapping, PagerDuty for P0 severity.
"""

import json
from typing import TypedDict, Dict, Any, Optional

import httpx

from nexus.agents.base_agent import BaseAgent
from nexus.config import settings
from nexus.memory.incident_queue import IncidentDB
from nexus.tools.slack_tools import SlackTools
from nexus.tools.jira_tools import JiraTools
from nexus.tracing.omium_wrapper import omium_span
from nexus.tracing.structured_logger import get_logger


class CommsResult(TypedDict):
    """Output from the Comms Agent."""
    slack_ts: str
    jira_key: str
    pagerduty_fired: bool
    human_escalated: bool


class CommsAgent(BaseAgent):
    """
    Agent 4: Stakeholder Communications.

    Sends notifications to:
    1. Slack — Block Kit message + PR screenshot upload
    2. Jira — Ticket with correct priority
    3. PagerDuty — Events API for P0 (optional)

    Also handles human escalation for low-confidence results.

    Args:
        db: IncidentDB instance
    """

    def __init__(self, db: IncidentDB = None):
        super().__init__(db=db)
        self._slack = SlackTools()
        self._jira = JiraTools()

    async def _fire_pagerduty(self, incident_id: str, hypothesis: str, severity: str) -> bool:
        """
        Fire PagerDuty Events API v2 for P0 incidents.

        Args:
            incident_id: Incident UUID
            hypothesis: Root cause summary
            severity: Severity level

        Returns:
            True if PagerDuty event was sent successfully
        """
        if not settings.PAGERDUTY_ROUTING_KEY:
            self.log.info("pagerduty_skipped", reason="no_routing_key")
            return False

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.post(
                    "https://events.pagerduty.com/v2/enqueue",
                    json={
                        "routing_key": settings.PAGERDUTY_ROUTING_KEY,
                        "event_action": "trigger",
                        "dedup_key": f"nexus-{incident_id[:12]}",
                        "payload": {
                            "summary": f"[NEXUS] {severity} — {hypothesis[:200]}",
                            "severity": "critical",
                            "source": "nexus-platform",
                            "component": "production",
                            "custom_details": {
                                "incident_id": incident_id,
                                "severity": severity,
                                "hypothesis": hypothesis
                            }
                        }
                    }
                )
                success = response.status_code == 202
                self.log.info("pagerduty_fired", success=success, status=response.status_code)
                return success
        except Exception as e:
            self.log.error("pagerduty_failed", error=str(e))
            return False

    @omium_span("comms_notify")
    async def run(self, investigation: dict, fix_result: dict = None, span_id: str = None) -> CommsResult:
        """
        Execute the Comms Agent pipeline.

        Args:
            investigation: InvestigationResult from Investigator
            fix_result: Optional FixResult from Fix Agent
            span_id: Omium span ID (injected by decorator)

        Returns:
            CommsResult with Slack ts, Jira key, PagerDuty status
        """
        incident_id = investigation.get("incident_id", "")
        self.bind_incident(incident_id)
        self.log.info("comms_started")

        fix_result = fix_result or {}
        pr_url = fix_result.get("pr_url", investigation.get("pr_url", ""))
        screenshot_path = fix_result.get("screenshot_path", "")

        severity = investigation.get("severity", "P3")
        hypothesis = investigation.get("hypothesis", "")
        confidence = investigation.get("confidence", 0.0)
        root_cause_category = investigation.get("root_cause_category", "")
        action = investigation.get("action", "")

        human_escalated = False

        # Update agent state
        await self.db.upsert_agent_state(
            incident_id=incident_id,
            agent_name="comms",
            current_step="posting_slack",
            last_tool_call="slack_sdk"
        )

        # Step 1: Post Slack Block Kit message
        slack_ts = await self._slack.post_incident_message(
            incident_id=incident_id,
            severity=severity,
            hypothesis=hypothesis,
            confidence=confidence,
            root_cause_category=root_cause_category,
            action=action,
            pr_url=pr_url
        ) or ""

        # Step 2: Upload PR screenshot to Slack
        if screenshot_path:
            await self._slack.upload_screenshot(
                screenshot_path=screenshot_path,
                incident_id=incident_id,
                pr_url=pr_url
            )

        # Step 3: Create Jira ticket
        await self.db.upsert_agent_state(
            incident_id=incident_id,
            agent_name="comms",
            current_step="creating_jira",
            last_tool_call="jira"
        )

        jira_key = await self._jira.create_ticket(
            incident_id=incident_id,
            hypothesis=hypothesis,
            severity=severity,
            root_cause_category=root_cause_category,
            confidence=confidence,
            pr_url=pr_url,
            research_sources=investigation.get("research_sources", [])
        ) or ""

        # Step 4: PagerDuty for P0
        pagerduty_fired = False
        if severity == "P0":
            pagerduty_fired = await self._fire_pagerduty(incident_id, hypothesis, severity)

        # Step 5: Human escalation for low confidence
        if confidence < settings.ESCALATION_THRESHOLD:
            human_escalated = True
            investigation_json = json.dumps(investigation, default=str, indent=2)
            await self._slack.post_escalation_message(
                incident_id=incident_id,
                confidence=confidence,
                loop_count=investigation.get("loop_count", 0),
                investigation_json=investigation_json
            )

        # Update incident record
        await self.db.update_incident_status(
            incident_id, status="investigating",
            slack_ts=slack_ts, jira_key=jira_key
        )

        await self.db.upsert_agent_state(
            incident_id=incident_id,
            agent_name="comms",
            current_step="complete",
            last_tool_call="jira"
        )

        result = CommsResult(
            slack_ts=slack_ts,
            jira_key=jira_key,
            pagerduty_fired=pagerduty_fired,
            human_escalated=human_escalated
        )

        self.log.info(
            "comms_complete",
            slack_ts=slack_ts,
            jira_key=jira_key,
            pagerduty=pagerduty_fired,
            escalated=human_escalated
        )

        return result
