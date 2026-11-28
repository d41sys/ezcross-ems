"""Celery beat task: dispatch due experiment schedules.

A single periodic task runs every ~5 minutes and queries the
``experiment_schedules`` table for enabled rows whose ``next_run_at``
is in the past. For each due row it:

1. Claims the row by advancing ``next_run_at`` (idempotent — prevents
   double-fire if the beat overlaps).
2. Creates a new ``Experiment`` from the template config.
3. Enqueues the experiment task.
4. Updates ``last_run_experiment_id``.

Beat schedule entry (add to celery_app.conf.beat_schedule after
celery_app is configured):

    "dispatch-due-schedules": {
        "task": "app.tasks.schedule_task.dispatch_due_schedules",
        "schedule": 300,  # every 5 minutes
    }
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

from app.services.schedule_service import compute_next_schedule_run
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
    from sqlalchemy import select, update
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.core.config import settings
    from app.models.experiment_schedule import ExperimentSchedule
    from app.repositories.experiment_repository import create_experiment
    from app.tasks.experiment_task import run_experiment_task

    engine = create_async_engine(settings.DATABASE_URL, pool_pre_ping=True)
    async_session = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(UTC)

    async with async_session() as db:
        result = await db.execute(
            select(ExperimentSchedule).where(
                ExperimentSchedule.enabled == True,  # noqa: E712
                ExperimentSchedule.next_run_at != None,  # noqa: E711
                ExperimentSchedule.next_run_at <= now,
            )
        )
        due = result.scalars().all()
        if not due:
            logger.debug("No due experiment schedules.")
            await engine.dispose()
            return

        logger.info("dispatch_due_schedules: %d due schedule(s)", len(due))

        for schedule in due:
            try:
                # Advance next_run_at BEFORE enqueueing (idempotency guard).
                config = schedule.template_config or {}
                next_run = _compute_next_run(
                    schedule.interval_seconds,
                    schedule.cron_expression,
                    config.get("relative_target_rule"),
                )
                await db.execute(
                    update(ExperimentSchedule)
                    .where(ExperimentSchedule.id == schedule.id)
                    .values(next_run_at=next_run)
                )
                await db.commit()

                exp = await create_experiment(
                    db,
                    created_by=schedule.owner_id,
                    environment_id=config.get("environment_id"),
                    name=f"{schedule.name} (auto)",
                    engine_id=config.get("engine_id", "innova"),
                    service=config.get("service", "forecasting"),
                    source_schedule_id=schedule.id,
                    dataset_id=config.get("dataset_id"),
                    target_column=config.get("target_column"),
                    baseline_column=config.get("baseline_column"),
                    covariate_columns=config.get("covariate_columns", []),
                    algorithm_ids=config.get("algorithm_ids", []),
                    kpi_ids=config.get("kpi_ids", []),
                    time_series_inputs=config.get("time_series_inputs", []),
                    target_role=config.get("target_role", "load"),
                    forecast_horizon_days=config.get("forecast_horizon_days", 60),
                    forecast_horizon_steps=config.get("forecast_horizon_steps"),
                    validation_window_days=config.get("validation_window_days"),
                    model_selection=config.get("model_selection", {}),
                    quantile_levels=config.get("quantile_levels"),
                    backtest_config=config.get("backtest_config"),
                    weather_source=config.get("weather_source"),
                )

                result_task = run_experiment_task.delay(exp.id)

                await db.execute(
                    update(ExperimentSchedule)
                    .where(ExperimentSchedule.id == schedule.id)
                    .values(last_run_experiment_id=exp.id)
                )
                await db.commit()

                logger.info(
                    "Schedule %d dispatched experiment %d (task %s)",
                    schedule.id,
                    exp.id,
                    result_task.id,
                )
            except Exception as exc:  # noqa: BLE001 — per-schedule; don't abort others
                logger.exception("Schedule %d failed to dispatch: %s", schedule.id, exc)

    await engine.dispose()


@celery_app.task(name="app.tasks.schedule_task.dispatch_due_schedules")  # type: ignore[untyped-decorator]
def dispatch_due_schedules() -> None:
    """Celery beat entry point: claim and dispatch all due schedules."""
    asyncio.run(_run_due_schedules())
