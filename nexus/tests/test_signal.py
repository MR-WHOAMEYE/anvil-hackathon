"""
NEXUS Test Suite — Signal Agent Tests

Tests for Signal Agent deduplication, LLM classification, and webhook parsing.
"""

import asyncio
import json
import os
import sys
import pytest
import tempfile

# Ensure nexus package is importable
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture
def temp_db():
    """Create a temporary SQLite database for testing."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = os.path.join(tmpdir, "test.db")
        from nexus.memory.incident_queue import IncidentDB
        db = IncidentDB(db_path=db_path)
        yield db


@pytest.fixture
def sentry_payload():
    """Sample Sentry webhook payload."""
    return {
        "event": {
            "exception": {
                "values": [
                    {
                        "type": "OperationalError",
                        "value": "unrecognized token in SQL query",
                        "stacktrace": {
                            "frames": [
                                {
                                    "filename": "db.py",
                                    "lineno": 5,
                                    "function": "get_user"
                                }
                            ]
                        }
                    }
                ]
            }
        }
    }


@pytest.fixture
def github_payload():
    """Sample GitHub push webhook payload."""
    return {
        "ref": "refs/heads/main",
        "commits": [
            {
                "id": "abc123",
                "message": "fix: update database query",
                "timestamp": "2024-01-15T10:30:00Z"
            }
        ],
        "repository": {
            "full_name": "org/repo"
        }
    }


@pytest.fixture
def demo_payload():
    """Sample demo payload for testing."""
    return {
        "error_type": "SQLInjectionVulnerability",
        "message": "SQL injection detected in db.py",
        "stack_trace": (
            "Traceback (most recent call last):\n"
            "  File \"db.py\", line 5, in get_user\n"
            "    query = f\"SELECT * FROM users WHERE username = '{username}'\"\n"
            "sqlite3.OperationalError: unrecognized token"
        ),
        "source": "sentry",
        "affected_files": ["db.py"]
    }


class TestSignalAgent:
    """Tests for Signal Agent functionality."""

    def test_extract_error_info_sentry(self, sentry_payload):
        """Test error extraction from Sentry payload format."""
        from nexus.agents.signal_agent import SignalAgent
        agent = SignalAgent()
        info = agent._extract_error_info(sentry_payload)

        assert info["source_system"] == "sentry"
        assert info["error_type"] == "OperationalError"
        assert "get_user" in info["stack_trace"]

    def test_extract_error_info_github(self, github_payload):
        """Test error extraction from GitHub push payload."""
        from nexus.agents.signal_agent import SignalAgent
        agent = SignalAgent()
        info = agent._extract_error_info(github_payload)

        assert info["source_system"] == "github"
        assert info["error_type"] == "code_push"

    def test_extract_error_info_demo(self, demo_payload):
        """Test error extraction from demo payload."""
        from nexus.agents.signal_agent import SignalAgent
        agent = SignalAgent()
        info = agent._extract_error_info(demo_payload)

        assert info["error_type"] == "SQLInjectionVulnerability"
        assert "db.py" in info["stack_trace"]

    def test_normalize_stack_trace(self):
        """Test stack trace normalization for consistent hashing."""
        from nexus.agents.signal_agent import SignalAgent
        agent = SignalAgent()

        trace1 = "File 'test.py', line 42, in func\n  0x7fff1234"
        trace2 = "File 'test.py', line 99, in func\n  0xdeadbeef"

        norm1 = agent._normalize_stack_trace(trace1)
        norm2 = agent._normalize_stack_trace(trace2)

        # Line numbers and addresses should be normalized
        assert "line N" in norm1
        assert "0xADDR" in norm1
        assert norm1 == norm2

    def test_compute_dedup_hash_consistency(self):
        """Test that same error produces same hash."""
        from nexus.agents.signal_agent import SignalAgent
        agent = SignalAgent()

        hash1 = agent._compute_dedup_hash("TypeError", "line 42 in func")
        hash2 = agent._compute_dedup_hash("TypeError", "line 99 in func")

        # Same error type + normalized trace → same hash
        assert hash1 == hash2
        assert len(hash1) == 64  # SHA-256 hex length

    def test_compute_dedup_hash_different_errors(self):
        """Test that different errors produce different hashes."""
        from nexus.agents.signal_agent import SignalAgent
        agent = SignalAgent()

        hash1 = agent._compute_dedup_hash("TypeError", "in function_a")
        hash2 = agent._compute_dedup_hash("ValueError", "in function_b")

        assert hash1 != hash2

    def test_llm_classification_model_validation(self):
        """Test Pydantic validation of LLM classification output."""
        from nexus.agents.signal_agent import LLMClassification

        # Valid input
        valid = LLMClassification(
            signal_type="error",
            severity="P1",
            affected_service="api-gateway"
        )
        assert valid.signal_type == "error"
        assert valid.severity == "P1"

        # Invalid signal_type
        with pytest.raises(Exception):
            LLMClassification(
                signal_type="invalid_type",
                severity="P1",
                affected_service="test"
            )

        # Invalid severity
        with pytest.raises(Exception):
            LLMClassification(
                signal_type="error",
                severity="P5",
                affected_service="test"
            )


class TestIncidentDB:
    """Tests for SQLite database operations."""

    def test_db_initialization(self, temp_db):
        """Test that all tables are created on init."""
        import sqlite3
        conn = sqlite3.connect(temp_db._db_path)
        cursor = conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = {row[0] for row in cursor.fetchall()}
        conn.close()

        assert "incidents" in tables
        assert "agent_states" in tables
        assert "webhooks" in tables

    def test_insert_and_check_duplicate(self, temp_db):
        """Test incident insertion and dedup check."""
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        async def _test():
            # Insert incident
            await temp_db.insert_incident(
                incident_id="test-001",
                dedup_hash="abc123hash",
                signal_type="error",
                severity="P1",
                source_system="sentry"
            )

            # Check duplicate — should find it
            dup = await temp_db.check_duplicate("abc123hash")
            assert dup == "test-001"

            # Different hash — should not find
            no_dup = await temp_db.check_duplicate("different_hash")
            assert no_dup is None

        loop.run_until_complete(_test())
        loop.close()

    def test_agent_state_upsert(self, temp_db):
        """Test agent state insert and update."""
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        async def _test():
            # Insert incident first
            await temp_db.insert_incident("test-002", "hash2", "error", "P2", "github")

            # Upsert agent state
            await temp_db.upsert_agent_state(
                incident_id="test-002",
                agent_name="signal",
                current_step="classified",
                confidence=0.5,
                hypothesis="Test hypothesis"
            )

            # Fetch states
            states = await temp_db.get_agent_states("test-002")
            assert len(states) >= 1
            assert states[0]["agent_name"] == "signal"
            assert states[0]["confidence"] == 0.5

        loop.run_until_complete(_test())
        loop.close()

    def test_webhook_logging(self, temp_db):
        """Test raw webhook payload logging."""
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        async def _test():
            await temp_db.log_webhook("wh-001", "github", {"ref": "main"})
            webhooks = await temp_db.get_recent_webhooks(limit=5)
            assert len(webhooks) == 1
            assert webhooks[0]["source"] == "github"
            assert webhooks[0]["payload"]["ref"] == "main"

        loop.run_until_complete(_test())
        loop.close()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
