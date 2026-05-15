"""
NEXUS Signal Agent — Agent 1: Classify, Deduplicate, Route

First agent in the pipeline. Receives raw webhook payloads, computes
deduplication hash, classifies signal type and severity using LLM,
and decides whether investigation should proceed.
"""

import hashlib
import json
import re
import uuid
from typing import TypedDict, Dict, Any, Optional

from pydantic import BaseModel, Field, field_validator

from nexus.agents.base_agent import BaseAgent
from nexus.config import settings
from nexus.memory.incident_queue import IncidentDB
from nexus.tracing.omium_wrapper import omium_span
from nexus.tracing.structured_logger import get_logger


# ═══════════════════════════════════════════════════
# Pydantic Models for LLM Output Validation
# ═══════════════════════════════════════════════════

class LLMClassification(BaseModel):
    """Validated LLM classification output."""
    signal_type: str = Field(..., pattern=r"^(error|security|performance|build)$")
    severity: str = Field(..., pattern=r"^(P0|P1|P2|P3)$")
    affected_service: str = Field(default="unknown")

    @field_validator("signal_type")
    @classmethod
    def validate_signal_type(cls, v):
        allowed = {"error", "security", "performance", "build"}
        if v not in allowed:
            raise ValueError(f"signal_type must be one of {allowed}")
        return v

    @field_validator("severity")
    @classmethod
    def validate_severity(cls, v):
        allowed = {"P0", "P1", "P2", "P3"}
        if v not in allowed:
            raise ValueError(f"severity must be one of {allowed}")
        return v


# ═══════════════════════════════════════════════════
# Output TypedDict
# ═══════════════════════════════════════════════════

class SignalState(TypedDict):
    """Output state from the Signal Agent."""
    raw_payload: dict
    signal_type: str
    severity: str
    source_system: str
    dedup_hash: str
    incident_id: str
    should_investigate: bool
    affected_service: str


