"""
NEXUS Structured Logger — structlog Configuration

Configures structlog for JSON-formatted structured logging with incident_id
context binding. Every agent method call logs with agent name and incident_id
bound to the log context.

Output format:
    {"agent": "InvestigatorAgent", "incident_id": "demo-001", "event": "hypothesis_v1", "confidence": 0.61}
"""

import structlog
import logging
import sys


_configured = False


def configure_logging(log_level: str = "INFO"):
    """
    Initialize structlog with JSON rendering and standard library integration.

    Call once at application startup. Subsequent calls are no-ops.

    Args:
        log_level: Minimum log level (DEBUG, INFO, WARNING, ERROR, CRITICAL)
    """
    global _configured
    if _configured:
        return

    # Configure standard library logging
    logging.basicConfig(
        format="%(message)s",
        stream=sys.stdout,
        level=getattr(logging, log_level.upper(), logging.INFO),
    )

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.stdlib.filter_by_level,
            structlog.stdlib.add_log_level,
            structlog.stdlib.add_logger_name,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.UnicodeDecoder(),
            structlog.processors.JSONRenderer(indent=None, sort_keys=False)
        ],
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    _configured = True


def get_logger(agent_name: str, incident_id: str = None):
    """
    Create a bound structured logger for an agent.

    Every log line from this logger will include the agent name.
    If incident_id is provided, it is also bound to every log line.

    Args:
        agent_name: Name of the agent or component (e.g., 'SignalAgent')
        incident_id: Optional incident UUID for context binding

    Returns:
        Bound structlog logger instance
    """
    # Ensure logging is configured
    if not _configured:
        configure_logging()

    logger = structlog.get_logger()

    if incident_id:
        logger = logger.bind(agent=agent_name, incident_id=incident_id)
    else:
        logger = logger.bind(agent=agent_name)

    return logger


def bind_incident_context(incident_id: str):
    """
    Bind incident_id to the current context for all subsequent log calls.

    Uses structlog's contextvars integration so child functions inherit the binding.

    Args:
        incident_id: Incident UUID to bind
    """
    structlog.contextvars.bind_contextvars(incident_id=incident_id)


def clear_incident_context():
    """Clear all bound context variables."""
    structlog.contextvars.clear_contextvars()
