"""Celery task: execute a TROEF environment run asynchronously.

Mirrors the simulation.run task pattern but keeps this path completely
separate so it does not share state or task queues with the existing
scenario/strategy simulation system.

Import path:  app.tasks.environment_run_task
Task name:    environment_run.execute
"""

from __future__ import annotations

import logging
from typing import Any

from app.tasks.async_bridge import run_async_task
from app.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(bind=True, name="environment_run.execute", max_retries=0)  # type: ignore[untyped-decorator]
def execute_environment_run_task(self: Any, run_id: int) -> dict[str, Any]:
    """Celery task wrapper that bridges sync Celery into the async runner.

    Returns a status dict so callers can inspect the Celery result backend
    without hitting the database:

        {"status": "COMPLETED", "run_id": 7}
        {"status": "FAILED",    "run_id": 7, "error": "..."}

    Database-level status is managed by run_environment_run() itself.
    """
    from app.core.database import AsyncSessionLocal
    from app.services.environment_run_runner import run_environment_run

    self.update_state(
        state="PROGRESS",
        meta={"percent": 0, "step": "starting", "run_id": run_id},
    )

    async def _run() -> None:
        async with AsyncSessionLocal() as db:
            await run_environment_run(run_id, db)

    try:
        self.update_state(
            state="PROGRESS",
            meta={"percent": 10, "step": "running", "run_id": run_id},
        )
        run_async_task(_run)
        logger.info("EnvironmentRun task completed: run_id=%d", run_id)
        return {"status": "COMPLETED", "run_id": run_id}

    except Exception as exc:
        logger.exception("EnvironmentRun task failed: run_id=%d error=%s", run_id, exc)
        return {
            "status": "FAILED",
            "run_id": run_id,
            "error": str(exc),
        }
