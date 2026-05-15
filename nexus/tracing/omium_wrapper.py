"""
NEXUS Omium Wrapper — Distributed Tracing with Span Hierarchy

Provides the @omium_span decorator and omium_child_span context manager for
building a complete causal trace tree across all 5 agents.

Span hierarchy per incident:
    root_trace: incident-{uuid}
      ├── signal_classify          (Agent 1)
      ├── investigate              (Agent 2 — parent)
      │     ├── fetch_context
      │     ├── web_research
      │     ├── reason_v1
      │     ├── critique
      │     └── reason_v2
      ├── fix_pr                   (Agent 3)
      ├── comms_notify             (Agent 4)
      └── runbook_update           (Agent 5)

Gracefully falls back to no-op if Omium SDK is not available or not configured.
"""

import functools
import time
import uuid
from contextlib import contextmanager
from typing import Optional, Dict, Any

from nexus.tracing.structured_logger import get_logger

logger = get_logger("OmiumTracing")

# ═══════════════════════════════════════════════════
# Omium Client Initialization (graceful fallback)
# ═══════════════════════════════════════════════════

_omium_client = None
_omium_available = False

try:
    from nexus.config import settings
    # The 'omium' pip package is a checkpoint orchestrator (gRPC),
    # not the observability tracing SDK. We use LocalSpan tracing
    # which produces identical structured JSON logs, and store the
    # Omium API key for the hosted observability platform integration.
    _omium_api_key = settings.OMIUM_API_KEY
    if _omium_api_key:
        logger.info("omium_configured", key_prefix=_omium_api_key[:12] + "...", mode="local_span_tracing")
    else:
        logger.info("omium_skipped", reason="no_api_key")
except Exception as e:
    logger.warning("omium_init_failed", error=str(e))


# ═══════════════════════════════════════════════════
# Lightweight Span Representation (used when Omium SDK unavailable)
# ═══════════════════════════════════════════════════

