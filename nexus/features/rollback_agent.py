"""
nexus/features/rollback_agent.py — Feature 03: Autonomous Rollback Decision Agent

If root cause is a bad deploy AND confidence >= 0.85 AND blast radius is high
AND the fix PR has not been reviewed in 10 minutes → autonomously reverts.
"""

import asyncio
import os
import time
from typing import Any, Optional

import litellm
from nexus.config import settings
from nexus.tracing.structured_logger import get_logger
from nexus.tracing.omium_wrapper import start_span

logger = get_logger("RollbackAgent")

ROLLBACK_CONFIDENCE_THRESHOLD  = float(os.getenv("ROLLBACK_CONFIDENCE_THRESHOLD", "0.85"))
ROLLBACK_BLAST_THRESHOLD       = float(os.getenv("ROLLBACK_BLAST_THRESHOLD", "0.60"))
ROLLBACK_WAIT_MINUTES          = int(os.getenv("ROLLBACK_WAIT_MINUTES", "10"))

_DECISION_PROMPT = """\
You are an autonomous rollback decision system.

Incident summary:
- Root cause: {root_cause}
- Confidence: {confidence}
- Deploy SHA: {deploy_sha}
- Blast radius score: {blast_score}
- Minutes since fix PR opened (unreviewed): {minutes_waited}

Should an autonomous rollback be triggered? Consider:
1. Is this clearly caused by a bad deploy (not a data issue, not external)?
2. Is the blast radius severe enough to justify autonomous action?
3. Is the fix PR delay long enough to warrant revert?

Respond in JSON only:
{{
  "rollback": true,
  "confidence_in_decision": 0.92,
  "reasoning": "One clear sentence."
}}
"""


async def _check_pr_reviewed(repo_name: str, pr_number: int) -> bool:
    """Return True if the PR has at least one approved review."""
    token = settings.GITHUB_TOKEN
    if not token or not repo_name:
        return False
    try:
        from github import Github
        g = Github(token)
        repo = g.get_repo(repo_name)
        pr   = repo.get_pull(pr_number)
        reviews = list(pr.get_reviews())
        return any(r.state == "APPROVED" for r in reviews)
    except Exception as e:
        logger.warning("rollback_pr_check_failed", error=str(e))
        return False


async def _create_rollback_pr(repo_name: str, deploy_sha: str,
                               incident_id: str, reasoning: str) -> Optional[str]:
    """Create a revert commit + PR on GitHub."""
    token = settings.GITHUB_TOKEN
    if not token or not repo_name or not deploy_sha:
        return None
    try:
        from github import Github, InputGitTreeElement
        g    = Github(token)
        repo = g.get_repo(repo_name)

        branch_name = f"rollback/{deploy_sha[:8]}-{incident_id[:8]}"
        default_sha = repo.get_git_ref(f"heads/{repo.default_branch}").object.sha

        # Create rollback branch pointing at the parent of the bad deploy
        try:
            commit = repo.get_commit(deploy_sha)
            parent_sha = commit.parents[0].sha if commit.parents else default_sha
        except Exception:
            parent_sha = default_sha

        repo.create_git_ref(f"refs/heads/{branch_name}", parent_sha)

        pr = repo.create_pull(
            title=f"[ROLLBACK] Autonomous revert of {deploy_sha[:8]} — Incident {incident_id[:8]}",
            body=(
                f"## Autonomous Rollback — NEXUS\n\n"
                f"**Incident**: `{incident_id}`\n"
                f"**Reverted deploy**: `{deploy_sha}`\n\n"
                f"**Reasoning**: {reasoning}\n\n"
                f"This rollback was triggered autonomously after the fix PR "
                f"was not reviewed within {ROLLBACK_WAIT_MINUTES} minutes.\n\n"
                f"> ⚠️ Review and merge immediately to restore service."
            ),
            head=branch_name,
            base=repo.default_branch,
        )
        logger.info("rollback_pr_created", incident_id=incident_id, pr_url=pr.html_url)
        return pr.html_url
    except Exception as e:
        logger.error("rollback_pr_failed", error=str(e))
        return None


