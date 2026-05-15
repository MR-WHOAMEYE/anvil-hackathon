"""
nexus/warroom/manager.py — WebSocket War Room Manager

Manages all connected war room clients and broadcasts agent state events
in real-time via FastAPI WebSocket connections.
"""

import asyncio
import json
import time
from typing import Any
from fastapi import WebSocket
from nexus.tracing.structured_logger import get_logger
from nexus.tracing.omium_wrapper import start_span

logger = get_logger("WarRoom")

# ── Global WebSocket connection manager ──────────────────────────────────────

class WarRoomManager:
    """Manages WebSocket connections and broadcasts agent state changes."""

    def __init__(self):
        self._clients: list[WebSocket] = []
        self._event_history: list[dict] = []  # last 200 events for new clients

    async def connect(self, ws: WebSocket):
        await ws.accept()
        self._clients.append(ws)
        # Send recent history so new clients see current state immediately
        for event in self._event_history[-200:]:
            try:
                await ws.send_text(json.dumps(event))
            except Exception:
                pass
        logger.info("warroom_client_connected", total_clients=len(self._clients))

    def disconnect(self, ws: WebSocket):
        if ws in self._clients:
            self._clients.remove(ws)
        logger.info("warroom_client_disconnected", total_clients=len(self._clients))

    async def broadcast(self, event: dict):
        """Broadcast an event to all connected war room clients."""
        event["ts"] = time.time()
        self._event_history.append(event)
        if len(self._event_history) > 200:
            self._event_history.pop(0)

        dead = []
        for ws in self._clients:
            try:
                await ws.send_text(json.dumps(event))
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._clients.remove(ws)

        with start_span("dashboard_broadcast") as span:
            span.set_attribute("event_type", event.get("type", "unknown"))
            span.set_attribute("agent_name", event.get("agent", ""))
            span.set_attribute("connected_clients", len(self._clients))

    @property
    def client_count(self) -> int:
        return len(self._clients)

    # ── Convenience broadcast helpers ────────────────────────────────────────

    async def agent_started(self, agent: str, incident_id: str, tool: str = ""):
        await self.broadcast({
            "type": "agent_status",
            "agent": agent,
            "status": "running",
            "incident_id": incident_id,
            "tool": tool,
            "confidence": None,
        })

    async def agent_done(self, agent: str, incident_id: str, confidence: float = None):
        await self.broadcast({
            "type": "agent_status",
            "agent": agent,
            "status": "done",
            "incident_id": incident_id,
            "tool": "",
            "confidence": confidence,
        })

    async def agent_failed(self, agent: str, incident_id: str, error: str = ""):
        await self.broadcast({
            "type": "agent_status",
            "agent": agent,
            "status": "failed",
            "incident_id": incident_id,
            "error": error,
            "confidence": None,
        })

    async def confidence_update(self, incident_id: str, score: float,
                                 pass_number: int, summary: str = ""):
        await self.broadcast({
            "type": "confidence_update",
            "incident_id": incident_id,
            "score": score,
            "pass": pass_number,
            "summary": summary,
        })

    async def tool_call(self, agent: str, incident_id: str, tool: str, result_preview: str = ""):
        await self.broadcast({
            "type": "tool_call",
            "agent": agent,
            "incident_id": incident_id,
            "tool": tool,
            "result_preview": result_preview[:200],
        })

    async def log_line(self, agent: str, message: str, level: str = "info"):
        await self.broadcast({
            "type": "log",
            "agent": agent,
            "message": message,
            "level": level,
        })

    async def new_incident(self, incident_id: str, source: str,
                            error_type: str, severity: str):
        await self.broadcast({
            "type": "new_incident",
            "incident_id": incident_id,
            "source": source,
            "error_type": error_type,
            "severity": severity,
        })


# ── Singleton instance used across the entire app ────────────────────────────
war_room = WarRoomManager()
