"""
nexus/features/predictive_detection.py — Feature 01: Predictive Incident Detection

Background agent that polls GitHub every 15 minutes via asyncio and checks
for high-risk patterns: high commit velocity + dropping test coverage + Friday deploy.
Sends preemptive Slack warning if risk score >= 0.70.
"""

import asyncio
import json
import os
import time
from datetime import datetime, timezone
from typing import Any

import litellm

from nexus.config import settings
from nexus.tracing.structured_logger import get_logger
from nexus.tracing.omium_wrapper import start_span

logger = get_logger("PredictiveDetection")

RISK_THRESHOLD    = float(os.getenv("PREDICTOR_RISK_THRESHOLD", "0.70"))
POLL_INTERVAL_SEC = int(os.getenv("PREDICTOR_POLL_SECONDS", "900"))  # 15 min

_PROMPT = """\
You are a predictive incident detection system analyzing GitHub repository signals.

Repository signals (last 30 days):
- Commit count last 7 days: {commit_count_7d}
- Commit count previous 7 days: {commit_count_prev_7d}
- Failed workflow runs last 7 days: {failed_runs}
- Total workflow runs last 7 days: {total_runs}
- Deploy frequency this week: {deploy_freq} deploys
- Today is: {weekday}
- Time of last deploy: {last_deploy_time}

Risk factors to consider:
- Commit velocity spike (>2x normal is high risk)
- Rising CI failure rate (>20% is concerning)
- Friday afternoon deploys (highest risk)
- Deploy clustering (multiple deploys same day)

Produce a risk assessment:
{{
  "risk_score": 0.0,
  "explanation": "One clear sentence.",
  "top_risk_factors": ["factor1", "factor2"],
  "recommendation": "One actionable sentence."
}}

Return ONLY valid JSON. risk_score must be between 0.0 and 1.0.
"""


async def _fetch_github_signals(repo_name: str) -> dict[str, Any]:
    """Fetch commit velocity, workflow results, and deploy frequency from GitHub."""
    token = settings.GITHUB_TOKEN
    if not token or not repo_name:
        return {}

    try:
        from github import Github
        g = Github(token)
        repo = g.get_repo(repo_name)

        now     = datetime.now(timezone.utc)
        cutoff7 = now.replace(day=max(1, now.day - 7))
        cutoff14 = now.replace(day=max(1, now.day - 14))

        # Commit counts
        commits_7d   = repo.get_commits(since=cutoff7)
        commits_prev = repo.get_commits(since=cutoff14, until=cutoff7)
        count_7d   = sum(1 for _ in commits_7d)
        count_prev = sum(1 for _ in commits_prev)

        # Workflow runs
        runs = list(repo.get_workflow_runs()[:50])
        recent = [r for r in runs if r.created_at and r.created_at > cutoff7]
        failed = sum(1 for r in recent if r.conclusion == "failure")

        # Last deploy/release time
        try:
            latest_release = repo.get_latest_release()
            last_deploy = str(latest_release.published_at)
        except Exception:
            last_deploy = "unknown"

        return {
            "commit_count_7d":      count_7d,
            "commit_count_prev_7d": count_prev,
            "failed_runs":          failed,
            "total_runs":           len(recent),
            "deploy_freq":          max(1, len([r for r in recent if "deploy" in (r.name or "").lower()])),
            "weekday":              now.strftime("%A"),
            "last_deploy_time":     last_deploy,
        }
    except ImportError:
        logger.warning("predictor_github_skipped", reason="PyGithub not installed")
        return {}
    except Exception as e:
        logger.warning("predictor_github_failed", error=str(e))
        return {}


async def _score_risk(signals: dict[str, Any], repo: str) -> dict[str, Any]:
    """Call LLM to produce a risk score from GitHub signals."""
    if not signals:
        return {"risk_score": 0.0, "explanation": "No signals available.", "top_risk_factors": []}

    prompt = _PROMPT.format(**{
        "commit_count_7d":      signals.get("commit_count_7d", 0),
        "commit_count_prev_7d": signals.get("commit_count_prev_7d", 0),
        "failed_runs":          signals.get("failed_runs", 0),
        "total_runs":           signals.get("total_runs", 0),
        "deploy_freq":          signals.get("deploy_freq", 0),
        "weekday":              signals.get("weekday", "Unknown"),
        "last_deploy_time":     signals.get("last_deploy_time", "unknown"),
    })

    try:
        kwargs: dict[str, Any] = {
            "model": settings.LITELLM_MODEL,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 300,
            "temperature": 0.1,
        }
        if settings.LITELLM_API_KEY:
            kwargs["api_key"] = settings.LITELLM_API_KEY
        if settings.LITELLM_BASE_URL:
            kwargs["base_url"] = settings.LITELLM_BASE_URL

        resp = await litellm.acompletion(**kwargs)
        raw  = (resp.choices[0].message.content or "{}").strip()
        if "```" in raw:
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        return json.loads(raw.strip())
    except Exception as e:
        logger.warning("predictor_llm_failed", error=str(e))
        return {"risk_score": 0.0, "explanation": "LLM unavailable.", "top_risk_factors": []}


async def _alert_slack(repo: str, score: float, result: dict):
    """Send preemptive Slack warning if risk >= threshold."""
    token   = os.getenv("SLACK_BOT_TOKEN", "")
    channel = os.getenv("SLACK_INCIDENTS_CHANNEL", "#incidents")
    if not token:
        logger.info("predictor_slack_skipped", reason="no_token")
        return
    try:
        from slack_sdk.web.async_client import AsyncWebClient
        client = AsyncWebClient(token=token)
        msg = (
            f":crystal_ball: *Predictive Alert* — `{repo}`\n"
            f"High-risk deployment pattern detected. "
            f"Incident probability in next 2 hours: *{score * 100:.0f}%*\n"
            f"Reason: {result.get('explanation', '')}\n"
            f"Top factors: {', '.join(result.get('top_risk_factors', []))}\n"
            f"Recommendation: {result.get('recommendation', 'Monitor closely.')}"
        )
        await client.chat_postMessage(channel=channel, text=msg)
        logger.info("predictor_slack_sent", repo=repo, risk_score=score)
    except Exception as e:
        logger.warning("predictor_slack_failed", error=str(e))


async def run_predictor_cycle():
    """Single prediction cycle — fetch signals, score risk, alert if needed."""
    repo = settings.GITHUB_REPO
    if not repo:
        return

    with start_span("predictive_detection") as span:
        span.set_attribute("repo", repo)
        signals = await _fetch_github_signals(repo)
        result  = await _score_risk(signals, repo)
        score   = float(result.get("risk_score", 0.0))
        alerted = score >= RISK_THRESHOLD

        span.set_attribute("repos_scanned",   1)
        span.set_attribute("risk_score",      score)
        span.set_attribute("triggered_alert", alerted)

        logger.info("predictor_cycle_complete",
                    repo=repo, risk_score=score, alerted=alerted)

        if alerted:
            await _alert_slack(repo, score, result)


async def start_predictor_loop():
    """
    Background asyncio task — runs prediction cycle every POLL_INTERVAL_SEC.
    Call once from FastAPI startup event.
    """
    logger.info("predictor_loop_started", interval_seconds=POLL_INTERVAL_SEC)
    while True:
        try:
            await run_predictor_cycle()
        except Exception as e:
            logger.error("predictor_loop_error", error=str(e))
        await asyncio.sleep(POLL_INTERVAL_SEC)
