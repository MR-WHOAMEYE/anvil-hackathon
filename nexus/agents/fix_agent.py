"""
NEXUS Fix Agent — Agent 3: GitHub PR Creation + Playwright Screenshot

Translates the Investigator's hypothesis into a real GitHub PR with code diff,
then captures a screenshot of the PR using Playwright.
"""

import json
import re
from typing import TypedDict, Dict, Any

from nexus.agents.base_agent import BaseAgent
from nexus.config import settings
from nexus.memory.incident_queue import IncidentDB
from nexus.tools.github_tools import GitHubTools
from nexus.tools.screenshot_tools import ScreenshotTools
from nexus.tracing.omium_wrapper import omium_span
from nexus.tracing.structured_logger import get_logger


class FixResult(TypedDict):
    """Output from the Fix Agent."""
    pr_url: str
    branch_name: str
    files_changed: int
    screenshot_path: str


class FixAgent(BaseAgent):
    """
    Agent 3: Autonomous Code Fix and PR Creation.

    Steps:
    1. Fetch current file content from GitHub
    2. Generate fixed code via LLM
    3. Create branch, commit, and open PR
    4. Screenshot the PR with Playwright

    Args:
        db: IncidentDB instance
    """

    def __init__(self, db: IncidentDB = None):
        super().__init__(db=db)
        self._github = GitHubTools()
        self._screenshot = ScreenshotTools()

    async def _generate_fix(self, file_content: str, suggested_fix: str) -> str:
        """
        Generate fixed file content using LLM.

        Args:
            file_content: Current file content
            suggested_fix: Description of fix to apply

        Returns:
            Complete new file content with fix applied
        """
        try:
            import litellm

            prompt = (
                "Given this Python file content and this fix description, return ONLY the complete "
                "new file content with the fix applied. No explanation, no markdown fences, just code.\n\n"
                f"File content:\n{file_content}\n\n"
                f"Fix to apply:\n{suggested_fix}"
            )

            kwargs = dict(
                model=settings.LITELLM_MODEL,
                messages=[{"role": "user", "content": prompt}],
                api_key=settings.LITELLM_API_KEY,
                temperature=0.1,
                max_tokens=4000,
            )
            if settings.LITELLM_BASE_URL:
                kwargs["base_url"] = settings.LITELLM_BASE_URL
            response = await litellm.acompletion(**kwargs)

            content = response.choices[0].message.content.strip()

            # Strip markdown fences if present
            if content.startswith("```"):
                content = re.sub(r"^```(?:python)?\n?", "", content)
                content = re.sub(r"\n?```$", "", content)

            return content

        except ImportError:
            self.log.warning("litellm_not_available", action="returning_original")
            return file_content
        except Exception as e:
            self.log.error("fix_generation_failed", error=str(e))
            return file_content

    @omium_span("fix_pr")
    async def run(self, investigation: dict, span_id: str = None) -> FixResult:
        """
        Execute the Fix Agent pipeline.

        Args:
            investigation: InvestigationResult dict from Investigator
            span_id: Omium span ID (injected by decorator)

        Returns:
            FixResult with PR URL, branch name, files changed, screenshot path
        """
        incident_id = investigation.get("incident_id", "")
        self.bind_incident(incident_id)
        self.log.info("fix_started", action=investigation.get("action", ""))

        # Skip if action is not open_pr
        if investigation.get("action") not in ("open_pr", "file_ticket"):
            self.log.info("fix_skipped", reason=f"action={investigation.get('action')}")
            return FixResult(pr_url="", branch_name="", files_changed=0, screenshot_path="")

        affected_files = investigation.get("affected_files", [])
        suggested_fix = investigation.get("suggested_fix", "")

        # Update agent state
        await self.db.upsert_agent_state(
            incident_id=incident_id,
            agent_name="fix",
            current_step="generating_fix",
            last_tool_call="litellm",
            confidence=investigation.get("confidence", 0.0),
            hypothesis=investigation.get("hypothesis", "")
        )

        # Step 1: Fetch and fix each affected file
        file_changes = {}
        for file_path in affected_files:
            current_content = await self._github.get_file_content(file_path)
            if current_content:
                fixed_content = await self._generate_fix(current_content, suggested_fix)
                if fixed_content != current_content:
                    file_changes[file_path] = fixed_content
                    self.log.info("file_fix_generated", path=file_path)

        # Step 2: Create PR via GitHub tools
        pr_result = await self._github.create_fix_pr(
            incident_id=incident_id,
            hypothesis=investigation.get("hypothesis", ""),
            confidence=investigation.get("confidence", 0.0),
            root_cause_category=investigation.get("root_cause_category", ""),
            affected_files=affected_files,
            file_changes=file_changes,
            research_sources=investigation.get("research_sources", [])
        )

        pr_url = pr_result.get("pr_url", "")

        # Step 3: Screenshot the PR
        screenshot_path = ""
        if pr_url:
            await self.db.upsert_agent_state(
                incident_id=incident_id,
                agent_name="fix",
                current_step="screenshotting_pr",
                last_tool_call="playwright"
            )

            screenshot_path = await self._screenshot.capture_screenshot(
                url=pr_url,
                incident_id=incident_id
            ) or ""

        # Update incident with PR URL
        if pr_url:
            await self.db.update_incident_status(
                incident_id, status="investigating", pr_url=pr_url
            )

        await self.db.upsert_agent_state(
            incident_id=incident_id,
            agent_name="fix",
            current_step="complete",
            last_tool_call="github_pr",
            confidence=investigation.get("confidence", 0.0)
        )

        result = FixResult(
            pr_url=pr_url or "",
            branch_name=pr_result.get("branch_name", ""),
            files_changed=pr_result.get("files_changed", 0),
            screenshot_path=screenshot_path
        )

        self.log.info(
            "fix_complete",
            pr_url=pr_url,
            files_changed=result["files_changed"],
            screenshot=bool(screenshot_path)
        )

        return result
