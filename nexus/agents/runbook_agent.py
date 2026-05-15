"""
NEXUS Runbook Agent — Agent 5: Notion Runbook Update + ChromaDB Memory

Closes the learning loop: updates Notion runbook with the new incident pattern,
embeds the resolved incident into ChromaDB for future recall, and marks the
incident as resolved in SQLite.
"""

from typing import TypedDict, Dict, Any

from nexus.agents.base_agent import BaseAgent
from nexus.memory.incident_queue import IncidentDB
from nexus.memory.runbook_store import RunbookStore
from nexus.tools.notion_tools import NotionTools
from nexus.tracing.omium_wrapper import omium_span
from nexus.tracing.structured_logger import get_logger


class RunbookResult(TypedDict):
    """Output from the Runbook Agent."""
    notion_page_id: str
    memory_stored: bool
    collection_size: int


class RunbookAgent(BaseAgent):
    """
    Agent 5: Learning Loop — Runbook & Memory.

    Steps:
    1. Search/create Notion runbook page with incident details
    2. Embed resolved incident into ChromaDB vector memory
    3. Mark incident as resolved in SQLite

    Args:
        db: IncidentDB instance
    """

    def __init__(self, db: IncidentDB = None):
        super().__init__(db=db)
        self._notion = NotionTools()
        self._runbook_store = RunbookStore()

    @omium_span("runbook_update")
    async def run(self, investigation: dict, fix_result: dict = None, span_id: str = None) -> RunbookResult:
        """
        Execute the Runbook Agent pipeline.

        Args:
            investigation: InvestigationResult from Investigator
            fix_result: Optional FixResult from Fix Agent
            span_id: Omium span ID (injected by decorator)

        Returns:
            RunbookResult with Notion page ID, memory status, collection size
        """
        incident_id = investigation.get("incident_id", "")
        self.bind_incident(incident_id)
        self.log.info("runbook_started")

        fix_result = fix_result or {}
        pr_url = fix_result.get("pr_url", "")
        hypothesis = investigation.get("hypothesis", "")
        confidence = investigation.get("confidence", 0.0)
        root_cause_category = investigation.get("root_cause_category", "")
        affected_files = investigation.get("affected_files", [])

        # Step 1: Update agent state
        await self.db.upsert_agent_state(
            incident_id=incident_id,
            agent_name="runbook",
            current_step="updating_notion",
            last_tool_call="notion"
        )

        # Step 2: Update or create Notion runbook
        notion_page_id = await self._notion.update_or_create_runbook(
            root_cause_category=root_cause_category,
            hypothesis=hypothesis,
            confidence=confidence,
            pr_url=pr_url,
            affected_files=affected_files
        ) or ""

        # Step 3: Embed incident into ChromaDB
        await self.db.upsert_agent_state(
            incident_id=incident_id,
            agent_name="runbook",
            current_step="embedding_memory",
            last_tool_call="chromadb"
        )

        memory_stored = self._runbook_store.embed({
            "id": incident_id,
            "hypothesis": hypothesis,
            "stack_trace_summary": investigation.get("stack_trace_summary", ""),
            "suggested_fix": investigation.get("suggested_fix", ""),
            "severity": investigation.get("severity", "P3"),
            "root_cause_cat": root_cause_category,
            "pr_url": pr_url,
            "signal_type": investigation.get("signal_type", ""),
        })

        collection_size = self._runbook_store.get_collection_size()

        # Step 4: Mark incident as resolved in SQLite
        await self.db.resolve_incident(
            incident_id=incident_id,
            hypothesis=hypothesis,
            confidence=confidence,
            root_cause_cat=root_cause_category,
            pr_url=pr_url,
            notion_page_id=notion_page_id
        )

        # Final agent state update
        await self.db.upsert_agent_state(
            incident_id=incident_id,
            agent_name="runbook",
            current_step="complete",
            last_tool_call="chromadb",
            confidence=confidence,
            hypothesis=hypothesis
        )

        result = RunbookResult(
            notion_page_id=notion_page_id,
            memory_stored=memory_stored,
            collection_size=collection_size
        )

        self.log.info(
            "runbook_complete",
            notion_page_id=notion_page_id,
            memory_stored=memory_stored,
            collection_size=collection_size
        )

        return result
