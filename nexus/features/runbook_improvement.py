"""
nexus/features/runbook_improvement.py — Feature 05: Runbook Auto-Improvement Loop

Before writing a new runbook, fetches the existing Notion page for the same
service, feeds old + new data to Claude, and updates the page with an improved
runbook (new lessons-learned, updated prevention checklist, bumped version).
"""

import json
import os
import time
from typing import Optional

import litellm
from nexus.config import settings
from nexus.tracing.structured_logger import get_logger
from nexus.tracing.omium_wrapper import start_span

logger = get_logger("RunbookImprovement")

_IMPROVE_PROMPT = """\
You are an expert SRE writing a post-incident runbook. You are improving an existing
runbook with new data from a recent incident.

## Existing runbook:
{existing_content}

## New incident data:
- Service: {service}
- Error type: {error_type}
- Root cause: {root_cause}
- Fix applied: {fix_applied}
- Resolution time: {resolution_minutes} minutes
- Blast radius: {blast_summary}
- Occurred at: {occurred_at}

## Instructions:
1. Produce an improved runbook incorporating both old and new data.
2. Add a new "Lessons Learned" entry with 2-3 concrete lessons from this incident.
3. Update "Average Resolution Time" with a weighted average.
4. Expand the "Prevention Checklist" with any NEW items discovered. Do not duplicate existing items.
5. Keep all existing content — only add and improve, never remove.

Return ONLY the improved runbook as clean markdown. No preamble.
"""


async def _find_existing_runbook(service: str) -> Optional[dict]:
    """Search Notion for an existing runbook page tagged with this service name."""
    token = os.getenv("NOTION_TOKEN", "")
    db_id = os.getenv("NOTION_RUNBOOK_DATABASE_ID", "")
    if not token or not db_id:
        return None

    try:
        from notion_client import AsyncClient
        client = AsyncClient(auth=token)

        response = await client.databases.query(
            database_id=db_id,
            filter={
                "property": "Service",
                "rich_text": {"contains": service}
            }
        )
        results = response.get("results", [])
        if not results:
            return None

        page = results[0]
        # Extract text content from the page blocks
        blocks = await client.blocks.children.list(block_id=page["id"])
        content_parts = []
        for block in blocks.get("results", []):
            block_type = block.get("type", "")
            block_data = block.get(block_type, {})
            rich_text  = block_data.get("rich_text", [])
            text = "".join(rt.get("plain_text", "") for rt in rich_text)
            if text:
                content_parts.append(text)

        version = 1
        try:
            props = page.get("properties", {})
            ver_prop = props.get("Version", {})
            version = int(ver_prop.get("number", 1) or 1)
        except Exception:
            pass

        return {
            "page_id":  page["id"],
            "version":  version,
            "content":  "\n".join(content_parts),
        }
    except Exception as e:
        logger.warning("runbook_fetch_failed", service=service, error=str(e))
        return None


async def _update_notion_page(page_id: str, new_content: str, version: int):
    """Replace Notion page content with improved runbook and bump version."""
    token = os.getenv("NOTION_TOKEN", "")
    if not token:
        return False
    try:
        from notion_client import AsyncClient
        client = AsyncClient(auth=token)

        # Archive all existing blocks
        existing = await client.blocks.children.list(block_id=page_id)
        for block in existing.get("results", []):
            await client.blocks.delete(block_id=block["id"])

        # Re-create blocks from improved markdown
        paragraphs = new_content.split("\n\n")
        children = []
        for para in paragraphs:
            para = para.strip()
            if not para:
                continue
            if para.startswith("# "):
                children.append({
                    "object": "block", "type": "heading_1",
                    "heading_1": {"rich_text": [{"text": {"content": para[2:]}}]}
                })
            elif para.startswith("## "):
                children.append({
                    "object": "block", "type": "heading_2",
                    "heading_2": {"rich_text": [{"text": {"content": para[3:]}}]}
                })
            elif para.startswith("### "):
                children.append({
                    "object": "block", "type": "heading_3",
                    "heading_3": {"rich_text": [{"text": {"content": para[4:]}}]}
                })
            elif para.startswith("- "):
                for line in para.split("\n"):
                    line = line.strip().lstrip("- ")
                    if line:
                        children.append({
                            "object": "block", "type": "bulleted_list_item",
                            "bulleted_list_item": {"rich_text": [{"text": {"content": line}}]}
                        })
            else:
                children.append({
                    "object": "block", "type": "paragraph",
                    "paragraph": {"rich_text": [{"text": {"content": para}}]}
                })

        await client.blocks.children.append(block_id=page_id, children=children)

        # Bump version number
        await client.pages.update(
            page_id=page_id,
            properties={"Version": {"number": version + 1}}
        )
        return True
    except Exception as e:
        logger.error("runbook_update_failed", error=str(e))
        return False


