"""Celery task: run an experiment asynchronously.

Bridges the synchronous Celery worker into the async experiment runner
by spinning up a fresh event loop per task invocation.

Import path:  app.tasks.experiment_task
Task name:    experiment.run
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from functools import partial
from typing import Any

from celery.exceptions import Retry  # type: ignore[import-untyped]

from app.tasks.async_bridge import (
    how_it_ended,
    on_time_limit,
    run_async_task,
    run_once,
    truncate_error_message,
)
from app.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)


def _mark_failed(
    experiment_id: int, error_message: str, task_id: str | None = None
) -> None:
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
            if task_id is not None and experiment.task_id not in (None, task_id):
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


def _on_failure(task: Any, exc: Exception, task_id: str, args: Any, *rest: Any) -> None:
    mark_failed = partial(_mark_failed, task_id=task_id)
    on_time_limit(mark_failed)(task, exc, task_id, args, *rest)


@celery_app.task(
    bind=True,
    on_failure=_on_failure,
    name="experiment.run",
    max_retries=0,
)  # type: ignore[untyped-decorator]
def run_experiment_task(self: Any, experiment_id: int) -> dict[str, Any]:
    """Celery task wrapper that bridges sync Celery into the async runner.

    The task always returns a status dict so callers can inspect the
    Celery result backend without hitting the database:

        {"status": "COMPLETED", "experiment_id": 42}
        {"status": "FAILED",    "experiment_id": 42, "error": "..."}
        {"status": "CANCELLED", "experiment_id": 42}

    If an unhandled exception (including ``SoftTimeLimitExceeded``) escapes
    before :func:`run_experiment` records a terminal status, a best-effort
    idempotent fallback marks the database row ``FAILED`` without overwriting
    already-terminal records (``COMPLETED``, ``FAILED``, or ``CANCELLED``).
    """
    from app.core.database import AsyncSessionLocal
    from app.repositories.experiment_repository import RunTakenError, get_experiment
    from app.services.experiment_runner import run_experiment

    async def _run() -> dict[str, Any]:
        async with AsyncSessionLocal() as db:
            await run_experiment(experiment_id, db, task_id=self.request.id)
            experiment = await get_experiment(db, experiment_id)
            return how_it_ended(experiment, experiment_id=experiment_id)

    try:
        self.update_state(
            state="PROGRESS",
            meta={"percent": 0, "step": "starting", "experiment_id": experiment_id},
        )
        self.update_state(
            state="PROGRESS",
            meta={"percent": 5, "step": "running", "experiment_id": experiment_id},
        )
        answer = run_once(self, f"experiment:{experiment_id}", _run)
        logger.info("Experiment task ended: %s", answer)
        return answer

    except RunTakenError:
        # It was cancelled and started again. What is stored is of the other worker.
        logger.info("Experiment %d has another worker now", experiment_id)
        return {"status": "CANCELLED", "experiment_id": experiment_id}

    except Retry:
        raise

    except Exception as exc:
        error_message = str(exc) or type(exc).__name__
        logger.exception(
            "Experiment task failed: experiment_id=%d error=%s",
            experiment_id,
            error_message,
        )

        _mark_failed(experiment_id, error_message, self.request.id)

        return {
            "status": "FAILED",
            "experiment_id": experiment_id,
            "error": error_message,
        }
