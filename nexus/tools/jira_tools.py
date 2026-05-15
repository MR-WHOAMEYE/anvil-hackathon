"""
NEXUS Jira Tools — Ticket Creation with Priority Mapping

Creates Jira tickets with correct priority mapping, incident labels,
and structured descriptions. Idempotent — checks for existing tickets.
"""

from typing import Optional, Dict, Any, List

from nexus.config import settings
from nexus.tracing.structured_logger import get_logger

logger = get_logger("JiraTools")

SEVERITY_TO_PRIORITY = {"P0": "Critical", "P1": "High", "P2": "Medium", "P3": "Low"}


class JiraTools:
    """Jira integration for incident ticket creation."""

    def __init__(self):
        self._client = None
        self._available = False

    def _ensure_client(self):
        if self._client is not None:
            return
        try:
            if settings.JIRA_SERVER and settings.JIRA_EMAIL and settings.JIRA_API_TOKEN:
                from jira import JIRA
                self._client = JIRA(
                    server=settings.JIRA_SERVER,
                    basic_auth=(settings.JIRA_EMAIL, settings.JIRA_API_TOKEN)
                )
                self._available = True
                logger.info("jira_initialized", server=settings.JIRA_SERVER)
            else:
                logger.warning("jira_skipped", reason="missing_config")
        except ImportError:
            logger.warning("jira_skipped", reason="library_not_installed")
        except Exception as e:
            logger.error("jira_init_failed", error=str(e))

    @property
    def is_available(self) -> bool:
        self._ensure_client()
        return self._available

    async def check_existing_ticket(self, incident_id: str) -> Optional[str]:
        """
        Check if a ticket already exists for this incident.

        Args:
            incident_id: Incident UUID

        Returns:
            Existing Jira key if found, None otherwise
        """
        if not self.is_available:
            return None
        try:
            jql = f'labels = "nexus-auto" AND labels = "{incident_id[:12]}"'
            results = self._client.search_issues(jql, maxResults=1)
            if results:
                key = results[0].key
                logger.info("jira_ticket_exists", key=key, action="skipped")
                return key
            return None
        except Exception as e:
            logger.error("jira_search_failed", error=str(e))
            return None

    async def create_ticket(
        self, incident_id: str, hypothesis: str, severity: str,
        root_cause_category: str, confidence: float, pr_url: str = "",
        source_url: str = "", research_sources: List[str] = None
    ) -> Optional[str]:
        """
        Create a Jira ticket for the incident. Idempotent.

        Args:
            incident_id: Incident UUID
            hypothesis: Root cause hypothesis
            severity: P0-P3
            root_cause_category: Root cause category
            confidence: Confidence score
            pr_url: GitHub PR URL
            source_url: Source incident URL
            research_sources: Evidence source URLs

        Returns:
            Jira ticket key (e.g., 'ENG-4521'), or None
        """
        if not self.is_available:
            return None

        # Idempotency check
        existing = await self.check_existing_ticket(incident_id)
        if existing:
            return existing

        try:
            sources_text = "\n".join(f"* {url}" for url in (research_sources or []))
            description = (
                f"h2. Root Cause\n{hypothesis}\n\n"
                f"h2. Details\n"
                f"* *Confidence:* {confidence * 100:.0f}%\n"
                f"* *Category:* {root_cause_category}\n"
                f"* *Incident ID:* {incident_id}\n\n"
                f"h2. Links\n"
                f"* [PR|{pr_url}]\n"
                f"* [Source|{source_url}]\n\n"
                f"h2. Evidence Sources\n{sources_text}\n\n"
                f"---\n_Created autonomously by NEXUS._"
            )

            priority_name = SEVERITY_TO_PRIORITY.get(severity, "Medium")
            labels = ["nexus-auto", "incident", root_cause_category, incident_id[:12]]

            issue = self._client.create_issue(
                project=settings.JIRA_PROJECT_KEY,
                summary=f"[NEXUS] {hypothesis[:100]}",
                description=description,
                issuetype={"name": "Bug"},
                priority={"name": priority_name},
                labels=labels
            )

            logger.info("jira_ticket_created", key=issue.key, severity=severity)
            return issue.key
        except Exception as e:
            logger.error("jira_create_failed", error=str(e))
            return None
