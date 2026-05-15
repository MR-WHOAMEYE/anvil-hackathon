"""
nexus/features/causal_graph.py — Feature 14: Causal Incident Graph in Omium

Links related incidents caused by the same deploy SHA.
Writes causal links as Omium span attributes and a SQLite join table.
"""

import sqlite3
import time
import os
from typing import Optional

from nexus.tracing.structured_logger import get_logger
from nexus.tracing.omium_wrapper import start_span

logger = get_logger("CausalGraph")
DB_PATH = os.getenv("SQLITE_DB_PATH", "./nexus_data/nexus.db")

_DDL = """
CREATE TABLE IF NOT EXISTS incident_traces (
    incident_id TEXT PRIMARY KEY,
    trace_id    TEXT,
    deploy_sha  TEXT DEFAULT '',
    service     TEXT DEFAULT '',
    opened_at   REAL DEFAULT 0,
    resolved_at REAL DEFAULT 0,
    root_cause  TEXT DEFAULT ''
);
"""


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    c.execute(_DDL)
    return c


def register_incident_trace(incident_id: str, trace_id: str,
                              deploy_sha: str, service: str):
    """Register an incident with its trace ID and deploy SHA for causal linking."""
    with _conn() as conn:
        conn.execute("""
            INSERT OR REPLACE INTO incident_traces
            (incident_id, trace_id, deploy_sha, service, opened_at)
            VALUES (?,?,?,?,?)
        """, (incident_id, trace_id, deploy_sha, service, time.time()))
    logger.info("incident_trace_registered",
                incident_id=incident_id, deploy_sha=deploy_sha or "none")


def find_related_incidents(deploy_sha: str, current_incident_id: str,
                            window_minutes: int = 30) -> list[dict]:
    """
    Find other incidents from the same deploy SHA opened within window_minutes.
    """
    if not deploy_sha:
        return []
    cutoff = time.time() - (window_minutes * 60)
    with _conn() as conn:
        rows = conn.execute("""
            SELECT incident_id, trace_id, service, opened_at
            FROM incident_traces
            WHERE deploy_sha=?
              AND incident_id != ?
              AND opened_at >= ?
        """, (deploy_sha, current_incident_id, cutoff)).fetchall()
    return [dict(r) for r in rows]


def mark_incident_resolved(incident_id: str, root_cause: str = ""):
    """Update resolved_at and root_cause for an incident."""
    with _conn() as conn:
        conn.execute("""
            UPDATE incident_traces
            SET resolved_at=?, root_cause=?
            WHERE incident_id=?
        """, (time.time(), root_cause, incident_id))


async def build_causal_links(incident_id: str, trace_id: str,
                               deploy_sha: str, service: str) -> dict:
    """
    LangGraph-compatible async function.
    Registers this incident and links it to any related incidents
    from the same deploy. Returns causal link data for Omium.
    """
    register_incident_trace(incident_id, trace_id, deploy_sha, service)
    related = find_related_incidents(deploy_sha, incident_id)

    with start_span("causal_linking") as span:
        span.set_attribute("deploy_sha",        deploy_sha or "unknown")
        span.set_attribute("related_incidents", str([r["incident_id"] for r in related]))
        span.set_attribute("links_created",     len(related))
        span.set_attribute("incident_id",       incident_id)

        if related:
            logger.info("causal_links_found",
                        incident_id=incident_id,
                        deploy_sha=deploy_sha,
                        related_count=len(related),
                        related_ids=[r["incident_id"][:8] for r in related])
        else:
            logger.info("no_causal_links",
                        incident_id=incident_id,
                        deploy_sha=deploy_sha or "none")

    return {
        "deploy_sha":        deploy_sha,
        "related_incidents": related,
        "causal_links":      len(related),
    }