async def improve_runbook(
    incident_id: str,
    service: str,
    error_type: str,
    root_cause: str,
    fix_applied: str,
    resolution_minutes: float,
    blast_radius: Optional[dict] = None,
) -> dict:
    """
    Main runbook improvement flow.
    1. Fetch existing Notion runbook for this service.
    2. Ask Claude to produce an improved runbook.
    3. Update the Notion page and bump version.
    Returns metadata about what was updated.
    """
    with start_span("runbook_improvement") as span:
        span.set_attribute("service",      service)
        span.set_attribute("incident_id",  incident_id)

        blast_summary = (
            f"{len(blast_radius.get('affected_services', []))} services, "
            f"{blast_radius.get('user_impact', 0):,} users"
            if blast_radius else "not measured"
        )

        # Step 1: Find existing runbook
        existing = await _find_existing_runbook(service)
        version_before = existing["version"] if existing else 0

        span.set_attribute("version_before", version_before)

        if existing:
            logger.info("runbook_existing_found",
                        service=service, version=existing["version"],
                        content_length=len(existing["content"]))
            existing_content = existing["content"]
        else:
            existing_content = f"# Runbook: {service}\n\n(No previous runbook found — creating first version.)"
            logger.info("runbook_first_version", service=service)

        # Step 2: Claude improves the runbook
        prompt = _IMPROVE_PROMPT.format(
            existing_content=existing_content[:3000],
            service=service,
            error_type=error_type,
            root_cause=root_cause,
            fix_applied=fix_applied,
            resolution_minutes=resolution_minutes,
            blast_summary=blast_summary,
            occurred_at=time.strftime("%Y-%m-%d %H:%M UTC"),
        )

        improved_content = existing_content  # fallback
        try:
            kwargs: dict = {
                "model":       settings.LITELLM_MODEL,
                "messages":    [{"role": "user", "content": prompt}],
                "max_tokens":  2000,
                "temperature": 0.3,
            }
            if settings.LITELLM_API_KEY:
                kwargs["api_key"]  = settings.LITELLM_API_KEY
            if settings.LITELLM_BASE_URL:
                kwargs["base_url"] = settings.LITELLM_BASE_URL

            resp = await litellm.acompletion(**kwargs)
            improved_content = resp.choices[0].message.content or existing_content
        except Exception as e:
            logger.warning("runbook_llm_failed", error=str(e))

        # Step 3: Update Notion page
        updated = False
        version_after = version_before
        if existing:
            updated = await _update_notion_page(
                existing["page_id"], improved_content, version_before
            )
            if updated:
                version_after = version_before + 1

        # Count new checklist items (lines in new content not in old)
        old_lines = set(existing_content.split("\n")) if existing else set()
        new_lines = set(improved_content.split("\n"))
        new_checklist_items = sum(
            1 for line in (new_lines - old_lines)
            if line.strip().startswith("- [")
        )

        span.set_attribute("version_after",           version_after)
        span.set_attribute("new_checklist_items_added", new_checklist_items)
        span.set_attribute("notion_updated",           updated)

        logger.info("runbook_improvement_complete",
                    service=service,
                    version_before=version_before,
                    version_after=version_after,
                    new_checklist_items=new_checklist_items,
                    notion_updated=updated)

        return {
            "version_before":          version_before,
            "version_after":           version_after,
            "new_checklist_items":     new_checklist_items,
            "notion_updated":          updated,
            "improved_content_length": len(improved_content),
        }
