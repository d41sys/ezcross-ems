"""Celery task: run an experiment asynchronously.

Bridges the synchronous Celery worker into the async experiment runner
by spinning up a fresh event loop per task invocation.

Import path:  app.tasks.experiment_task
Task name:    experiment.run
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from app.tasks.async_bridge import on_time_limit, run_async_task, truncate_error_message
from app.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)


def _mark_failed(experiment_id: int, error_message: str) -> None:
    from app.core.database import AsyncSessionLocal
    from app.models.enums import ExperimentStatus
    from app.repositories.experiment_repository import (
        get_experiment,
        update_experiment_status,
    )

    terminal_statuses = frozenset(
        {
            ExperimentStatus.COMPLETED,
            ExperimentStatus.FAILED,
            ExperimentStatus.CANCELLED,
        }
    )

    async def _mark() -> None:
        async with AsyncSessionLocal() as db:
            experiment = await get_experiment(db, experiment_id)
            if experiment is None or experiment.status in terminal_statuses:
                return
            completed_at = datetime.now(UTC)
            duration_sec: float | None = None
            if experiment.started_at is not None:
                started_at = (
                    experiment.started_at
                    if experiment.started_at.tzinfo is not None
                    else experiment.started_at.replace(tzinfo=UTC)
                )
                duration_sec = (completed_at - started_at).total_seconds()
            await update_experiment_status(
                db,
                experiment,
                ExperimentStatus.FAILED,
                completed_at=completed_at,
                duration_sec=duration_sec,
                error_message=truncate_error_message(error_message),
            )

    try:
        run_async_task(_mark)
    except Exception:
        logger.exception(
            "Experiment task failed to persist FAILED fallback status: "
            "experiment_id=%d",
            experiment_id,
        )


@celery_app.task(
    bind=True,
    on_failure=on_time_limit(_mark_failed),
    name="experiment.run",
    max_retries=0,
)  # type: ignore[untyped-decorator]
def run_experiment_task(self: Any, experiment_id: int) -> dict[str, Any]:
    """Celery task wrapper that bridges sync Celery into the async runner.

    The task always returns a status dict so callers can inspect the
    Celery result backend without hitting the database:

        {"status": "COMPLETED", "experiment_id": 42}
        {"status": "FAILED",    "experiment_id": 42, "error": "..."}

    If an unhandled exception (including ``SoftTimeLimitExceeded``) escapes
    before :func:`run_experiment` records a terminal status, a best-effort
    idempotent fallback marks the database row ``FAILED`` without overwriting
    already-terminal records (``COMPLETED``, ``FAILED``, or ``CANCELLED``).
    """
    from app.core.database import AsyncSessionLocal
    from app.services.experiment_runner import run_experiment

    async def _run(eid: int) -> None:
        async with AsyncSessionLocal() as db:
            await run_experiment(eid, db)

    try:
        self.update_state(
            state="PROGRESS",
            meta={"percent": 0, "step": "starting", "experiment_id": experiment_id},
        )
        self.update_state(
            state="PROGRESS",
            meta={"percent": 5, "step": "running", "experiment_id": experiment_id},
        )
        run_async_task(lambda: _run(experiment_id))
        logger.info("Experiment task completed: experiment_id=%d", experiment_id)
        return {"status": "COMPLETED", "experiment_id": experiment_id}

    except Exception as exc:
        error_message = str(exc) or type(exc).__name__
        logger.exception(
            "Experiment task failed: experiment_id=%d error=%s",
            experiment_id,
            error_message,
        )

        _mark_failed(experiment_id, error_message)

        return {
            "status": "FAILED",
            "experiment_id": experiment_id,
            "error": error_message,
        }
