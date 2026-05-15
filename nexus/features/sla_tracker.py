"""
nexus/features/sla_tracker.py — Feature 11: Autonomous SLA Tracker

Tracks resolution time against SLA thresholds. Fires escalation
at 50%, 80%, and 100% of SLA time using asyncio background tasks.

SLA config (env-overridable):
  P0 = 30 min, P1 = 60 min, P2 = 240 min, P3 = 1440 min
"""

import asyncio
import os
import sqlite3
import time
from pathlib import Path
from typing import Optional

from nexus.tracing.structured_logger import get_logger
from nexus.tracing.omium_wrapper import start_span

logger = get_logger("SLATracker")

SLA_MINUTES: dict[str, int] = {
    "P0": int(os.getenv("SLA_P0_MINUTES", "30")),
    "P1": int(os.getenv("SLA_P1_MINUTES", "60")),
    "P2": int(os.getenv("SLA_P2_MINUTES", "240")),
    "P3": int(os.getenv("SLA_P3_MINUTES", "1440")),
}

DB_PATH = os.getenv("SQLITE_DB_PATH", "./nexus_data/nexus.db")
_active_trackers: dict[str, asyncio.Task] = {}


def _log_sla_event(incident_id: str, severity: str, level: str,
                   elapsed_min: float, threshold_min: int):
    """Write SLA event to SQLite for post-incident reporting."""
    try:
        conn = sqlite3.connect(DB_PATH)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS sla_events (
                id TEXT PRIMARY KEY,
                incident_id TEXT,
                severity TEXT,
                escalation_level TEXT,
                elapsed_minutes REAL,
                sla_threshold_minutes INTEGER,
                ts REAL
            )
        """)
        conn.execute(
            "INSERT OR IGNORE INTO sla_events VALUES (?,?,?,?,?,?,?)",
            (
                f"{incident_id}_{level}",
                incident_id, severity, level,
                elapsed_min, threshold_min, time.time()
            )
        )
        conn.commit()
        conn.close()
    except Exception as e:
        logger.warning("sla_db_write_failed", error=str(e))


async def _notify_slack_sla(incident_id: str, severity: str,
                             level: str, elapsed_min: float,
                             remaining_min: float):
    """Post SLA escalation to Slack if token configured."""
    try:
        slack_token = os.getenv("SLACK_BOT_TOKEN", "")
        channel     = os.getenv("SLACK_INCIDENTS_CHANNEL", "#incidents")
        if not slack_token:
            return

        from slack_sdk.web.async_client import AsyncWebClient
        client = AsyncWebClient(token=slack_token)

        if level == "warning_80":
            msg = (
                f":warning: *SLA Warning* — Incident `{incident_id[:8]}` ({severity}) "
                f"has been open for *{elapsed_min:.0f} min*. "
                f"SLA breaches in *{remaining_min:.0f} min*."
            )
        elif level == "breach_100":
            msg = (
                f":rotating_light: *SLA BREACH* <!channel> — Incident `{incident_id[:8]}` "
                f"({severity}) has breached SLA after *{elapsed_min:.0f} min*. "
                f"Escalating to engineering manager."
            )
        else:
            return

        await client.chat_postMessage(channel=channel, text=msg)
        logger.info("sla_slack_sent", incident_id=incident_id, level=level)
    except Exception as e:
        logger.warning("sla_slack_failed", error=str(e))


async def _track_sla(incident_id: str, severity: str):
    """
    Background asyncio task that fires SLA escalations at 50%, 80%, 100%.
    Cancelled when incident is resolved.
    """
    threshold_min = SLA_MINUTES.get(severity, SLA_MINUTES["P3"])
    threshold_sec = threshold_min * 60
    opened_at     = time.time()

    milestones = {
        "warning_50":  0.50,
        "warning_80":  0.80,
        "breach_100":  1.00,
    }
    fired = set()

    logger.info("sla_tracking_started",
                incident_id=incident_id, severity=severity,
                threshold_minutes=threshold_min)

    while True:
        await asyncio.sleep(30)  # check every 30 seconds
        elapsed_sec = time.time() - opened_at
        elapsed_min = elapsed_sec / 60
        fraction    = elapsed_sec / threshold_sec

        for level, target in milestones.items():
            if fraction >= target and level not in fired:
                fired.add(level)
                remaining_min = max(0, (threshold_sec - elapsed_sec) / 60)

                with start_span("sla_escalation") as span:
                    span.set_attribute("incident_id",           incident_id)
                    span.set_attribute("severity",              severity)
                    span.set_attribute("sla_threshold_minutes", threshold_min)
                    span.set_attribute("elapsed_minutes",       round(elapsed_min, 1))
                    span.set_attribute("escalation_level",      level)

                _log_sla_event(incident_id, severity, level,
                               elapsed_min, threshold_min)
                await _notify_slack_sla(incident_id, severity, level,
                                         elapsed_min, remaining_min)

                logger.info("sla_escalation_fired",
                            incident_id=incident_id, level=level,
                            elapsed_minutes=round(elapsed_min, 1))

        # Stop tracking if all milestones fired
        if len(fired) >= len(milestones):
            break


def start_sla_tracking(incident_id: str, severity: str):
    """Start background SLA tracking for an incident."""
    if incident_id in _active_trackers:
        return
    task = asyncio.create_task(_track_sla(incident_id, severity))
    _active_trackers[incident_id] = task
    logger.info("sla_tracker_started", incident_id=incident_id, severity=severity)


def stop_sla_tracking(incident_id: str):
    """Cancel SLA tracking when incident is resolved."""
    task = _active_trackers.pop(incident_id, None)
    if task and not task.done():
        task.cancel()
        logger.info("sla_tracker_stopped", incident_id=incident_id)
