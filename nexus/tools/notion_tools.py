"""
NEXUS Notion Tools — Runbook Management

Searches, appends to, and creates Notion runbook pages.
Each resolved incident pattern is documented in the runbook for future reference.
"""

from typing import Optional, Dict, Any, List
from datetime import datetime

from nexus.config import settings
from nexus.tracing.structured_logger import get_logger

logger = get_logger("NotionTools")


class NotionTools:
    """Notion integration for runbook page management."""

    def __init__(self):
        self._client = None
        self._available = False

    def _ensure_client(self):
        if self._client is not None:
            return
        try:
            if settings.NOTION_TOKEN:
                from notion_client import Client
                self._client = Client(auth=settings.NOTION_TOKEN)
                self._available = True
                logger.info("notion_initialized")
            else:
                logger.warning("notion_skipped", reason="no_token")
        except ImportError:
            logger.warning("notion_skipped", reason="library_not_installed")
        except Exception as e:
            logger.error("notion_init_failed", error=str(e))

    @property
    def is_available(self) -> bool:
        self._ensure_client()
        return self._available

    async def search_runbook(self, query: str) -> Optional[str]:
        """
        Search for an existing runbook page.

        Args:
            query: Search query (typically root_cause_category)

        Returns:
            Page ID if found, None otherwise
        """
        if not self.is_available:
            return None
        try:
            results = self._client.search(
                query=query,
                filter={"property": "object", "value": "page"}
            )
            pages = results.get("results", [])
            if pages:
                page_id = pages[0]["id"]
                logger.info("runbook_found", page_id=page_id, query=query)
                return page_id
            return None
        except Exception as e:
            logger.error("runbook_search_failed", error=str(e))
            return None

    async def append_to_runbook(
        self, page_id: str, hypothesis: str, confidence: float,
        pr_url: str, affected_files: List[str]
    ) -> bool:
        """
        Append a new incident section to an existing runbook page.

        Args:
            page_id: Notion page ID
            hypothesis: Root cause hypothesis
            confidence: Confidence score
            pr_url: GitHub PR URL
            affected_files: List of affected file paths

        Returns:
            True if append succeeded
        """
        if not self.is_available:
            return False
        try:
            today = datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC")
            files_text = ", ".join(affected_files[:5])

            children = [
                {
                    "object": "block",
                    "type": "heading_3",
                    "heading_3": {
                        "rich_text": [{"type": "text", "text": {"content": f"Incident {today} — {hypothesis[:60]}"}}]
                    }
                },
                {
                    "object": "block",
                    "type": "paragraph",
                    "paragraph": {
                        "rich_text": [{"type": "text", "text": {
                            "content": (
                                f"Root Cause: {hypothesis}\n"
                                f"Confidence: {confidence * 100:.0f}%\n"
                                f"PR: {pr_url}\n"
                                f"Files: {files_text}"
                            )
                        }}]
                    }
                },
                {
                    "object": "block",
                    "type": "divider",
                    "divider": {}
                }
            ]

            self._client.blocks.children.append(block_id=page_id, children=children)
            logger.info("runbook_appended", page_id=page_id)
            return True
        except Exception as e:
            logger.error("runbook_append_failed", error=str(e))
            return False

    async def create_runbook(self, root_cause_category: str, hypothesis: str,
                             confidence: float, pr_url: str, affected_files: List[str]) -> Optional[str]:
        """
        Create a new runbook page with template structure.

        Args:
            root_cause_category: Category for the runbook title
            hypothesis: Initial root cause hypothesis
            confidence: Confidence score
            pr_url: GitHub PR URL
            affected_files: List of affected file paths

        Returns:
            New page ID, or None if failed
        """
        if not self.is_available:
            return None
        try:
            today = datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC")
            files_text = ", ".join(affected_files[:5])

            new_page = self._client.pages.create(
                parent={"database_id": settings.NOTION_RUNBOOK_DATABASE_ID},
                properties={
                    "title": {
                        "title": [{"type": "text", "text": {"content": f"Runbook: {root_cause_category}"}}]
                    }
                },
                children=[
                    {"object": "block", "type": "heading_2",
                     "heading_2": {"rich_text": [{"type": "text", "text": {"content": "Overview"}}]}},
                    {"object": "block", "type": "paragraph",
                     "paragraph": {"rich_text": [{"type": "text", "text": {
                         "content": f"Runbook for {root_cause_category} incidents. Auto-generated by NEXUS."
                     }}]}},
                    {"object": "block", "type": "heading_2",
                     "heading_2": {"rich_text": [{"type": "text", "text": {"content": "Known Patterns"}}]}},
                    {"object": "block", "type": "heading_2",
                     "heading_2": {"rich_text": [{"type": "text", "text": {"content": "Resolution Steps"}}]}},
                    {"object": "block", "type": "heading_2",
                     "heading_2": {"rich_text": [{"type": "text", "text": {"content": "Related Incidents"}}]}},
                    {"object": "block", "type": "heading_3",
                     "heading_3": {"rich_text": [{"type": "text", "text": {
                         "content": f"Incident {today} — {hypothesis[:60]}"
                     }}]}},
                    {"object": "block", "type": "paragraph",
                     "paragraph": {"rich_text": [{"type": "text", "text": {
                         "content": f"Root Cause: {hypothesis}\nConfidence: {confidence * 100:.0f}%\nPR: {pr_url}\nFiles: {files_text}"
                     }}]}},
                    {"object": "block", "type": "heading_2",
                     "heading_2": {"rich_text": [{"type": "text", "text": {"content": "Links"}}]}},
                ]
            )

            page_id = new_page["id"]
            logger.info("runbook_created", page_id=page_id, category=root_cause_category)
            return page_id
        except Exception as e:
            logger.error("runbook_create_failed", error=str(e))
            return None

    async def update_or_create_runbook(
        self, root_cause_category: str, hypothesis: str, confidence: float,
        pr_url: str, affected_files: List[str]
    ) -> Optional[str]:
        """
        Search for existing runbook; append if found, create if not.

        Args:
            root_cause_category: Root cause category
            hypothesis: Root cause hypothesis
            confidence: Confidence score
            pr_url: GitHub PR URL
            affected_files: List of affected file paths

        Returns:
            Notion page ID (existing or newly created)
        """
        page_id = await self.search_runbook(root_cause_category)
        if page_id:
            await self.append_to_runbook(page_id, hypothesis, confidence, pr_url, affected_files)
            return page_id
        else:
            return await self.create_runbook(
                root_cause_category, hypothesis, confidence, pr_url, affected_files
            )
