"""Celery beat task: dispatch due experiment schedules via the unified JobService.

A single periodic task runs every ~5 minutes and queries the
``experiment_schedules`` table for enabled rows whose ``next_run_at``
is in the past. For each due row, ``schedule_service.run_due_schedules``:

1. Claims the row by advancing ``next_run_at`` (idempotent — prevents
   double-fire if the beat overlaps).
2. Creates a new ``Experiment`` from the template config.
3. Starts a job through ``JobService`` (``trigger="schedule"``, ``schedule_id`` set).
4. Updates ``last_run_experiment_id``.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

from app.services.schedule_service import compute_next_schedule_run, run_due_schedules
from app.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)


def _compute_next_run(
    interval_seconds: int | None,
    cron_expression: str | None,
    relative_target_rule: dict[str, Any] | None = None,
) -> datetime | None:
    """Compute the next run timestamp from an interval or cron expression.

    Interval takes precedence when both are set. Cron expressions are parsed
    via ``croniter`` (supports standard 5-field and extended 6-field syntax).
    Returns None when no schedule can be computed.
    """
    next_run = compute_next_schedule_run(
        now=datetime.now(UTC),
        interval_seconds=interval_seconds,
        cron_expression=cron_expression,
        relative_target_rule=relative_target_rule,
    )
    if next_run is None and cron_expression:
        logger.warning("Invalid cron expression %r", cron_expression)
    return next_run


async def _run_due_schedules() -> None:
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.core.config import settings

    engine = create_async_engine(settings.DATABASE_URL, pool_pre_ping=True)
    async_session = async_sessionmaker(engine, expire_on_commit=False)

    try:
        async with async_session() as db:
            await run_due_schedules(db)
    finally:
        await engine.dispose()


@celery_app.task(name="app.tasks.schedule_task.dispatch_due_schedules")  # type: ignore[untyped-decorator]
def dispatch_due_schedules() -> None:
    """Celery beat entry point: claim and dispatch all due schedules."""
    asyncio.run(_run_due_schedules())