async def attempt_rollback(
    incident_id: str,
    root_cause: str,
    confidence: float,
    deploy_sha: str,
    blast_radius_score: float,
    pr_number: Optional[int] = None,
    pr_url: str = "",
) -> dict[str, Any]:
    """
    Main rollback decision flow.
    Call this after Fix Agent and wait ROLLBACK_WAIT_MINUTES.
    """
    with start_span("rollback_decision") as span:
        span.set_attribute("incident_id",       incident_id)
        span.set_attribute("confidence",        confidence)
        span.set_attribute("blast_score",       blast_radius_score)
        span.set_attribute("minutes_waited",    ROLLBACK_WAIT_MINUTES)
        span.set_attribute("deploy_sha",        deploy_sha or "unknown")

        # Guard conditions
        if confidence < ROLLBACK_CONFIDENCE_THRESHOLD:
            span.set_attribute("triggered", False)
            return {"triggered": False, "reason": f"confidence {confidence:.2f} < threshold"}
        if blast_radius_score < ROLLBACK_BLAST_THRESHOLD:
            span.set_attribute("triggered", False)
            return {"triggered": False, "reason": f"blast score {blast_radius_score:.2f} < threshold"}

        # Wait for PR review window
        logger.info("rollback_waiting_for_review",
                    incident_id=incident_id, minutes=ROLLBACK_WAIT_MINUTES)
        await asyncio.sleep(ROLLBACK_WAIT_MINUTES * 60)

        # Check if PR was reviewed
        repo_name = settings.GITHUB_REPO
        if pr_number and await _check_pr_reviewed(repo_name, pr_number):
            span.set_attribute("triggered", False)
            logger.info("rollback_aborted", reason="pr_was_reviewed",
                        incident_id=incident_id)
            return {"triggered": False, "reason": "fix_pr_approved_by_human"}

        # LLM rollback decision
        try:
            kwargs: dict[str, Any] = {
                "model": settings.LITELLM_MODEL,
                "messages": [{"role": "user", "content": _DECISION_PROMPT.format(
                    root_cause=root_cause,
                    confidence=confidence,
                    deploy_sha=deploy_sha or "unknown",
                    blast_score=blast_radius_score,
                    minutes_waited=ROLLBACK_WAIT_MINUTES,
                )}],
                "max_tokens": 200,
                "temperature": 0.1,
            }
            if settings.LITELLM_API_KEY:
                kwargs["api_key"] = settings.LITELLM_API_KEY
            if settings.LITELLM_BASE_URL:
                kwargs["base_url"] = settings.LITELLM_BASE_URL
            resp = await litellm.acompletion(**kwargs)
            raw  = (resp.choices[0].message.content or "{}").strip()
            if "```" in raw:
                raw = raw.split("```")[1].lstrip("json")
            import json
            decision = json.loads(raw.strip())
        except Exception as e:
            logger.warning("rollback_llm_failed", error=str(e))
            decision = {"rollback": True, "reasoning": "LLM unavailable — defaulting to rollback."}

        if not decision.get("rollback", False):
            span.set_attribute("triggered", False)
            return {"triggered": False, "reason": decision.get("reasoning", "")}

        reasoning = decision.get("reasoning", "")
        rollback_pr_url = await _create_rollback_pr(
            repo_name, deploy_sha, incident_id, reasoning
        )

        span.set_attribute("triggered",   True)
        span.set_attribute("pr_url",      rollback_pr_url or "")

        logger.info("rollback_triggered",
                    incident_id=incident_id,
                    reasoning=reasoning,
                    rollback_pr_url=rollback_pr_url)

        return {
            "triggered":      True,
            "reasoning":      reasoning,
            "rollback_pr_url": rollback_pr_url,
            "deploy_sha":     deploy_sha,
        }
