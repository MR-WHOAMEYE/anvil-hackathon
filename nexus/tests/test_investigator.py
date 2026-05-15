"""
NEXUS Test Suite — Investigator Agent Tests

Tests for the LangGraph reasoning state machine, confidence routing,
and Pydantic validation of reasoning outputs.
"""

import json
import os
import sys
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class TestReasoningModels:
    """Tests for Pydantic reasoning output validation."""

    def test_valid_reasoning_output(self):
        """Test valid reasoning output passes validation."""
        from nexus.graph.nexus_graph import ReasoningOutput

        output = ReasoningOutput(
            hypothesis="SQL injection via f-string interpolation in get_user function",
            root_cause_category="dependency",
            affected_files=["db.py"],
            suggested_fix="Use parameterized queries instead of f-string interpolation",
            confidence=0.87,
            action="open_pr"
        )
        assert output.confidence == 0.87
        assert output.root_cause_category == "dependency"

    def test_invalid_category_rejected(self):
        """Test invalid root_cause_category is rejected."""
        from nexus.graph.nexus_graph import ReasoningOutput

        with pytest.raises(Exception):
            ReasoningOutput(
                hypothesis="Test",
                root_cause_category="invalid_category",
                affected_files=[],
                suggested_fix="Fix it",
                confidence=0.5,
                action="open_pr"
            )

    def test_invalid_action_rejected(self):
        """Test invalid action is rejected."""
        from nexus.graph.nexus_graph import ReasoningOutput

        with pytest.raises(Exception):
            ReasoningOutput(
                hypothesis="Test",
                root_cause_category="regression",
                affected_files=[],
                suggested_fix="Fix it",
                confidence=0.5,
                action="invalid_action"
            )

    def test_confidence_bounds(self):
        """Test confidence must be between 0.0 and 1.0."""
        from nexus.graph.nexus_graph import ReasoningOutput

        with pytest.raises(Exception):
            ReasoningOutput(
                hypothesis="Test hypothesis",
                root_cause_category="config",
                affected_files=[],
                suggested_fix="Fix",
                confidence=1.5,
                action="monitor"
            )

    def test_critique_output_validation(self):
        """Test critique output validation."""
        from nexus.graph.nexus_graph import CritiqueOutput

        valid = CritiqueOutput(critique="This hypothesis assumes a single root cause but ignores config drift")
        assert len(valid.critique) > 10

        with pytest.raises(Exception):
            CritiqueOutput(critique="short")


class TestConfidenceRouter:
    """Tests for the confidence routing logic."""

    def test_high_confidence_acts(self):
        """Test confidence ≥ 0.82 routes to 'act'."""
        from nexus.graph.nexus_graph import confidence_router

        state = {"confidence": 0.87, "loop_count": 1}
        assert confidence_router(state) == "act"

    def test_low_confidence_retries(self):
        """Test confidence < 0.82 with loops remaining routes to 'retry'."""
        from nexus.graph.nexus_graph import confidence_router

        state = {"confidence": 0.65, "loop_count": 1}
        assert confidence_router(state) == "retry"

    def test_max_loops_escalates(self):
        """Test max loops reached routes to 'escalate'."""
        from nexus.graph.nexus_graph import confidence_router

        state = {"confidence": 0.55, "loop_count": 3}
        assert confidence_router(state) == "escalate"

    def test_threshold_boundary(self):
        """Test exact threshold value routes to 'act'."""
        from nexus.graph.nexus_graph import confidence_router

        state = {"confidence": 0.82, "loop_count": 1}
        assert confidence_router(state) == "act"

    def test_graph_compilation(self):
        """Test that the LangGraph compiles without errors."""
        from nexus.graph.nexus_graph import build_investigator_graph

        graph = build_investigator_graph()
        assert graph is not None


class TestInvestigatorState:
    """Tests for InvestigatorState TypedDict structure."""

    def test_state_structure(self):
        """Test that InvestigatorState has all required fields."""
        from nexus.graph.nexus_graph import InvestigatorState

        state: InvestigatorState = {
            "signal": {},
            "incident_id": "test-001",
            "parent_span_id": "",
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

        assert state["incident_id"] == "test-001"
        assert state["confidence"] == 0.0
        assert state["loop_count"] == 0


class TestLLMJsonParsing:
    """Tests for LLM JSON output parsing."""

    def test_parse_clean_json(self):
        """Test parsing clean JSON from LLM."""
        from nexus.graph.nexus_graph import _parse_llm_json

        raw = '{"hypothesis": "test", "confidence": 0.85}'
        parsed = _parse_llm_json(raw)
        assert parsed["hypothesis"] == "test"
        assert parsed["confidence"] == 0.85

    def test_parse_json_with_markdown_fences(self):
        """Test parsing JSON wrapped in markdown code fences."""
        from nexus.graph.nexus_graph import _parse_llm_json

        raw = '```json\n{"hypothesis": "test", "confidence": 0.85}\n```'
        parsed = _parse_llm_json(raw)
        assert parsed["hypothesis"] == "test"

    def test_parse_json_with_bare_fences(self):
        """Test parsing JSON with bare code fences."""
        from nexus.graph.nexus_graph import _parse_llm_json

        raw = '```\n{"hypothesis": "test"}\n```'
        parsed = _parse_llm_json(raw)
        assert parsed["hypothesis"] == "test"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
