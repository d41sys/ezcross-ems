"""Celery task: run a simulation asynchronously.

Bridges the synchronous Celery worker into the async simulation runner
by spinning up a fresh event loop per task invocation.

Import path:  app.tasks.simulation_task
Task name:    simulation.run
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


def _mark_failed(
    simulation_id: int, error_message: str, task_id: str | None = None
) -> None:
    from app.core.database import AsyncSessionLocal
    from app.models.enums import SimulationStatus
    from app.repositories.simulation import get_simulation, update_simulation_status

    terminal_statuses = frozenset({SimulationStatus.COMPLETED, SimulationStatus.FAILED})

    async def _mark() -> None:
        async with AsyncSessionLocal() as db:
            sim = await get_simulation(db, simulation_id)
            if sim is None or sim.status in terminal_statuses:
                return
            if task_id is not None and sim.task_id not in (None, task_id):
                return
            await update_simulation_status(
                db,
                sim,
                SimulationStatus.FAILED,
                error_message=truncate_error_message(error_message),
            )

    try:
        run_async_task(_mark)
    except Exception:
        logger.exception(
            "Simulation task failed to persist FAILED fallback status: "
            "simulation_id=%d",
            simulation_id,
        )


@celery_app.task(
    bind=True,
    on_failure=on_time_limit(_mark_failed),
    name="simulation.run",
    max_retries=0,
)  # type: ignore[untyped-decorator]
def run_simulation_task(self: Any, simulation_id: int) -> dict[str, Any]:
    """Celery task wrapper that bridges sync Celery into the async runner.

    The task always returns a status dict so callers can inspect the
    Celery result backend without hitting the database:

        {"status": "COMPLETED", "simulation_id": 42}
        {"status": "FAILED",    "simulation_id": 42, "error": "..."}
        {"status": "CANCELLED", "simulation_id": 42}

    If an unhandled exception (including ``SoftTimeLimitExceeded``) escapes
    before :func:`run_simulation` records a terminal status, a best-effort
    idempotent fallback marks the database row ``FAILED`` without overwriting
    already-terminal records.
    """
    from app.core.database import AsyncSessionLocal
    from app.repositories.run_handover import RunTakenError
    from app.repositories.simulation import get_simulation
    from app.services.simulation_runner import run_simulation

    async def _run() -> dict[str, Any]:
        # AsyncSessionLocal is an async_sessionmaker — works as async ctx manager
        async with AsyncSessionLocal() as db:
            await run_simulation(simulation_id, db, task_id=self.request.id)
            sim = await get_simulation(db, simulation_id)
            return how_it_ended(sim, simulation_id=simulation_id)

    try:
        self.update_state(
            state="PROGRESS",
            meta={"percent": 0, "step": "starting", "simulation_id": simulation_id},
        )
        self.update_state(
            state="PROGRESS",
            meta={"percent": 10, "step": "running", "simulation_id": simulation_id},
        )
        answer = run_once(self, f"simulation:{simulation_id}", _run)
        logger.info("Simulation task ended: %s", answer)
        return answer

    except RunTakenError:
        # It was cancelled and started again. What is stored is of the other worker.
        logger.info("Simulation %d has another worker now", simulation_id)
        return {"status": "CANCELLED", "simulation_id": simulation_id}

    except (Retry, Reject):
        raise

    except Exception as exc:
        error_message = str(exc) or type(exc).__name__
        logger.exception(
            "Simulation task failed: simulation_id=%d error=%s",
            simulation_id,
            error_message,
        )

        _mark_failed(simulation_id, error_message, self.request.id)

        return {
            "status": "FAILED",
            "simulation_id": simulation_id,
            "error": error_message,
        }
