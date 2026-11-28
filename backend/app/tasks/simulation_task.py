"""Celery task: run a simulation asynchronously.

Bridges the synchronous Celery worker into the async simulation runner
by spinning up a fresh event loop per task invocation.

Import path:  app.tasks.simulation_task
Task name:    simulation.run
"""

from __future__ import annotations

import logging
from typing import Any

from app.tasks.async_bridge import run_async_task
from app.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(bind=True, name="simulation.run", max_retries=0)  # type: ignore[untyped-decorator]
def run_simulation_task(self: Any, simulation_id: int) -> dict[str, Any]:
    """Celery task wrapper that bridges sync Celery into the async runner.

    The task always returns a status dict so callers can inspect the
    Celery result backend without hitting the database:

        {"status": "COMPLETED", "simulation_id": 42}
        {"status": "FAILED",    "simulation_id": 42, "error": "..."}

    Database-level status is set by :func:`run_simulation` itself, so
    failures recorded here are redundant but harmless (belt-and-suspenders).
    """
    from app.core.database import AsyncSessionLocal
    from app.services.simulation_runner import run_simulation

    self.update_state(
        state="PROGRESS",
        meta={"percent": 0, "step": "starting", "simulation_id": simulation_id},
    )

    async def _run() -> None:
        # AsyncSessionLocal is an async_sessionmaker — works as async ctx manager
        async with AsyncSessionLocal() as db:
            await run_simulation(simulation_id, db)

    try:
        self.update_state(
            state="PROGRESS",
            meta={"percent": 10, "step": "running", "simulation_id": simulation_id},
        )
        run_async_task(_run)
        logger.info("Simulation task completed: simulation_id=%d", simulation_id)
        return {"status": "COMPLETED", "simulation_id": simulation_id}

    except Exception as exc:
        logger.exception(
            "Simulation task failed: simulation_id=%d error=%s", simulation_id, exc
        )
        return {
            "status": "FAILED",
            "simulation_id": simulation_id,
            "error": str(exc),
        }
