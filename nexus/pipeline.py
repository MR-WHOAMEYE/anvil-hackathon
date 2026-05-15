"""
nexus/pipeline.py — Full Autonomous Agent Pipeline (Direct Execution)

Runs all 5 agents + all 14 features in sequence when Temporal is unavailable.
This is the production fallback that executes everything directly in-process.

Execution order:
  1. Signal Agent          → classify + dedup
  2. Incident Memory       → retrieve similar past incidents (F04)
  3. Blast Radius          → estimate impact (F02)
  4. Investigator Agent    → root cause analysis (LangGraph loop)
  5. Fix Agent             → PR creation
  6. Evidence PDF          → screenshot + PDF (F08) [background]
  7. Comms Agent           → Slack + Jira + Voice (F09)
  8. SLA Tracker start     → background timer (F11)
  9. Multi-Repo search     → upstream issue (F10) [background]
  10. Rollback Agent       → 10-min wait + revert if needed (F03) [background]
  11. Runbook Agent        → Notion update (includes F05 improvement)
  12. Incident memory store → persist to ChromaDB (F04)
  13. Causal Graph         → link related incidents (F14)
  14. Engineer Profiling   → update routing profiles (F06)
  15. War Room broadcasts  → update WebSocket clients (F07) throughout
"""

import asyncio
import time
import uuid
from typing import Optional

from nexus.config import settings
from nexus.memory.incident_queue import IncidentDB
from nexus.tracing.structured_logger import get_logger
from nexus.warroom.manager import war_room

logger = get_logger("Pipeline")