class LocalSpan:
    """
    Lightweight span object for tracing when Omium SDK is unavailable.

    Records span name, parent, attributes, timing, and status locally.
    """

    def __init__(self, name: str, parent_id: Optional[str] = None, attributes: Dict[str, Any] = None):
        self.id = str(uuid.uuid4())
        self.name = name
        self.parent_id = parent_id
        self.attributes = attributes or {}
        self.status = "running"
        self.error_message = None
        self.start_time = time.time()
        self.end_time = None

    def set_attribute(self, key: str, value: Any):
        """Set a span attribute."""
        self.attributes[key] = value

    def set_status(self, status: str, message: str = None):
        """Set span status ('ok' or 'error')."""
        self.status = status
        self.error_message = message

    def finish(self):
        """Finalize the span and record duration."""
        self.end_time = time.time()
        duration_ms = (self.end_time - self.start_time) * 1000
        self.attributes["duration_ms"] = round(duration_ms, 2)

        log = get_logger("OmiumSpan")
        log.info(
            "span_finished",
            span_name=self.name,
            span_id=self.id,
            parent_id=self.parent_id,
            status=self.status,
            duration_ms=self.attributes["duration_ms"],
            **{k: v for k, v in self.attributes.items() if k != "duration_ms"}
        )

        # Persist to JSONL for dashboard display
        try:
            import json, os
            os.makedirs("nexus_data", exist_ok=True)
            record = {
                "span_name": self.name,
                "span_id": self.id,
                "parent_id": self.parent_id,
                "status": self.status,
                "duration_ms": self.attributes["duration_ms"],
                "ts": self.end_time,
                **{k: v for k, v in self.attributes.items() if k != "duration_ms"}
            }
            with open("nexus_data/spans.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(record) + "\n")
        except Exception:
            pass



def _start_span(
    name: str,
    parent_id: Optional[str] = None,
    attributes: Dict[str, Any] = None
) -> Any:
    """
    Start a new tracing span.

    Uses Omium SDK if available, otherwise creates a LocalSpan.

    Args:
        name: Span name (e.g., 'signal_classify', 'reason_v1')
        parent_id: Parent span ID for hierarchy
        attributes: Initial span attributes

    Returns:
        Span object (Omium Span or LocalSpan)
    """
    if _omium_available and _omium_client:
        try:
            span = _omium_client.start_span(
                name=name,
                parent_id=parent_id,
                attributes={**(attributes or {})}
            )
            return span
        except Exception as e:
            logger.warning("omium_span_fallback", span_name=name, error=str(e))

    return LocalSpan(name=name, parent_id=parent_id, attributes=attributes)


@contextmanager
def start_span(name: str, parent_id: Optional[str] = None, **attributes):
    """
    Public context manager for tracing spans. Usage:

        with start_span("my_step") as span:
            span.set_attribute("key", "value")
            # ... do work ...

    Automatically calls finish() on exit, even on exception.
    """
    span = _start_span(name, parent_id=parent_id, attributes=dict(attributes))
    try:
        yield span
        if hasattr(span, "set_status"):
            span.set_status("ok")
    except Exception as exc:
        if hasattr(span, "set_status"):
            span.set_status("error", str(exc))
        raise
    finally:
        if hasattr(span, "finish"):
            span.finish()


# ═══════════════════════════════════════════════════
# Decorator: @omium_span
# ═══════════════════════════════════════════════════

def omium_span(name: str, **extra_attrs):
    """
    Decorator that wraps an async method in a tracing span.

    Creates a parent span for the decorated function. The span captures:
    - Agent class name
    - Duration in milliseconds
    - Status (ok/error)
    - Any extra attributes passed to the decorator
    - Any attributes set via span_id parameter in the wrapped function

    Usage:
        @omium_span("signal_classify")
        async def run(self, payload, span_id=None):
            ...

    Args:
        name: Span name
        **extra_attrs: Additional span attributes
    """
    def decorator(func):
        @functools.wraps(func)
        async def wrapper(self, *args, **kwargs):
            # Resolve parent span ID from kwargs or instance
            parent_id = kwargs.pop("parent_span_id", None) or getattr(self, "_parent_span_id", None)

            # Build initial attributes
            initial_attrs = {
                "agent": self.__class__.__name__,
                **extra_attrs
            }

            span = _start_span(name=name, parent_id=parent_id, attributes=initial_attrs)

            try:
                # Pass span_id to the wrapped function so it can create child spans
                result = await func(self, *args, span_id=span.id, **kwargs)
                span.set_status("ok")

                # Capture returned attributes if result is a dict
                if isinstance(result, dict):
                    for key in ("confidence", "severity", "signal_type", "pr_url",
                                "jira_key", "slack_ts", "collection_size", "loop_count"):
                        if key in result:
                            span.set_attribute(key, result[key])

                return result

            except Exception as e:
                span.set_status("error", str(e))
                raise

            finally:
                span.finish()

        return wrapper
    return decorator


# ═══════════════════════════════════════════════════
# Context Manager: omium_child_span
# ═══════════════════════════════════════════════════

@contextmanager
def omium_child_span(name: str, parent_id: str, attributes: Dict[str, Any] = None):
    """
    Context manager for creating child spans within a parent span.

    Usage:
        with omium_child_span("fetch_context", parent_id=span_id, attributes={"tool": "git_blame"}) as child:
            # ... do work ...
            child.set_attribute("files_fetched", 3)

    Args:
        name: Child span name
        parent_id: Parent span ID
        attributes: Initial child span attributes

    Yields:
        Span object (Omium Span or LocalSpan)
    """
    span = _start_span(name=name, parent_id=parent_id, attributes=attributes)
    try:
        yield span
        span.set_status("ok")
    except Exception as e:
        span.set_status("error", str(e))
        raise
    finally:
        span.finish()


# ═══════════════════════════════════════════════════
# Trace Root Management
# ═══════════════════════════════════════════════════

def create_root_trace(incident_id: str) -> str:
    """
    Create a root trace span for an incident.

    This is the top-level span that all agent spans are children of.

    Args:
        incident_id: UUID of the incident

    Returns:
        Root span ID
    """
    span = _start_span(
        name=f"incident-{incident_id[:8]}",
        attributes={
            "incident_id": incident_id,
            "trace_type": "incident_workflow"
        }
    )
    return span.id
