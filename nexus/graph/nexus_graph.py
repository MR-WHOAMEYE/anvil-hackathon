"""
NEXUS LangGraph — Investigator Reasoning State Machine

5-node StateGraph implementing the self-critique reasoning loop:
  fetch_context → web_research → reason_v1 → critique → reason_v2
  
With conditional edge: confidence ≥ 0.82 → END, loop ≥ 3 → END, else → retry
"""

import json
import re
from typing import TypedDict, List, Optional

from pydantic import BaseModel, Field

from nexus.config import settings
from nexus.memory.incident_queue import IncidentDB
from nexus.memory.runbook_store import RunbookStore
from nexus.tools.github_tools import GitHubTools
from nexus.tools.research_tools import ResearchTools
from nexus.tracing.omium_wrapper import omium_child_span
from nexus.tracing.structured_logger import get_logger

logger = get_logger("NexusGraph")


# ═══════════════════════════════════════════════════
# Pydantic Models for LLM Output Validation
# ═══════════════════════════════════════════════════

class ReasoningOutput(BaseModel):
    """Validated LLM reasoning output."""
    hypothesis: str = Field(..., min_length=5)
    root_cause_category: str = Field(..., pattern=r"^(regression|dependency|config|infra)$")
    affected_files: List[str] = Field(default_factory=list)
    suggested_fix: str = Field(..., min_length=5)
    confidence: float = Field(..., ge=0.0, le=1.0)
    action: str = Field(..., pattern=r"^(open_pr|file_ticket|escalate|monitor)$")


class CritiqueOutput(BaseModel):
    """Validated LLM critique output."""
    critique: str = Field(..., min_length=10)


# ═══════════════════════════════════════════════════
# LangGraph State
# ═══════════════════════════════════════════════════

class InvestigatorState(TypedDict):
    """Full state for the Investigator reasoning loop."""
    # Input from Signal agent
    signal: dict
    incident_id: str
    parent_span_id: str
    # Context collected by fetch_context node
    stack_trace: str
    git_blame: str
    deploys: list
    memory_recall: list
    research_findings: str
    # Reasoning results
    hypothesis_v1: str
    critique: str
    hypothesis_v2: str
    confidence: float
    confidence_v1: float
    confidence_v2: float
    # Control flow
    loop_count: int
    action: str
    # Final output
    affected_files: list
    suggested_fix: str
    root_cause_category: str
    research_sources: list


# ═══════════════════════════════════════════════════
# Shared Tool Instances
# ═══════════════════════════════════════════════════

_github_tools = GitHubTools()
_research_tools = ResearchTools()
_runbook_store = RunbookStore()
_db = IncidentDB()


def _parse_llm_json(content: str) -> dict:
    """Extract and parse JSON from LLM response, handling markdown fences."""
    content = content.strip()
    if "```" in content:
        match = re.search(r"```(?:json)?\s*(.*?)\s*```", content, re.DOTALL)
        if match:
            content = match.group(1)
    return json.loads(content)


async def _call_llm(messages: list, max_tokens: int = 1000) -> str:
    """Call LiteLLM and return response content. Supports custom base_url for NVIDIA NIM etc."""
    try:
        import litellm
        kwargs = dict(
            model=settings.LITELLM_MODEL,
            messages=messages,
            api_key=settings.LITELLM_API_KEY,
            temperature=0.2,
            max_tokens=max_tokens,
        )
        if settings.LITELLM_BASE_URL:
            kwargs["base_url"] = settings.LITELLM_BASE_URL
        response = await litellm.acompletion(**kwargs)
        return response.choices[0].message.content.strip()
    except ImportError:
        logger.warning("litellm_not_available")
        return json.dumps({
            "hypothesis": "LLM unavailable — manual investigation required",
            "root_cause_category": "config",
            "affected_files": [],
            "suggested_fix": "Review error manually",
            "confidence": 0.3,
            "action": "escalate"
        })
    except Exception as e:
        logger.error("llm_call_failed", error=str(e))
        raise


