"""
NEXUS Investigator Agent — Agent 2: Root Cause Analysis Engine

Core reasoning agent that runs the LangGraph state machine to produce
a confidence-scored root cause hypothesis with self-critique loop.
"""

from typing import TypedDict, Dict, Any, List

from nexus.agents.base_agent import BaseAgent
from nexus.config import settings
from nexus.graph.nexus_graph import InvestigatorState, get_compiled_graph
from nexus.memory.incident_queue import IncidentDB
from nexus.tracing.omium_wrapper import omium_span
from nexus.tracing.structured_logger import get_logger


class InvestigationResult(TypedDict):
    """Final output from the Investigator Agent."""
    incident_id: str
    hypothesis: str
    root_cause_category: str
    affected_files: list
    suggested_fix: str
    confidence: float
    action: str
    research_sources: list
    memory_hits: list
    confidence_v1: float
    confidence_v2: float
    loop_count: int
    severity: str
    source_system: str
    raw_payload: dict
    stack_trace_summary: str


class InvestigatorAgent(BaseAgent):
    """
    Agent 2: Root Cause Investigation via LangGraph.

    Executes the 5-node reasoning state machine:
    fetch_context → web_research → reason_v1 → critique → reason_v2

    Self-critique loop continues until confidence ≥ 0.82 or max loops reached.

    Args:
        db: IncidentDB instance
    """

    def __init__(self, db: IncidentDB = None):
        super().__init__(db=db)

    @omium_span("investigate")
    async def run(self, signal_state: dict, span_id: str = None) -> InvestigationResult:
        """
        Execute the full investigation pipeline.

        Args:
            signal_state: Output from Signal Agent (SignalState dict)
            span_id: Omium parent span ID (injected by decorator)

        Returns:
            InvestigationResult with hypothesis, confidence, and fix details
        """
        incident_id = signal_state.get("incident_id", "")
        self.bind_incident(incident_id)
        self.log.info("investigation_started")

        # Update status to investigating
        await self.db.update_incident_status(incident_id, "investigating")

        # Prepare initial graph state
        initial_state: InvestigatorState = {
            "signal": signal_state,
            "incident_id": incident_id,
            "parent_span_id": span_id or "",
            "stack_trace": "",
            "git_blame": "",
            "deploys": [],
            "memory_recall": [],
            "research_findings": "",
            "hypothesis_v1": "",
            "critique": "",
            "hypothesis_v2": "",
            "confidence": 0.0,
            "confidence_v1": 0.0,
            "confidence_v2": 0.0,
            "loop_count": 0,
            "action": "",
            "affected_files": [],
            "suggested_fix": "",
            "root_cause_category": "",
            "research_sources": []
        }

        # Execute the LangGraph
        compiled_graph = get_compiled_graph()
        final_state = await compiled_graph.ainvoke(initial_state)

        # Determine final hypothesis (prefer v2 if available)
        hypothesis = final_state.get("hypothesis_v2") or final_state.get("hypothesis_v1", "")
        confidence = final_state.get("confidence", 0.0)

        # Handle escalation
        action = final_state.get("action", "escalate")
        if confidence < settings.ESCALATION_THRESHOLD and final_state.get("loop_count", 0) >= settings.MAX_REASONING_LOOPS:
            action = "escalate"

        # Update incident with investigation results
        await self.db.update_incident_status(
            incident_id,
            status="investigating",
            hypothesis=hypothesis,
            confidence=confidence,
            root_cause_cat=final_state.get("root_cause_category", "")
        )

        stack_trace = final_state.get("stack_trace", "")
        stack_summary = stack_trace[:500] if stack_trace else ""

        result = InvestigationResult(
            incident_id=incident_id,
            hypothesis=hypothesis,
            root_cause_category=final_state.get("root_cause_category", "config"),
            affected_files=final_state.get("affected_files", []),
            suggested_fix=final_state.get("suggested_fix", ""),
            confidence=confidence,
            action=action,
            research_sources=final_state.get("research_sources", []),
            memory_hits=final_state.get("memory_recall", []),
            confidence_v1=final_state.get("confidence_v1", 0.0),
            confidence_v2=final_state.get("confidence_v2", 0.0),
            loop_count=final_state.get("loop_count", 0),
            severity=signal_state.get("severity", "P3"),
            source_system=signal_state.get("source_system", ""),
            raw_payload=signal_state.get("raw_payload", {}),
            stack_trace_summary=stack_summary
        )

        self.log.info(
            "investigation_complete",
            confidence=confidence,
            confidence_v1=result["confidence_v1"],
            confidence_v2=result["confidence_v2"],
            loop_count=result["loop_count"],
            action=action,
            category=result["root_cause_category"]
        )

        return result
