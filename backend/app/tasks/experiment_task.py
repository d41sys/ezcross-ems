"""Celery task: run an experiment asynchronously.

Bridges the synchronous Celery worker into the async experiment runner
by spinning up a fresh event loop per task invocation.

Import path:  app.tasks.experiment_task
Task name:    experiment.run
"""

from __future__ import annotations

import logging
from typing import Any

from app.tasks.async_bridge import run_async_task
from app.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(bind=True, name="experiment.run", max_retries=0)  # type: ignore[untyped-decorator]
def run_experiment_task(self: Any, experiment_id: int) -> dict[str, Any]:
    """Celery task wrapper that bridges sync Celery into the async runner.

    The task always returns a status dict so callers can inspect the
    Celery result backend without hitting the database:

        {"status": "COMPLETED", "experiment_id": 42}
        {"status": "FAILED",    "experiment_id": 42, "error": "..."}

    Database-level status is set by :func:`run_experiment` itself, so
    failures recorded here are redundant but harmless (belt-and-suspenders).
    """
    from app.core.database import AsyncSessionLocal
    from app.services.experiment_runner import run_experiment

    self.update_state(
        state="PROGRESS",
        meta={"percent": 0, "step": "starting", "experiment_id": experiment_id},
    )

    async def _run(eid: int) -> None:
        async with AsyncSessionLocal() as db:
            await run_experiment(eid, db)

    try:
        self.update_state(
            state="PROGRESS",
            meta={"percent": 5, "step": "running", "experiment_id": experiment_id},
        )
        run_async_task(lambda: _run(experiment_id))
        logger.info("Experiment task completed: experiment_id=%d", experiment_id)
        return {"status": "COMPLETED", "experiment_id": experiment_id}

    except Exception as exc:
        logger.exception(
            "Experiment task failed: experiment_id=%d error=%s", experiment_id, exc
        )
        return {
            "status": "FAILED",
            "experiment_id": experiment_id,
            "error": str(exc),
        }
