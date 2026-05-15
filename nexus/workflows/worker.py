"""
NEXUS Temporal Worker — Entry Point for Workflow Execution

Starts the Temporal worker process that listens for workflow tasks.
Registers the IncidentWorkflow and all 5 activity functions.

Usage:
    python -m nexus.workflows.worker
"""

import asyncio
import sys

from temporalio.client import Client
from temporalio.worker import Worker

from nexus.config import settings
from nexus.tracing.structured_logger import configure_logging, get_logger
from nexus.workflows.incident_workflow import (
    IncidentWorkflow,
    signal_activity,
    investigator_activity,
    fix_activity,
    comms_activity,
    runbook_activity,
)


logger = get_logger("TemporalWorker")


async def start_worker():
    """
    Connect to Temporal and start the worker.

    Registers:
    - IncidentWorkflow
    - 5 activity functions (signal, investigator, fix, comms, runbook)
    """
    configure_logging()
    logger.info("worker_starting", temporal_host=settings.TEMPORAL_HOST, task_queue=settings.TEMPORAL_TASK_QUEUE)

    try:
        client = await Client.connect(settings.TEMPORAL_HOST)
        logger.info("temporal_connected", host=settings.TEMPORAL_HOST)
    except Exception as e:
        logger.error("temporal_connection_failed", host=settings.TEMPORAL_HOST, error=str(e))
        logger.info("worker_running_standalone", note="Temporal unavailable — workflow execution will fail")
        # Keep the worker alive for non-Temporal testing
        await asyncio.sleep(float("inf"))
        return

    worker = Worker(
        client=client,
        task_queue=settings.TEMPORAL_TASK_QUEUE,
        workflows=[IncidentWorkflow],
        activities=[
            signal_activity,
            investigator_activity,
            fix_activity,
            comms_activity,
            runbook_activity,
        ],
    )

    logger.info("worker_started", task_queue=settings.TEMPORAL_TASK_QUEUE)
    await worker.run()


def main():
    """Entry point for the Temporal worker."""
    configure_logging()
    try:
        asyncio.run(start_worker())
    except KeyboardInterrupt:
        logger.info("worker_shutdown", reason="keyboard_interrupt")
        sys.exit(0)


if __name__ == "__main__":
    main()
