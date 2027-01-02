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

from celery.exceptions import Reject, Retry  # type: ignore[import-untyped]

from app.tasks.async_bridge import (
    how_it_ended,
    on_time_limit,
    run_async_task,
    run_once,
    truncate_error_message,
)
from app.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)


def _mark_failed(run_id: int, error_message: str, task_id: str | None = None) -> None:
    from app.core.database import AsyncSessionLocal
    from app.models.enums import SimulationStatus
    from app.repositories.environment_run import (
        get_environment_run,
        update_environment_run_status,
    )

    terminal_statuses = frozenset({SimulationStatus.COMPLETED, SimulationStatus.FAILED})

    async def _mark() -> None:
        async with AsyncSessionLocal() as db:
            env_run = await get_environment_run(db, run_id)
            if env_run is None or env_run.status in terminal_statuses:
                return
            if task_id is not None and env_run.task_id not in (None, task_id):
                return
            await update_environment_run_status(
                db,
                env_run,
                status=SimulationStatus.FAILED,
                error_message=truncate_error_message(error_message),
            )

    try:
        run_async_task(_mark)
    except Exception:
        logger.exception(
            "EnvironmentRun task failed to persist FAILED fallback status: run_id=%d",
            run_id,
        )


@celery_app.task(
    bind=True,
    on_failure=on_time_limit(_mark_failed),
    name="environment_run.execute",
    max_retries=0,
)  # type: ignore[untyped-decorator]
def execute_environment_run_task(self: Any, run_id: int) -> dict[str, Any]:
    """Celery task wrapper that bridges sync Celery into the async runner.

    Returns a status dict so callers can inspect the Celery result backend
    without hitting the database:

        {"status": "COMPLETED", "run_id": 7}
        {"status": "FAILED",    "run_id": 7, "error": "..."}
        {"status": "CANCELLED", "run_id": 7}

    If an unhandled exception (including ``SoftTimeLimitExceeded``) escapes
    before :func:`run_environment_run` records a terminal status, a best-effort
    idempotent fallback marks the database row ``FAILED`` without overwriting
    already-terminal records.
    """
    from app.core.database import AsyncSessionLocal
    from app.repositories.environment_run import get_environment_run
    from app.repositories.run_handover import RunTakenError
    from app.services.environment_run_runner import run_environment_run

    async def _run() -> dict[str, Any]:
        async with AsyncSessionLocal() as db:
            await run_environment_run(run_id, db, task_id=self.request.id)
            run = await get_environment_run(db, run_id)
            return how_it_ended(run, run_id=run_id)

    try:
        self.update_state(
            state="PROGRESS",
            meta={"percent": 0, "step": "starting", "run_id": run_id},
        )
        self.update_state(
            state="PROGRESS",
            meta={"percent": 10, "step": "running", "run_id": run_id},
        )
        answer = run_once(self, f"environment_run:{run_id}", _run)
        logger.info("EnvironmentRun task ended: %s", answer)
        return answer

    except RunTakenError:
        # It was cancelled and started again. What is stored is of the other worker.
        logger.info("EnvironmentRun %d has another worker now", run_id)
        return {"status": "CANCELLED", "run_id": run_id}

    except (Retry, Reject):
        raise

    except Exception as exc:
        error_message = str(exc) or type(exc).__name__
        logger.exception(
            "EnvironmentRun task failed: run_id=%d error=%s",
            run_id,
            error_message,
        )

        _mark_failed(run_id, error_message, self.request.id)

        return {
            "status": "FAILED",
            "run_id": run_id,
            "error": error_message,
        }