# ═══════════════════════════════════════════════════
# Node 1: fetch_context
# ═══════════════════════════════════════════════════

async def fetch_context_node(state: InvestigatorState) -> dict:
    """
    Gather context: stack trace, git blame, deploys, memory recall.

    Tools used: PyGithub (blame), LlamaIndex/ChromaDB (memory recall)
    """
    incident_id = state.get("incident_id", "")
    signal = state.get("signal", {})
    span_id = state.get("parent_span_id", "")

    with omium_child_span("fetch_context", parent_id=span_id, attributes={"tools": "git_blame,llamaindex"}) as span:
        # Extract stack trace from signal
        payload = signal.get("raw_payload", {})
        stack_trace = ""

        # Try extracting from Sentry format
        if "event" in payload:
            event = payload.get("event", {})
            exceptions = event.get("exception", {}).get("values", [])
            if exceptions:
                stack_trace = exceptions[0].get("value", "")
                frames = exceptions[0].get("stacktrace", {}).get("frames", [])
                if frames:
                    stack_trace += "\n" + "\n".join(
                        f"  {f.get('filename', '?')}:{f.get('lineno', '?')} in {f.get('function', '?')}"
                        for f in frames[-5:]
                    )

        if not stack_trace:
            stack_trace = payload.get("stack_trace", payload.get("message", json.dumps(payload)[:1000]))

        # Fetch git blame for affected files
        git_blame = ""
        affected_paths = payload.get("affected_files", [])
        if affected_paths:
            blame_result = await _github_tools.get_git_blame(affected_paths[0])
            if blame_result:
                git_blame = blame_result

        # Fetch recent deploys
        deploys = await _github_tools.get_recent_deploys(limit=5)

        # Search ChromaDB for similar past incidents
        memory_recall = _runbook_store.search(stack_trace[:500], top_k=2)

        # Update agent state
        await _db.upsert_agent_state(
            incident_id=incident_id,
            agent_name="investigator",
            current_step="fetch_context",
            last_tool_call="git_blame,llamaindex",
            confidence=0.0,
            hypothesis="Gathering context..."
        )

        span.set_attribute("stack_trace_length", len(stack_trace))
        span.set_attribute("memory_hits", len(memory_recall))

        logger.info(
            "context_fetched",
            incident_id=incident_id[:8],
            stack_trace_len=len(stack_trace),
            blame_available=bool(git_blame),
            deploys_count=len(deploys),
            memory_hits=len(memory_recall)
        )

    return {
        "stack_trace": stack_trace,
        "git_blame": git_blame,
        "deploys": deploys,
        "memory_recall": memory_recall
    }


# ═══════════════════════════════════════════════════
# Node 2: web_research
# ═══════════════════════════════════════════════════

async def web_research_node(state: InvestigatorState) -> dict:
    """
    Web research via Tavily + Firecrawl. Skip if strong memory hit.

    Tools used: Tavily (search), Firecrawl (deep scrape)
    """
    incident_id = state.get("incident_id", "")
    span_id = state.get("parent_span_id", "")
    memory_recall = state.get("memory_recall", [])

    with omium_child_span("web_research", parent_id=span_id, attributes={"tools": "tavily,firecrawl"}) as span:
        # Check for strong memory hit (similarity > 0.8)
        if memory_recall and len(memory_recall) > 0:
            top_hit = memory_recall[0]
            similarity = top_hit.get("similarity", 0.0)
            if similarity > 0.8:
                logger.info("strong_memory_hit", similarity=similarity, action="skipping_web_research")
                span.set_attribute("memory_hit_skip", True)

                await _db.upsert_agent_state(
                    incident_id=incident_id,
                    agent_name="investigator",
                    current_step="web_research_skipped",
                    last_tool_call="memory_recall",
                    confidence=0.0,
                    hypothesis="Strong memory hit — using recalled context"
                )

                return {
                    "research_findings": top_hit.get("document", ""),
                    "research_sources": ["chromadb:memory_recall"]
                }

        # Extract error info for search query
        stack_trace = state.get("stack_trace", "")
        error_class = stack_trace.split("\n")[0][:100] if stack_trace else "production error"

        # Run research pipeline
        research_result = await _research_tools.research_pipeline(
            error_class=error_class,
            scrape_top_n=3
        )

        await _db.upsert_agent_state(
            incident_id=incident_id,
            agent_name="investigator",
            current_step="web_research",
            last_tool_call="tavily,firecrawl",
            confidence=0.0,
            hypothesis="Research complete, preparing reasoning..."
        )

        span.set_attribute("sources_found", len(research_result.get("research_sources", [])))

        logger.info(
            "web_research_complete",
            incident_id=incident_id[:8],
            sources=len(research_result.get("research_sources", []))
        )

    return {
        "research_findings": research_result.get("research_findings", ""),
        "research_sources": research_result.get("research_sources", [])
    }


