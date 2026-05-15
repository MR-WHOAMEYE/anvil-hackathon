"""
NEXUS Incident Queue — SQLite Database Layer

Manages the SQLite database for incidents, agent states, and webhook logs.
All three tables are created on startup with CREATE TABLE IF NOT EXISTS.
Provides async-compatible CRUD operations for the entire pipeline.
"""

import sqlite3
import json
import os
import asyncio
from datetime import datetime, timezone
from typing import Optional, Dict, List, Any
from contextlib import contextmanager

from nexus.tracing.structured_logger import get_logger

logger = get_logger("IncidentDB")


class IncidentDB:
    """
    SQLite database manager for the NEXUS incident pipeline.

    Manages three tables:
      - incidents: Primary incident records (one row per unique incident)
      - agent_states: Live agent state for real-time dashboard
      - webhooks: Raw webhook payload log

    Args:
        db_path: Path to SQLite database file. Created if not exists.
    """

    def __init__(self, db_path: str = "./nexus_data/nexus.db"):
        self._db_path = db_path
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        self._initialize_tables()

    @contextmanager
    def _get_connection(self):
        """Context manager for database connections with WAL mode."""
        conn = sqlite3.connect(self._db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _initialize_tables(self):
        """Create all tables and indexes on startup."""
        with self._get_connection() as conn:
            # Primary incident record — one row per unique incident
            conn.execute("""
                CREATE TABLE IF NOT EXISTS incidents (
                    id               TEXT PRIMARY KEY,
                    dedup_hash       TEXT,
                    signal_type      TEXT,
                    severity         TEXT,
                    source_system    TEXT,
                    status           TEXT DEFAULT 'pending',
                    hypothesis       TEXT,
                    confidence       REAL,
                    root_cause_cat   TEXT,
                    pr_url           TEXT,
                    jira_key         TEXT,
                    slack_ts         TEXT,
                    notion_page_id   TEXT,
                    created_at       TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    resolved_at      TIMESTAMP
                )
            """)

            # Live agent state — powers the real-time dashboard
            conn.execute("""
                CREATE TABLE IF NOT EXISTS agent_states (
                    incident_id      TEXT,
                    agent_name       TEXT,
                    current_step     TEXT,
                    last_tool_call   TEXT,
                    confidence       REAL,
                    hypothesis       TEXT,
                    updated_at       TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (incident_id, agent_name)
                )
            """)

            # Raw webhook log
            conn.execute("""
                CREATE TABLE IF NOT EXISTS webhooks (
                    id               TEXT PRIMARY KEY,
                    source           TEXT,
                    payload          TEXT,
                    received_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

            # Deduplication index — only counts active incidents
            conn.execute("""
                CREATE UNIQUE INDEX IF NOT EXISTS idx_incidents_hash
                ON incidents(dedup_hash)
                WHERE status IN ('pending', 'investigating')
            """)

            # Performance indexes
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_incidents_status
                ON incidents(status)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_agent_states_incident
                ON agent_states(incident_id)
            """)

        logger.info("database_initialized", tables=["incidents", "agent_states", "webhooks"])

    # ═══════════════════════════════════════════════════
    # INCIDENT OPERATIONS
    # ═══════════════════════════════════════════════════

    async def check_duplicate(self, dedup_hash: str) -> Optional[str]:
        """
        Check if an active incident with this dedup hash already exists.

        Args:
            dedup_hash: SHA-256 hash of error_type + normalized stack_trace

        Returns:
            Incident ID if duplicate found, None otherwise
        """
        def _query():
            with self._get_connection() as conn:
                row = conn.execute(
                    "SELECT id FROM incidents WHERE dedup_hash=? AND status IN ('pending', 'investigating')",
                    (dedup_hash,)
                ).fetchone()
                return row["id"] if row else None

        return await asyncio.get_event_loop().run_in_executor(None, _query)

    async def insert_incident(
        self,
        incident_id: str,
        dedup_hash: str,
        signal_type: str,
        severity: str,
        source_system: str,
        status: str = "pending"
    ) -> None:
        """
        Insert a new incident record.

        Args:
            incident_id: UUID4 unique identifier
            dedup_hash: SHA-256 dedup hash
            signal_type: 'error' | 'security' | 'performance' | 'build'
            severity: 'P0' | 'P1' | 'P2' | 'P3'
            source_system: 'sentry' | 'github' | 'linear' | 'slack'
            status: Initial status, defaults to 'pending'
        """
        def _insert():
            with self._get_connection() as conn:
                conn.execute(
                    """INSERT OR IGNORE INTO incidents
                       (id, dedup_hash, signal_type, severity, source_system, status)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (incident_id, dedup_hash, signal_type, severity, source_system, status)
                )

        await asyncio.get_event_loop().run_in_executor(None, _insert)
        logger.info(
            "incident_inserted",
            incident_id=incident_id,
            severity=severity,
            signal_type=signal_type,
            source_system=source_system
        )

    async def update_incident_status(
        self,
        incident_id: str,
        status: str,
        **kwargs
    ) -> None:
        """
        Update incident status and optional fields.

        Args:
            incident_id: Target incident UUID
            status: New status value
            **kwargs: Additional columns to update (hypothesis, confidence, pr_url, etc.)
        """
        def _update():
            set_clauses = ["status=?"]
            params = [status]

            for key, value in kwargs.items():
                if key in (
                    "hypothesis", "confidence", "root_cause_cat",
                    "pr_url", "jira_key", "slack_ts", "notion_page_id", "resolved_at"
                ):
                    set_clauses.append(f"{key}=?")
                    params.append(value)

            params.append(incident_id)

            with self._get_connection() as conn:
                conn.execute(
                    f"UPDATE incidents SET {', '.join(set_clauses)} WHERE id=?",
                    params
                )

        await asyncio.get_event_loop().run_in_executor(None, _update)
        logger.info("incident_updated", incident_id=incident_id, status=status)

    async def resolve_incident(
        self,
        incident_id: str,
        hypothesis: str,
        confidence: float,
        root_cause_cat: str,
        pr_url: Optional[str] = None,
        jira_key: Optional[str] = None,
        slack_ts: Optional[str] = None,
        notion_page_id: Optional[str] = None
    ) -> None:
        """
        Mark an incident as resolved with all final data.

        Args:
            incident_id: Target incident UUID
            hypothesis: Final root cause hypothesis
            confidence: Final confidence score (0.0-1.0)
            root_cause_cat: Root cause category
            pr_url: GitHub PR URL (if PR was opened)
            jira_key: Jira ticket key
            slack_ts: Slack message timestamp
            notion_page_id: Notion page ID
        """
        await self.update_incident_status(
            incident_id,
            status="resolved",
            hypothesis=hypothesis,
            confidence=confidence,
            root_cause_cat=root_cause_cat,
            pr_url=pr_url,
            jira_key=jira_key,
            slack_ts=slack_ts,
            notion_page_id=notion_page_id,
            resolved_at=datetime.now(timezone.utc).isoformat()
        )

    async def get_incident(self, incident_id: str) -> Optional[Dict[str, Any]]:
        """
        Fetch a single incident by ID.

        Args:
            incident_id: UUID of the incident

        Returns:
            Dict with incident data or None if not found
        """
        def _query():
            with self._get_connection() as conn:
                row = conn.execute(
                    "SELECT * FROM incidents WHERE id=?", (incident_id,)
                ).fetchone()
                return dict(row) if row else None

        return await asyncio.get_event_loop().run_in_executor(None, _query)

    async def get_active_incidents(self) -> List[Dict[str, Any]]:
        """
        Fetch all active (pending/investigating) incidents.

        Returns:
            List of incident dicts ordered by creation time descending
        """
        def _query():
            with self._get_connection() as conn:
                rows = conn.execute(
                    """SELECT * FROM incidents
                       WHERE status IN ('pending', 'investigating')
                       ORDER BY created_at DESC"""
                ).fetchall()
                return [dict(r) for r in rows]

        return await asyncio.get_event_loop().run_in_executor(None, _query)

    async def get_recent_resolved(self, limit: int = 5) -> List[Dict[str, Any]]:
        """
        Fetch the most recently resolved incidents.

        Args:
            limit: Maximum number of results

        Returns:
            List of resolved incident dicts
        """
        def _query():
            with self._get_connection() as conn:
                rows = conn.execute(
                    """SELECT * FROM incidents
                       WHERE status = 'resolved'
                       ORDER BY resolved_at DESC
                       LIMIT ?""",
                    (limit,)
                ).fetchall()
                return [dict(r) for r in rows]

        return await asyncio.get_event_loop().run_in_executor(None, _query)

    async def get_all_incidents(self, limit: int = 50) -> List[Dict[str, Any]]:
        """
        Fetch all incidents with a limit.

        Args:
            limit: Maximum number of results

        Returns:
            List of incident dicts ordered by creation time descending
        """
        def _query():
            with self._get_connection() as conn:
                rows = conn.execute(
                    "SELECT * FROM incidents ORDER BY created_at DESC LIMIT ?",
                    (limit,)
                ).fetchall()
                return [dict(r) for r in rows]

        return await asyncio.get_event_loop().run_in_executor(None, _query)

    # ═══════════════════════════════════════════════════
    # AGENT STATE OPERATIONS
    # ═══════════════════════════════════════════════════

    async def upsert_agent_state(
        self,
        incident_id: str,
        agent_name: str,
        current_step: str,
        last_tool_call: str = "",
        confidence: float = 0.0,
        hypothesis: str = ""
    ) -> None:
        """
        Insert or update agent state for real-time dashboard.

        Args:
            incident_id: Target incident UUID
            agent_name: 'signal' | 'investigator' | 'fix' | 'comms' | 'runbook'
            current_step: Current LangGraph node or activity step
            last_tool_call: Most recent tool called
            confidence: Current confidence score
            hypothesis: Current hypothesis text
        """
        def _upsert():
            with self._get_connection() as conn:
                conn.execute(
                    """INSERT INTO agent_states
                       (incident_id, agent_name, current_step, last_tool_call, confidence, hypothesis, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(incident_id, agent_name)
                       DO UPDATE SET
                         current_step=excluded.current_step,
                         last_tool_call=excluded.last_tool_call,
                         confidence=excluded.confidence,
                         hypothesis=excluded.hypothesis,
                         updated_at=excluded.updated_at""",
                    (incident_id, agent_name, current_step, last_tool_call,
                     confidence, hypothesis, datetime.now(timezone.utc).isoformat())
                )

        await asyncio.get_event_loop().run_in_executor(None, _upsert)

    async def get_agent_states(self, incident_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """
        Fetch agent states, optionally filtered by incident_id.

        Args:
            incident_id: Optional filter by incident

        Returns:
            List of agent state dicts
        """
        def _query():
            with self._get_connection() as conn:
                if incident_id:
                    rows = conn.execute(
                        """SELECT a.*, i.severity, i.signal_type, i.status as incident_status,
                                  i.created_at as incident_created_at
                           FROM agent_states a
                           JOIN incidents i ON a.incident_id = i.id
                           WHERE a.incident_id = ?
                           ORDER BY a.updated_at DESC""",
                        (incident_id,)
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """SELECT a.*, i.severity, i.signal_type, i.status as incident_status,
                                  i.created_at as incident_created_at
                           FROM agent_states a
                           JOIN incidents i ON a.incident_id = i.id
                           WHERE i.status IN ('pending', 'investigating')
                           ORDER BY a.updated_at DESC"""
                    ).fetchall()
                return [dict(r) for r in rows]

        return await asyncio.get_event_loop().run_in_executor(None, _query)

    # ═══════════════════════════════════════════════════
    # WEBHOOK LOG OPERATIONS
    # ═══════════════════════════════════════════════════

    async def log_webhook(self, webhook_id: str, source: str, payload: dict) -> None:
        """
        Store raw webhook payload for audit trail.

        Args:
            webhook_id: Unique webhook event ID
            source: Source system identifier
            payload: Raw webhook JSON body
        """
        def _insert():
            with self._get_connection() as conn:
                conn.execute(
                    "INSERT INTO webhooks (id, source, payload) VALUES (?, ?, ?)",
                    (webhook_id, source, json.dumps(payload))
                )

        await asyncio.get_event_loop().run_in_executor(None, _insert)

    async def get_recent_webhooks(self, limit: int = 20) -> List[Dict[str, Any]]:
        """
        Fetch the most recent webhook events.

        Args:
            limit: Maximum number of results

        Returns:
            List of webhook dicts with parsed payload
        """
        def _query():
            with self._get_connection() as conn:
                rows = conn.execute(
                    "SELECT * FROM webhooks ORDER BY received_at DESC LIMIT ?",
                    (limit,)
                ).fetchall()
                results = []
                for r in rows:
                    d = dict(r)
                    try:
                        d["payload"] = json.loads(d["payload"])
                    except (json.JSONDecodeError, TypeError):
                        pass
                    results.append(d)
                return results

        return await asyncio.get_event_loop().run_in_executor(None, _query)

    # ═══════════════════════════════════════════════════
    # STATISTICS & DASHBOARD HELPERS
    # ═══════════════════════════════════════════════════

    async def get_dashboard_stats(self) -> Dict[str, Any]:
        """
        Aggregate statistics for the dashboard overview.

        Returns:
            Dict with total_incidents, active_count, resolved_count, 
            avg_confidence, severity_distribution
        """
        def _query():
            with self._get_connection() as conn:
                total = conn.execute("SELECT COUNT(*) as c FROM incidents").fetchone()["c"]
                active = conn.execute(
                    "SELECT COUNT(*) as c FROM incidents WHERE status IN ('pending', 'investigating')"
                ).fetchone()["c"]
                resolved = conn.execute(
                    "SELECT COUNT(*) as c FROM incidents WHERE status = 'resolved'"
                ).fetchone()["c"]
                escalated = conn.execute(
                    "SELECT COUNT(*) as c FROM incidents WHERE status = 'escalated'"
                ).fetchone()["c"]

                avg_conf_row = conn.execute(
                    "SELECT AVG(confidence) as avg_c FROM incidents WHERE confidence IS NOT NULL"
                ).fetchone()
                avg_conf = avg_conf_row["avg_c"] if avg_conf_row["avg_c"] else 0.0

                severity_rows = conn.execute(
                    "SELECT severity, COUNT(*) as c FROM incidents GROUP BY severity"
                ).fetchall()
                severity_dist = {r["severity"]: r["c"] for r in severity_rows}

                return {
                    "total_incidents": total,
                    "active_count": active,
                    "resolved_count": resolved,
                    "escalated_count": escalated,
                    "avg_confidence": round(avg_conf, 3),
                    "severity_distribution": severity_dist
                }

        return await asyncio.get_event_loop().run_in_executor(None, _query)