class SignalAgent(BaseAgent):
    """
    Agent 1: Signal Classification and Deduplication.

    Processes raw webhook payloads through:
    1. Deduplication via SHA-256 hash
    2. LLM-powered signal classification
    3. Severity assignment
    4. Decision on whether to investigate

    Args:
        db: IncidentDB instance for database operations
    """

    def __init__(self, db: IncidentDB = None):
        super().__init__(db=db)

    def _normalize_stack_trace(self, trace: str) -> str:
        """
        Normalize a stack trace for consistent hashing.

        Removes line numbers, timestamps, and memory addresses
        to ensure the same logical error produces the same hash.

        Args:
            trace: Raw stack trace string

        Returns:
            Normalized trace string
        """
        if not trace:
            return ""
        # Remove line numbers
        normalized = re.sub(r"line \d+", "line N", trace)
        # Remove memory addresses
        normalized = re.sub(r"0x[0-9a-fA-F]+", "0xADDR", normalized)
        # Remove timestamps
        normalized = re.sub(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}", "TIMESTAMP", normalized)
        # Collapse whitespace
        normalized = re.sub(r"\s+", " ", normalized).strip()
        return normalized

    def _extract_error_info(self, payload: dict) -> Dict[str, str]:
        """
        Extract error type and stack trace from various webhook payload formats.

        Handles Sentry, GitHub, Linear, and Slack payload structures.

        Args:
            payload: Raw webhook payload

        Returns:
            Dict with error_type, stack_trace, and source_system
        """
        error_type = ""
        stack_trace = ""
        source_system = "unknown"

        # Sentry payload format
        if "event" in payload and "exception" in payload.get("event", {}):
            source_system = "sentry"
            event = payload["event"]
            exceptions = event.get("exception", {}).get("values", [])
            if exceptions:
                error_type = exceptions[0].get("type", "UnknownError")
                stack_trace = exceptions[0].get("value", "")
                frames = exceptions[0].get("stacktrace", {}).get("frames", [])
                if frames:
                    stack_trace += "\n" + "\n".join(
                        f"  {f.get('filename', '?')}:{f.get('lineno', '?')} in {f.get('function', '?')}"
                        for f in frames[-5:]
                    )

        # GitHub push/PR payload format
        elif "commits" in payload or "pull_request" in payload:
            source_system = "github"
            if "commits" in payload:
                error_type = "code_push"
                commits = payload.get("commits", [])
                stack_trace = json.dumps([c.get("message", "") for c in commits[:5]])
            elif "pull_request" in payload:
                error_type = "pull_request"
                pr = payload["pull_request"]
                stack_trace = f"{pr.get('title', '')} {pr.get('body', '')}"

        # Linear issue payload format
        elif "type" in payload and "data" in payload:
            source_system = "linear"
            data = payload.get("data", {})
            error_type = data.get("title", payload.get("type", "linear_event"))
            stack_trace = data.get("description", "")

        # Slack event payload format
        elif "event" in payload and "type" in payload.get("event", {}):
            source_system = "slack"
            event = payload["event"]
            error_type = event.get("type", "slack_event")
            stack_trace = event.get("text", "")

        # Generic/demo payload
        else:
            error_type = payload.get("error_type", payload.get("type", "unknown_error"))
            stack_trace = payload.get("stack_trace", payload.get("message", json.dumps(payload)))
            source_system = payload.get("source", "unknown")

        return {
            "error_type": error_type,
            "stack_trace": stack_trace,
            "source_system": source_system
        }

    def _compute_dedup_hash(self, error_type: str, stack_trace: str) -> str:
        """
        Compute SHA-256 deduplication hash.

        Args:
            error_type: Error type/class name
            stack_trace: Normalized stack trace

        Returns:
            SHA-256 hex digest string
        """
        normalized = self._normalize_stack_trace(stack_trace)
        content = f"{error_type}:{normalized}"
        return hashlib.sha256(content.encode("utf-8")).hexdigest()

    async def _classify_with_llm(self, payload: dict) -> LLMClassification:
        """
        Call LLM to classify the webhook payload.

        Args:
            payload: Raw webhook payload

        Returns:
            Validated LLMClassification object

        Raises:
            ValueError: If LLM returns invalid JSON
        """
        try:
            import litellm

            prompt = (
                "Given this webhook payload, return ONLY valid JSON with keys:\n"
                "signal_type (error|security|performance|build),\n"
                "severity (P0|P1|P2|P3),\n"
                "affected_service (string)\n\n"
                f"Payload: {json.dumps(payload, default=str)[:3000]}"
            )

            kwargs = dict(
                model=settings.LITELLM_MODEL,
                messages=[{"role": "user", "content": prompt}],
                api_key=settings.LITELLM_API_KEY,
                temperature=0.1,
                max_tokens=200,
            )
            if settings.LITELLM_BASE_URL:
                kwargs["base_url"] = settings.LITELLM_BASE_URL
            response = await litellm.acompletion(**kwargs)

            content = response.choices[0].message.content.strip()

            # Extract JSON from possible markdown fences
            if "```" in content:
                json_match = re.search(r"```(?:json)?\s*(.*?)\s*```", content, re.DOTALL)
                if json_match:
                    content = json_match.group(1)

            parsed = json.loads(content)
            classification = LLMClassification(**parsed)
            return classification

        except ImportError:
            self.log.warning("litellm_not_installed", action="using_defaults")
            return LLMClassification(signal_type="error", severity="P2", affected_service="unknown")
        except json.JSONDecodeError as e:
            self.log.error("llm_json_parse_failed", error=str(e), raw=content[:200])
            return LLMClassification(signal_type="error", severity="P2", affected_service="unknown")
        except Exception as e:
            self.log.error("llm_classification_failed", error=str(e))
            return LLMClassification(signal_type="error", severity="P2", affected_service="unknown")

    @omium_span("signal_classify")
    async def run(self, payload: dict, span_id: str = None) -> SignalState:
        """
        Execute Signal Agent pipeline.

        Steps:
        1. Extract error info from payload
        2. Compute dedup hash
        3. Check for duplicate in SQLite
        4. Classify via LLM
        5. Insert incident record
        6. Update agent state for dashboard

        Args:
            payload: Raw webhook payload dict
            span_id: Omium span ID (injected by decorator)

        Returns:
            Populated SignalState
        """
        incident_id = str(uuid.uuid4())
        self.bind_incident(incident_id)

        # Step 1: Extract error info
        error_info = self._extract_error_info(payload)
        source_system = error_info["source_system"]

        # Step 2: Compute dedup hash
        dedup_hash = self._compute_dedup_hash(
            error_info["error_type"],
            error_info["stack_trace"]
        )

        # Step 3: Check for duplicate
        existing_id = await self.db.check_duplicate(dedup_hash)
        if existing_id:
            self.log.info(
                "duplicate_skipped",
                existing_incident_id=existing_id,
                dedup_hash=dedup_hash[:16]
            )
            return SignalState(
                raw_payload=payload,
                signal_type="",
                severity="",
                source_system=source_system,
                dedup_hash=dedup_hash,
                incident_id=existing_id,
                should_investigate=False,
                affected_service=""
            )

        # Step 4: LLM classification
        classification = await self._classify_with_llm(payload)

        # Step 5: Insert incident into SQLite
        await self.db.insert_incident(
            incident_id=incident_id,
            dedup_hash=dedup_hash,
            signal_type=classification.signal_type,
            severity=classification.severity,
            source_system=source_system,
            status="pending"
        )

        # Step 6: Update agent state for dashboard
        await self.db.upsert_agent_state(
            incident_id=incident_id,
            agent_name="signal",
            current_step="classified",
            last_tool_call="litellm_classify",
            confidence=0.0,
            hypothesis=f"Signal classified as {classification.signal_type} / {classification.severity}"
        )

        self.log.info(
            "signal_classified",
            severity=classification.severity,
            signal_type=classification.signal_type,
            source=source_system,
            dedup_hash=dedup_hash[:16],
            affected_service=classification.affected_service
        )

        return SignalState(
            raw_payload=payload,
            signal_type=classification.signal_type,
            severity=classification.severity,
            source_system=source_system,
            dedup_hash=dedup_hash,
            incident_id=incident_id,
            should_investigate=True,
            affected_service=classification.affected_service
        )