# ═══════════════════════════════════════════════════
# Node 3: reason_v1 (initial hypothesis)
# ═══════════════════════════════════════════════════

async def reason_v1_node(state: InvestigatorState) -> dict:
    """
    Generate initial hypothesis using LLM with all gathered evidence.

    Uses the SRE reasoning prompt with full context injection.
    """
    incident_id = state.get("incident_id", "")
    span_id = state.get("parent_span_id", "")
    loop_count = state.get("loop_count", 0)

    with omium_child_span("reason_v1", parent_id=span_id) as span:
        # Format deploys
        deploys_text = json.dumps(state.get("deploys", []), indent=2, default=str)

        # Format memory recall
        memory_text = ""
        for hit in state.get("memory_recall", []):
            if isinstance(hit, dict):
                memory_text += f"- {hit.get('document', str(hit))}\n"
            else:
                memory_text += f"- {str(hit)}\n"

        prompt = f"""You are a senior SRE with 10 years of experience investigating production incidents.

Given the following evidence, identify the root cause of this incident.

Stack trace:
{state.get('stack_trace', 'N/A')[:3000]}

Git blame for affected area:
{state.get('git_blame', 'N/A')[:1000]}

Recent deploy history (last 5):
{deploys_text[:1000]}

Similar past incidents from runbook memory:
{memory_text if memory_text else 'None found'}

Web research findings (CVEs, StackOverflow, GitHub issues):
{state.get('research_findings', 'N/A')[:4000]}

Previous hypothesis (empty on first pass):
{state.get('hypothesis_v1', '')}

Critique of previous hypothesis (empty on first pass):
{state.get('critique', '')}

Respond ONLY in valid JSON with this exact schema, no text outside the JSON:
{{
  "hypothesis": "Plain English explanation of root cause in 1-2 sentences",
  "root_cause_category": "regression|dependency|config|infra",
  "affected_files": ["path/to/file.py"],
  "suggested_fix": "Exact description of what code change to make",
  "confidence": 0.0,
  "action": "open_pr|file_ticket|escalate|monitor"
}}"""

        content = await _call_llm([{"role": "user", "content": prompt}])

        try:
            parsed = _parse_llm_json(content)
            reasoning = ReasoningOutput(**parsed)
        except Exception as e:
            logger.error("reason_v1_parse_failed", error=str(e))
            reasoning = ReasoningOutput(
                hypothesis="Unable to parse LLM reasoning output",
                root_cause_category="config",
                affected_files=[],
                suggested_fix="Manual investigation required",
                confidence=0.3,
                action="escalate"
            )

        new_loop_count = loop_count + 1

        await _db.upsert_agent_state(
            incident_id=incident_id,
            agent_name="investigator",
            current_step="reason_v1",
            last_tool_call="litellm",
            confidence=reasoning.confidence,
            hypothesis=reasoning.hypothesis
        )

        span.set_attribute("confidence", reasoning.confidence)
        span.set_attribute("loop", new_loop_count)

        logger.info(
            "hypothesis_v1",
            incident_id=incident_id[:8],
            confidence=reasoning.confidence,
            loop=new_loop_count,
            category=reasoning.root_cause_category
        )

    return {
        "hypothesis_v1": reasoning.hypothesis,
        "confidence": reasoning.confidence,
        "confidence_v1": reasoning.confidence,
        "loop_count": new_loop_count,
        "action": reasoning.action,
        "affected_files": reasoning.affected_files,
        "suggested_fix": reasoning.suggested_fix,
        "root_cause_category": reasoning.root_cause_category
    }


