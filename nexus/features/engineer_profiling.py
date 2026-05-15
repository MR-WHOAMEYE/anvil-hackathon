"""
nexus/features/engineer_profiling.py — Feature 06: On-Call Engineer Skill Profiling

Tracks which engineer resolves which incident type fastest.
Routes new incidents to the specialist with the best historical performance.
"""

import sqlite3
import time
import os
from dataclasses import dataclass
from typing import Optional

from nexus.tracing.structured_logger import get_logger
from nexus.tracing.omium_wrapper import start_span

logger = get_logger("EngineerProfiler")
DB_PATH = os.getenv("SQLITE_DB_PATH", "./nexus_data/nexus.db")

_DDL = """
CREATE TABLE IF NOT EXISTS engineer_profiles (
    id                      TEXT PRIMARY KEY,
    engineer_id             TEXT NOT NULL,
    engineer_name           TEXT NOT NULL,
    engineer_phone          TEXT DEFAULT '',
    incident_type           TEXT NOT NULL,
    resolution_count        INTEGER DEFAULT 0,
    total_resolution_minutes REAL DEFAULT 0,
    avg_resolution_minutes  REAL DEFAULT 0,
    last_updated            REAL DEFAULT 0,
    UNIQUE(engineer_id, incident_type)
);
"""


@dataclass
class EngineerMatch:
    engineer_id:   str
    engineer_name: str
    engineer_phone: str
    incident_type: str
    resolution_count: int
    avg_resolution_minutes: float
    selection_reason: str  # "specialist" | "rotation"


class EngineerProfileStore:
    """SQLite-backed store for engineer performance profiles."""

    def __init__(self, db_path: str = DB_PATH):
        self.db_path = db_path
        self._init_db()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self):
        with self._conn() as conn:
            conn.execute(_DDL)

    def record_resolution(self, engineer_id: str, engineer_name: str,
                           engineer_phone: str, incident_type: str,
                           resolution_minutes: float):
        """Update engineer profile after they resolve an incident."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM engineer_profiles WHERE engineer_id=? AND incident_type=?",
                (engineer_id, incident_type)
            ).fetchone()

            if row:
                new_count = row["resolution_count"] + 1
                new_total = row["total_resolution_minutes"] + resolution_minutes
                new_avg   = new_total / new_count
                conn.execute("""
                    UPDATE engineer_profiles
                    SET resolution_count=?, total_resolution_minutes=?,
                        avg_resolution_minutes=?, last_updated=?, engineer_phone=?
                    WHERE engineer_id=? AND incident_type=?
                """, (new_count, new_total, new_avg, time.time(),
                      engineer_phone, engineer_id, incident_type))
            else:
                conn.execute("""
                    INSERT INTO engineer_profiles
                    (id, engineer_id, engineer_name, engineer_phone, incident_type,
                     resolution_count, total_resolution_minutes, avg_resolution_minutes,
                     last_updated)
                    VALUES (?,?,?,?,?,1,?,?,?)
                """, (
                    f"{engineer_id}_{incident_type}",
                    engineer_id, engineer_name, engineer_phone, incident_type,
                    resolution_minutes, resolution_minutes, time.time()
                ))

        logger.info("engineer_profile_updated",
                    engineer=engineer_name, incident_type=incident_type,
                    resolution_minutes=resolution_minutes)

    def find_best_engineer(self, incident_type: str,
                            min_resolutions: int = 3) -> Optional[EngineerMatch]:
        """
        Find the engineer with the lowest avg resolution time for this
        incident type (requires >= min_resolutions prior resolutions).
        Returns None if no specialist qualifies.
        """
        with start_span("engineer_routing") as span:
            span.set_attribute("incident_type", incident_type)

            with self._conn() as conn:
                row = conn.execute("""
                    SELECT * FROM engineer_profiles
                    WHERE incident_type=? AND resolution_count >= ?
                    ORDER BY avg_resolution_minutes ASC
                    LIMIT 1
                """, (incident_type, min_resolutions)).fetchone()

            if not row:
                span.set_attribute("selection_reason", "rotation")
                span.set_attribute("selected_engineer", "on-call rotation")
                logger.info("engineer_routing_rotation", incident_type=incident_type)
                return None

            match = EngineerMatch(
                engineer_id=row["engineer_id"],
                engineer_name=row["engineer_name"],
                engineer_phone=row["engineer_phone"],
                incident_type=incident_type,
                resolution_count=row["resolution_count"],
                avg_resolution_minutes=round(row["avg_resolution_minutes"], 1),
                selection_reason="specialist",
            )

            span.set_attribute("selection_reason",    "specialist")
            span.set_attribute("selected_engineer",   match.engineer_name)
            span.set_attribute("historical_avg_minutes", match.avg_resolution_minutes)

            logger.info("engineer_routing_specialist",
                        engineer=match.engineer_name,
                        incident_type=incident_type,
                        resolutions=match.resolution_count,
                        avg_minutes=match.avg_resolution_minutes)
            return match

    def format_slack_routing(self, match: Optional[EngineerMatch]) -> str:
        """Generate the Slack routing message snippet."""
        if not match or match.selection_reason == "rotation":
            return ":busts_in_silhouette: Routing to on-call rotation (no specialist data)."
        return (
            f":brain: Routing to *{match.engineer_name}* — resolved "
            f"*{match.resolution_count}* similar `{match.incident_type}` incidents "
            f"with avg resolution time of *{match.avg_resolution_minutes:.0f} min*."
        )
