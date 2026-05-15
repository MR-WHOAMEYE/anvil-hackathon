"""
NEXUS Base Agent — Abstract Base Class for All Agents

Provides common infrastructure: Omium span decorator, structured logging,
database access, and error handling patterns shared by all 5 agents.
"""

from abc import ABC, abstractmethod
from typing import Any, Dict, Optional

from nexus.memory.incident_queue import IncidentDB
from nexus.tracing.structured_logger import get_logger


class BaseAgent(ABC):
    """
    Abstract base class for all NEXUS agents.

    Provides:
    - Structured logger bound to agent name and incident_id
    - Database access via IncidentDB singleton
    - Parent span ID tracking for Omium trace hierarchy
    - Common error handling patterns

    All agents must implement the `run()` method.
    """

    def __init__(self, db: IncidentDB = None):
        self._db = db or IncidentDB()
        self._parent_span_id: Optional[str] = None
        self._logger = get_logger(self.__class__.__name__)

    @property
    def db(self) -> IncidentDB:
        """Access the shared incident database."""
        return self._db

    @property
    def log(self):
        """Access the bound structured logger."""
        return self._logger

    def bind_incident(self, incident_id: str):
        """
        Bind incident_id to the logger for all subsequent log calls.

        Args:
            incident_id: Incident UUID to bind
        """
        self._logger = get_logger(self.__class__.__name__, incident_id=incident_id)

    def set_parent_span(self, span_id: str):
        """
        Set the parent Omium span ID for trace hierarchy.

        Args:
            span_id: Parent span ID
        """
        self._parent_span_id = span_id

    @abstractmethod
    async def run(self, *args, **kwargs) -> Dict[str, Any]:
        """
        Execute the agent's primary logic.

        Must be implemented by all agent subclasses.

        Returns:
            Dict containing the agent's output TypedDict
        """
        raise NotImplementedError