# ═══════════════════════════════════════════════════
# Node 4: critique (adversarial challenge)
# ═══════════════════════════════════════════════════

async def critique_node(state: InvestigatorState) -> dict:
    """
    Generate adversarial critique of the current hypothesis.

    Challenges assumptions, identifies gaps, and proposes alternatives.
    """
    incident_id = state.get("incident_id", "")
    span_id = state.get("parent_span_id", "")

    with omium_child_span("critique", parent_id=span_id) as span:
        stack_summary = state.get("stack_trace", "")[:500]

        prompt = f"""Here is a hypothesis about a production incident. Your job is to find every flaw
in this reasoning. Be adversarial. What did it miss? What assumptions are wrong?
What would a skeptical senior SRE challenge? What alternative explanations exist?

Hypothesis: {state.get('hypothesis_v1', '')}
Evidence summary: {stack_summary}

Return ONLY a JSON object: {{"critique": "your detailed critique here"}}"""

        content = await _call_llm([{"role": "user", "content": prompt}], max_tokens=500)

        try:
            parsed = _parse_llm_json(content)
            critique_result = CritiqueOutput(**parsed)
            critique_text = critique_result.critique
        except Exception as e:
            logger.error("critique_parse_failed", error=str(e))
            critique_text = "Unable to generate critique — proceeding with current hypothesis."

        await _db.upsert_agent_state(
            incident_id=incident_id,
            agent_name="investigator",
            current_step="critique",
            last_tool_call="litellm",
            confidence=state.get("confidence", 0.0),
            hypothesis=state.get("hypothesis_v1", "")
        )

        logger.info("critique_generated", incident_id=incident_id[:8])

    return {"critique": critique_text}


# ═══════════════════════════════════════════════════
# Node 5: reason_v2 (revised hypothesis)
# ═══════════════════════════════════════════════════

async def reason_v2_node(state: InvestigatorState) -> dict:
    """
    Revise hypothesis in light of critique. Same prompt as reason_v1
    but with hypothesis_v1 and critique populated.
    """
    incident_id = state.get("incident_id", "")
    span_id = state.get("parent_span_id", "")

    with omium_child_span("reason_v2", parent_id=span_id) as span:
        deploys_text = json.dumps(state.get("deploys", []), indent=2, default=str)
        memory_text = "\n".join(
            f"- {hit.get('document', str(hit))}" if isinstance(hit, dict) else f"- {hit}"
            for hit in state.get("memory_recall", [])
        )

        prompt = f"""You are a senior SRE with 10 years of experience investigating production incidents.

Given the following evidence, identify the root cause of this incident.

Stack trace:
{state.get('stack_trace', 'N/A')[:3000]}

Git blame for affected area:
{state.get('git_blame', 'N/A')[:1000]}

Recent deploy history (last 5):
{deploys_text[:1000]}

Similar past incidents from runbook memory:
{memory_text if memory_text else 'None found'}

Web research findings (CVEs, StackOverflow, GitHub issues):
{state.get('research_findings', 'N/A')[:4000]}

Previous hypothesis (empty on first pass):
{state.get('hypothesis_v1', '')}

Critique of previous hypothesis (empty on first pass):
{state.get('critique', '')}

Respond ONLY in valid JSON with this exact schema, no text outside the JSON:
{{
  "hypothesis": "Plain English explanation of root cause in 1-2 sentences",
  "root_cause_category": "regression|dependency|config|infra",
  "affected_files": ["path/to/file.py"],
  "suggested_fix": "Exact description of what code change to make",
  "confidence": 0.0,
  "action": "open_pr|file_ticket|escalate|monitor"
}}"""

        content = await _call_llm([{"role": "user", "content": prompt}])

        try:
            parsed = _parse_llm_json(content)
            reasoning = ReasoningOutput(**parsed)
        except Exception as e:
            logger.error("reason_v2_parse_failed", error=str(e))
            reasoning = ReasoningOutput(
                hypothesis=state.get("hypothesis_v1", "Unable to revise hypothesis"),
                root_cause_category=state.get("root_cause_category", "config"),
                affected_files=state.get("affected_files", []),
                suggested_fix=state.get("suggested_fix", "Manual investigation required"),
                confidence=state.get("confidence", 0.3),
                action="escalate"
            )

        await _db.upsert_agent_state(
            incident_id=incident_id,
            agent_name="investigator",
            current_step="reason_v2",
            last_tool_call="litellm",
            confidence=reasoning.confidence,
            hypothesis=reasoning.hypothesis
        )

        span.set_attribute("confidence", reasoning.confidence)

        logger.info(
            "hypothesis_v2",
            incident_id=incident_id[:8],
            confidence=reasoning.confidence,
            category=reasoning.root_cause_category
        )

    return {
        "hypothesis_v2": reasoning.hypothesis,
        "hypothesis_v1": reasoning.hypothesis,  # Update for next loop iteration
        "confidence": reasoning.confidence,
        "confidence_v2": reasoning.confidence,
        "action": reasoning.action,
        "affected_files": reasoning.affected_files,
        "suggested_fix": reasoning.suggested_fix,
        "root_cause_category": reasoning.root_cause_category
    }


