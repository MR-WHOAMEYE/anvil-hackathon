"""
nexus/features/blast_radius.py — Feature 02: Blast Radius Estimator

LangGraph node inserted between Investigator and Fix Agent.
Calculates: affected downstream services, user impact, and revenue per minute.
"""

import json
import os
from typing import Any

import litellm
from nexus.config import settings
from nexus.tracing.structured_logger import get_logger
from nexus.tracing.omium_wrapper import start_span

logger = get_logger("BlastRadius")

# Revenue config (override via .env)
REVENUE_PER_USER_PER_MINUTE = float(os.getenv("REVENUE_PER_USER_PER_MINUTE", "0.05"))
TOTAL_ACTIVE_USERS           = int(os.getenv("TOTAL_ACTIVE_USERS", "50000"))

_PROMPT = """\
You are a blast radius estimator for a software incident.

Incident details:
- Service: {service}
- Root cause: {root_cause}
- Affected files: {affected_files}
- Stack trace snippet: {stack_trace}

Known service dependency map (estimate if not provided):
{dependency_map}

Your job:
1. List all downstream services likely affected (max 8)
2. Estimate what fraction of {total_users} active users are impacted (0.0–1.0)
3. Assign a blast_radius_score from 0.0 (isolated) to 1.0 (total outage)
4. Write one sentence explaining the blast radius

Return ONLY valid JSON:
{{
  "affected_services": ["service-a", "service-b"],
  "user_impact_fraction": 0.35,
  "blast_radius_score": 0.6,
  "explanation": "..."
}}
"""


async def estimate_blast_radius(state: dict[str, Any]) -> dict[str, Any]:
    """
    LangGraph node: estimate blast radius of current incident.
    Runs after Investigator, before Fix Agent.
    """
    with start_span("blast_radius_estimation") as span:
        incident_id   = state.get("incident_id", "")
        service       = state.get("service", "unknown")
        root_cause    = state.get("hypothesis", "Unknown root cause")
        affected_files = state.get("affected_files", [])
        stack_trace   = (state.get("stack_trace", "") or "")[:500]
        dependency_map = state.get("dependency_map", "Not provided")

        prompt = _PROMPT.format(
            service=service,
            root_cause=root_cause,
            affected_files=json.dumps(affected_files),
            stack_trace=stack_trace,
            dependency_map=dependency_map,
            total_users=TOTAL_ACTIVE_USERS,
        )

        logger.info("blast_radius_estimating", incident_id=incident_id, service=service)

        try:
            kwargs: dict[str, Any] = {
                "model": settings.LITELLM_MODEL,
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": 400,
                "temperature": 0.1,
            }
            if settings.LITELLM_API_KEY:
                kwargs["api_key"] = settings.LITELLM_API_KEY
            if settings.LITELLM_BASE_URL:
                kwargs["base_url"] = settings.LITELLM_BASE_URL

            resp = await litellm.acompletion(**kwargs)
            raw = resp.choices[0].message.content or "{}"

            # Strip markdown fences if present
            if "```" in raw:
                raw = raw.split("```")[1]
                if raw.startswith("json"):
                    raw = raw[4:]

            data = json.loads(raw.strip())
        except (json.JSONDecodeError, Exception) as e:
            logger.warning("blast_radius_llm_failed", error=str(e))
            data = {
                "affected_services": [service],
                "user_impact_fraction": 0.1,
                "blast_radius_score": 0.2,
                "explanation": "Could not estimate blast radius — defaulting to minimal impact.",
            }

        affected_services    = data.get("affected_services", [service])
        user_impact_fraction = float(data.get("user_impact_fraction", 0.1))
        blast_score          = float(data.get("blast_radius_score", 0.2))
        explanation          = data.get("explanation", "")

        user_impact          = int(TOTAL_ACTIVE_USERS * user_impact_fraction)
        revenue_per_minute   = round(user_impact * REVENUE_PER_USER_PER_MINUTE, 2)

        span.set_attribute("incident_id",        incident_id)
        span.set_attribute("affected_services",  json.dumps(affected_services))
        span.set_attribute("user_impact",        user_impact)
        span.set_attribute("revenue_per_minute", revenue_per_minute)
        span.set_attribute("blast_radius_score", blast_score)

        logger.info(
            "blast_radius_estimated",
            incident_id=incident_id,
            affected_services=affected_services,
            user_impact=user_impact,
            revenue_per_minute=revenue_per_minute,
            blast_radius_score=blast_score,
        )

        return {
            **state,
            "blast_radius": {
                "affected_services":   affected_services,
                "user_impact":         user_impact,
                "revenue_per_minute":  revenue_per_minute,
                "blast_radius_score":  blast_score,
                "explanation":         explanation,
            },
        }


def format_blast_radius_slack(blast: dict) -> str:
    """Format blast radius data for Slack message prepend."""
    svcs  = ", ".join(blast.get("affected_services", []))
    users = f"{blast['user_impact']:,}"
    rev   = f"₹{blast['revenue_per_minute']:.2f}"
    score = f"{blast['blast_radius_score'] * 100:.0f}%"
    return (
        f":rotating_light: *Blast Radius*: {score} — "
        f"*{users}* users impacted across *{len(blast['affected_services'])}* services "
        f"({svcs}). Estimated revenue loss: *{rev}/min*.\n"
    )