async def run_full_pipeline(
    payload: dict,
    source: str,
    incident_id: str,
    db: IncidentDB,
) -> dict:
    """
    Execute the complete 5-agent + 14-feature pipeline.

    Args:
        payload:     Raw webhook payload
        source:      Source system (github, sentry, slack, etc.)
        incident_id: Pre-assigned incident UUID
        db:          IncidentDB singleton

    Returns:
        dict with all results from every agent and feature
    """
    started_at = time.time()
    results: dict = {"incident_id": incident_id}

    # ── Step 1: Signal Agent ─────────────────────────────────────────────────
    signal_state = None
    try:
        await war_room.agent_started("signal", incident_id, "classify")
        from nexus.agents.signal_agent import SignalAgent
        agent = SignalAgent(db=db)
        signal_state = await agent.run(payload)
        incident_id = signal_state.get("incident_id", incident_id)
        results["incident_id"] = incident_id
        results["signal"] = signal_state

        severity     = signal_state.get("severity", "P3")
        service      = signal_state.get("affected_service", payload.get("service", "unknown"))
        error_type   = signal_state.get("signal_type", payload.get("error_type", "unknown"))
        deploy_sha   = payload.get("deploy_sha", payload.get("release", ""))

        await war_room.agent_done("signal", incident_id)
        await war_room.new_incident(incident_id, source, error_type, severity)

        # Start SLA tracking (F11) — background, non-blocking
        from nexus.features.sla_tracker import start_sla_tracking
        start_sla_tracking(incident_id, severity)

        if not signal_state.get("should_investigate", True):
            logger.info("pipeline_skipped_duplicate", incident_id=incident_id)
            return results

    except Exception as e:
        await war_room.agent_failed("signal", incident_id, str(e))
        await war_room.log_line("signal", f"Signal agent failed: {e}", "error")
        logger.error("pipeline_signal_failed", error=str(e))
        return results

    # ── Step 2: Incident Memory retrieval (F04) ──────────────────────────────
    memory_context = ""
    memory_matches = []
    try:
        await war_room.tool_call("investigator", incident_id, "memory_retrieval")
        from nexus.features.incident_memory import retrieve_similar_incidents
        error_msg = payload.get("message", payload.get("error_type", ""))
        memory_matches = retrieve_similar_incidents(error_msg, service=service, top_k=3)
        if memory_matches:
            from nexus.features.incident_memory import memory_store
            memory_context = memory_store.format_for_llm(memory_matches)
            await war_room.log_line(
                "investigator",
                f"Memory: {len(memory_matches)} similar past incidents found "
                f"(top score: {memory_matches[0]['similarity']:.0%})"
            )
        results["memory_matches"] = memory_matches
    except Exception as e:
        logger.warning("pipeline_memory_failed", error=str(e))

    # Inject memory context into payload for graph to use
    if memory_context:
        payload["_memory_context"] = memory_context

    # ── Step 3: Causal Graph — register incident (F14) ───────────────────────
    try:
        from nexus.features.causal_graph import build_causal_links
        import uuid as _uuid
        trace_id = str(_uuid.uuid4())
        causal = await build_causal_links(incident_id, trace_id, deploy_sha, service)
        results["causal"] = causal
        if causal.get("causal_links", 0) > 0:
            await war_room.log_line(
                "signal",
                f"Causal link: {causal['causal_links']} related incident(s) from deploy {deploy_sha[:8]}"
            )
    except Exception as e:
        logger.warning("pipeline_causal_failed", error=str(e))

    # ── Step 4: Investigator Agent ───────────────────────────────────────────
    investigation = None
    try:
        await war_room.agent_started("investigator", incident_id, "fetch_context")
        from nexus.agents.investigator_agent import InvestigatorAgent
        investigator = InvestigatorAgent(db=db)

        # Broadcast confidence updates via war room during investigation
        original_upsert = db.upsert_agent_state
        async def _tracked_upsert(*args, **kwargs):
            conf = kwargs.get("confidence", 0.0)
            step = kwargs.get("current_step", "")
            tool = kwargs.get("last_tool_call", "")
            agent_name = kwargs.get("agent_name", "")
            if conf and conf > 0:
                await war_room.confidence_update(incident_id, conf, 1, step)
            if tool:
                await war_room.tool_call(agent_name, incident_id, tool)
            return await original_upsert(*args, **kwargs)
        db.upsert_agent_state = _tracked_upsert

        investigation = await investigator.run(signal_state)
        db.upsert_agent_state = original_upsert  # restore

        confidence = investigation.get("confidence", 0.0)
        results["investigation"] = investigation

        await war_room.confidence_update(
            incident_id, confidence, investigation.get("loop_count", 1),
            investigation.get("action", "")
        )
        await war_room.agent_done("investigator", incident_id, confidence)
        await war_room.log_line(
            "investigator",
            f"Root cause: {investigation.get('hypothesis', '')[:120]} "
            f"(conf: {confidence:.0%}, action: {investigation.get('action')})"
        )
    except Exception as e:
        await war_room.agent_failed("investigator", incident_id, str(e))
        logger.error("pipeline_investigator_failed", error=str(e))
        return results

    # ── Step 5: Blast Radius (F02) ───────────────────────────────────────────
    blast_radius = {}
    try:
        await war_room.tool_call("investigator", incident_id, "blast_radius_estimation")
        from nexus.features.blast_radius import estimate_blast_radius
        blast_state = {
            **signal_state,
            "hypothesis": investigation.get("hypothesis", ""),
            "affected_files": investigation.get("affected_files", []),
            "stack_trace": payload.get("stack_trace", ""),
        }
        blast_result = await estimate_blast_radius(blast_state)
        blast_radius = blast_result.get("blast_radius", {})
        results["blast_radius"] = blast_radius
        if blast_radius:
            await war_room.log_line(
                "investigator",
                f"Blast radius: {len(blast_radius.get('affected_services', []))} services, "
                f"{blast_radius.get('user_impact', 0):,} users, "
                f"₹{blast_radius.get('revenue_per_minute', 0):.2f}/min"
            )
    except Exception as e:
        logger.warning("pipeline_blast_radius_failed", error=str(e))

    # ── Step 6: Fix Agent ────────────────────────────────────────────────────
    fix_result = {}
    try:
        await war_room.agent_started("fix", incident_id, "generate_patch")
        from nexus.agents.fix_agent import FixAgent
        fix_agent = FixAgent(db=db)
        fix_result = await fix_agent.run(investigation)
        results["fix"] = fix_result
        pr_url = fix_result.get("pr_url", "")
        await war_room.agent_done("fix", incident_id)
        await war_room.log_line(
            "fix",
            f"PR: {pr_url}" if pr_url else "No PR created (confidence below threshold or no files)"
        )
    except Exception as e:
        await war_room.agent_failed("fix", incident_id, str(e))
        logger.error("pipeline_fix_failed", error=str(e))

    pr_url     = fix_result.get("pr_url", "")
    commit_url = payload.get("commit_url", "")
    sentry_url = payload.get("sentry_url", "")

    # ── Step 7: Background tasks (non-blocking) ──────────────────────────────

    # Evidence PDF (F08) — fire and forget
    async def _gen_pdf():
        try:
            from nexus.features.evidence_pdf import generate_evidence_pdf
            await generate_evidence_pdf(
                incident_id=incident_id,
                service=service,
                severity=severity,
                root_cause=investigation.get("hypothesis", ""),
                blast_radius=blast_radius,
                pr_url=pr_url,
                commit_url=commit_url,
                sentry_url=sentry_url,
                timeline=[
                    {"time": time.strftime("%H:%M:%S"), "event": "Incident detected", "agent": "Signal"},
                    {"time": time.strftime("%H:%M:%S"), "event": "Root cause identified", "agent": "Investigator"},
                    {"time": time.strftime("%H:%M:%S"), "event": "Fix PR created", "agent": "Fix"},
                ]
            )
        except Exception as e:
            logger.warning("pipeline_evidence_pdf_failed", error=str(e))

    asyncio.create_task(_gen_pdf())

    # Multi-Repo Intelligence (F10) — fire and forget
    async def _multi_repo():
        try:
            from nexus.features.multi_repo import cross_repo_investigation
            await cross_repo_investigation(
                incident_id=incident_id,
                service=service,
                error_type=error_type,
                root_cause=investigation.get("hypothesis", ""),
                affected_files=investigation.get("affected_files", []),
                pr_url=pr_url,
            )
        except Exception as e:
            logger.warning("pipeline_multi_repo_failed", error=str(e))

    asyncio.create_task(_multi_repo())

    # Autonomous Rollback (F03) — only if confidence is high + blast score is high
    if (investigation.get("confidence", 0) >= settings.ROLLBACK_CONFIDENCE_THRESHOLD
            and blast_radius.get("blast_radius_score", 0) >= settings.ROLLBACK_BLAST_THRESHOLD
            and pr_url):
        async def _rollback():
            try:
                from nexus.features.rollback_agent import attempt_rollback
                rb = await attempt_rollback(
                    incident_id=incident_id,
                    root_cause=investigation.get("hypothesis", ""),
                    confidence=investigation.get("confidence", 0),
                    deploy_sha=deploy_sha,
                    blast_radius_score=blast_radius.get("blast_radius_score", 0),
                )
                if rb.get("triggered"):
                    await war_room.log_line(
                        "fix",
                        f"AUTONOMOUS ROLLBACK triggered — {rb.get('rollback_pr_url', '')}",
                        "error"
                    )
            except Exception as e:
                logger.warning("pipeline_rollback_failed", error=str(e))
        asyncio.create_task(_rollback())

    # ── Step 8: Comms Agent ──────────────────────────────────────────────────
    try:
        await war_room.agent_started("comms", incident_id, "post_slack")

        # Engineer routing (F06)
        routing_msg = ""
        try:
            from nexus.features.engineer_profiling import EngineerProfileStore
            store = EngineerProfileStore()
            match = store.find_best_engineer(error_type)
            routing_msg = store.format_slack_routing(match)
        except Exception:
            pass

        from nexus.agents.comms_agent import CommsAgent

        # Patch investigation to include blast radius and routing info
        enhanced_investigation = {
            **investigation,
            "_blast_radius_msg": (
                f"Blast radius: {len(blast_radius.get('affected_services', []))} services, "
                f"{blast_radius.get('user_impact', 0):,} users, "
                f"₹{blast_radius.get('revenue_per_minute', 0):.2f}/min\n"
                if blast_radius else ""
            ),
            "_routing_msg": routing_msg,
        }

        comms_agent = CommsAgent(db=db)
        comms_result = await comms_agent.run(enhanced_investigation, fix_result)
        results["comms"] = comms_result
        await war_room.agent_done("comms", incident_id)
        await war_room.log_line("comms", "Slack + Jira notifications sent")

        # Voice briefing for P0/P1 (F09) — after comms, non-blocking
        if severity in ("P0", "P1"):
            async def _voice():
                try:
                    from nexus.features.voice_briefing import make_voice_briefing
                    await make_voice_briefing(
                        incident_id=incident_id,
                        severity=severity,
                        service=service,
                        root_cause=investigation.get("hypothesis", ""),
                        blast_radius=blast_radius,
                        pr_url=pr_url,
                    )
                except Exception as e:
                    logger.warning("pipeline_voice_failed", error=str(e))
            asyncio.create_task(_voice())

    except Exception as e:
        await war_room.agent_failed("comms", incident_id, str(e))
        logger.error("pipeline_comms_failed", error=str(e))

    # ── Step 9: Runbook Agent ────────────────────────────────────────────────
    try:
        await war_room.agent_started("runbook", incident_id, "update_notion")
        from nexus.agents.runbook_agent import RunbookAgent
        runbook_agent = RunbookAgent(db=db)
        runbook_result = await runbook_agent.run(investigation, fix_result)
        results["runbook"] = runbook_result

        # Runbook auto-improvement (F05) — enhance the Notion page we just wrote
        asyncio.create_task(_improve_runbook(
            incident_id, service, error_type, investigation, fix_result, blast_radius
        ))

        await war_room.agent_done("runbook", incident_id)
        await war_room.log_line("runbook", "Runbook updated + memory stored")
    except Exception as e:
        await war_room.agent_failed("runbook", incident_id, str(e))
        logger.error("pipeline_runbook_failed", error=str(e))

    # ── Step 10: Store resolved incident in memory (F04) ────────────────────
    try:
        from nexus.features.incident_memory import store_resolved_incident
        resolution_minutes = (time.time() - started_at) / 60
        store_resolved_incident(
            incident_id=incident_id,
            service=service,
            error_type=error_type,
            root_cause=investigation.get("hypothesis", ""),
            fix_applied=investigation.get("suggested_fix", ""),
            resolution_time_minutes=round(resolution_minutes, 1),
            blast_radius=blast_radius,
            tags=[service, error_type, severity],
        )
        await war_room.log_line(
            "runbook",
            f"Incident stored in ChromaDB memory ({resolution_minutes:.1f} min resolution)"
        )
    except Exception as e:
        logger.warning("pipeline_memory_store_failed", error=str(e))

    # ── Done ─────────────────────────────────────────────────────────────────
    total_sec = time.time() - started_at
    await war_room.log_line(
        "system",
        f"Pipeline complete in {total_sec:.1f}s — incident {incident_id[:8]}",
        "success"
    )
    logger.info("pipeline_complete",
                incident_id=incident_id,
                duration_seconds=round(total_sec, 1),
                severity=severity,
                confidence=investigation.get("confidence", 0))
    return results


async def _improve_runbook(incident_id, service, error_type, investigation, fix_result, blast_radius):
    """Background task: improve Notion runbook after the base agent writes it."""
    try:
        from nexus.features.runbook_improvement import improve_runbook
        await improve_runbook(
            incident_id=incident_id,
            service=service,
            error_type=error_type,
            root_cause=investigation.get("hypothesis", ""),
            fix_applied=investigation.get("suggested_fix", ""),
            resolution_minutes=(time.time() % 3600) / 60,  # approx
            blast_radius=blast_radius or None,
        )
    except Exception as e:
        logger.warning("pipeline_runbook_improve_failed", error=str(e))