# ═══════════════════════════════════════════════════
# Confidence Router (Conditional Edge)
# ═══════════════════════════════════════════════════

def confidence_router(state: InvestigatorState) -> str:
    """
    Route based on confidence score and loop count.

    Returns:
        'act' if confidence ≥ 0.82
        'escalate' if loop_count ≥ 3
        'retry' otherwise (loops back to reason_v1)
    """
    confidence = state.get("confidence", 0.0)
    loop_count = state.get("loop_count", 0)

    if confidence >= settings.CONFIDENCE_THRESHOLD:
        logger.info("confidence_gate_passed", confidence=confidence, action="act")
        return "act"
    elif loop_count >= settings.MAX_REASONING_LOOPS:
        logger.info("max_loops_reached", loop_count=loop_count, confidence=confidence, action="escalate")
        return "escalate"
    else:
        logger.info("confidence_retry", confidence=confidence, loop=loop_count, action="retry")
        return "retry"


# ═══════════════════════════════════════════════════
# Graph Compilation
# ═══════════════════════════════════════════════════

def build_investigator_graph():
    """
    Build and compile the LangGraph StateGraph for the Investigator.

    Graph topology:
        fetch_context → web_research → reason_v1 → critique → reason_v2
        reason_v2 → {act: END, escalate: END, retry: reason_v1}

    Returns:
        Compiled LangGraph instance
    """
    from langgraph.graph import StateGraph, END

    graph = StateGraph(InvestigatorState)

    graph.add_node("fetch_context", fetch_context_node)
    graph.add_node("web_research", web_research_node)
    graph.add_node("reason_v1", reason_v1_node)
    graph.add_node("critique", critique_node)
    graph.add_node("reason_v2", reason_v2_node)

    graph.set_entry_point("fetch_context")
    graph.add_edge("fetch_context", "web_research")
    graph.add_edge("web_research", "reason_v1")
    graph.add_edge("reason_v1", "critique")
    graph.add_edge("critique", "reason_v2")

    graph.add_conditional_edges(
        "reason_v2",
        confidence_router,
        {"act": END, "escalate": END, "retry": "reason_v1"}
    )

    return graph.compile()


# Lazy compilation — compiled on first use
_compiled_graph = None


def get_compiled_graph():
    """Get or build the compiled investigator graph."""
    global _compiled_graph
    if _compiled_graph is None:
        _compiled_graph = build_investigator_graph()
    return _compiled_graph
