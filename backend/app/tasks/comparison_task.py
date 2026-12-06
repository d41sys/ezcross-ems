from __future__ import annotations

import logging
from typing import Any

from app.tasks.async_bridge import run_async_task, truncate_error_message
from app.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(bind=True, name="comparison.run", max_retries=0)  # type: ignore[untyped-decorator]
def run_comparison_task(self: Any, comparison_id: int) -> dict[str, Any]:
    from app.core.database import AsyncSessionLocal
    from app.models.enums import ComparisonStatus
    from app.repositories.algorithm_comparison import (
        get_algorithm_comparison,
        update_algorithm_comparison_status,
    )
    from app.services.comparison_runner import run_comparison

    terminal_statuses = frozenset({ComparisonStatus.COMPLETED, ComparisonStatus.FAILED})

    async def _run() -> None:
        async with AsyncSessionLocal() as db:
            comparison = await get_algorithm_comparison(db, comparison_id)
            if comparison is None:
                raise ValueError(f"Comparison {comparison_id} not found")
            await update_algorithm_comparison_status(
                db,
                comparison,
                status=ComparisonStatus.RUNNING,
            )
            await run_comparison(comparison_id, db)

    try:
        self.update_state(
            state="PROGRESS",
            meta={"comparison_id": comparison_id, "step": "running"},
        )
        run_async_task(_run)
        logger.info("Comparison task completed: comparison_id=%d", comparison_id)
        return {"status": "COMPLETED", "comparison_id": comparison_id}
    except Exception as exc:
        error_message = str(exc) or type(exc).__name__
        db_error_message = truncate_error_message(error_message)
        logger.exception(
            "Comparison task failed: comparison_id=%d error=%s",
            comparison_id,
            error_message,
        )

        async def _mark_failed() -> None:
            async with AsyncSessionLocal() as db:
                comparison = await get_algorithm_comparison(db, comparison_id)
                if comparison is None or comparison.status in terminal_statuses:
                    return
                await update_algorithm_comparison_status(
                    db,
                    comparison,
                    status=ComparisonStatus.FAILED,
                    error_message=db_error_message,
                )

        try:
            run_async_task(_mark_failed)
        except Exception:
            logger.exception(
                "Comparison task failed to persist FAILED fallback status: "
                "comparison_id=%d",
                comparison_id,
            )

        return {
            "status": "FAILED",
            "comparison_id": comparison_id,
            "error": error_message,
        }
