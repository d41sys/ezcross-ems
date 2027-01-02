from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, inspect, null, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.models.enums import ExperimentStatus
from app.models.experiment import Experiment

MAX_EXPERIMENTS_LIMIT = 200


def _clamp_pagination(skip: int, limit: int, *, maximum: int) -> tuple[int, int]:
    """Clamp pagination offset and limit to safe non-negative bounds."""
    return max(0, skip), max(0, min(limit, maximum))


def _clamp_progress(progress_pct: int) -> int:
    """Clamp progress percentage to ``[0, 100]``."""
    return max(0, min(100, progress_pct))


# ── Status transition validation ───────────────────────────────────────────────

# Valid state machine transitions for experiment status
VALID_STATUS_TRANSITIONS: dict[ExperimentStatus, set[ExperimentStatus]] = {
    ExperimentStatus.QUEUED: {
        ExperimentStatus.RUNNING,
        ExperimentStatus.FAILED,
        ExperimentStatus.CANCELLED,
    },
    ExperimentStatus.RUNNING: {
        ExperimentStatus.COMPLETED,
        ExperimentStatus.FAILED,
        ExperimentStatus.CANCELLED,
    },
    ExperimentStatus.COMPLETED: set(),  # Terminal state
    ExperimentStatus.FAILED: set(),  # Terminal state
    ExperimentStatus.CANCELLED: set(),  # Terminal state
}


def validate_status_transition(
    current_status: ExperimentStatus,
    new_status: ExperimentStatus,
) -> None:
    """Validate that a status transition is allowed.

    Raises:
        ValueError: If the transition is invalid.
    """
    if current_status == new_status:
        return  # No-op transition is always valid

    allowed_transitions = VALID_STATUS_TRANSITIONS.get(current_status, set())
    if new_status not in allowed_transitions:
        allowed_str = (
            ", ".join(sorted(s.value for s in allowed_transitions))
            or "none (terminal state)"
        )
        raise ValueError(
            f"Invalid status transition: {current_status.value} → "
            f"{new_status.value}. "
            f"Allowed transitions from {current_status.value}: {allowed_str}"
        )


async def create_experiment(
    db: AsyncSession,
    created_by: int,
    environment_id: int | None,
    name: str,
    engine_id: str,
    service: str,
    dataset_id: int | None,
    target_column: str | None,
    baseline_column: str | None,
    covariate_columns: list[str],
    algorithm_ids: list[str],
    kpi_ids: list[str],
    target_role: str | None = None,
    time_series_inputs: list[dict[str, Any]] | None = None,
    optimization_scope: str | None = None,
    building_ids: list[int] | None = None,
    lec_id: int | None = None,
    workspace_id: int | None = None,
    forecast_horizon_days: int = 1,
    forecast_horizon_steps: int | None = None,
    validation_window_days: int | None = None,
    model_selection: dict[str, Any] | None = None,
    quantile_levels: list[float] | None = None,
    backtest_config: dict[str, Any] | None = None,
    weather_source: str | None = None,
    latitude: float | None = None,
    longitude: float | None = None,
    forecast_source_experiment_id: int | None = None,
    robust_quantile: str | None = None,
    parent_id: int | None = None,
    source_schedule_id: int | None = None,
    metalearn_config: dict[str, Any] | None = None,
    forecast_task_id: int | None = None,
    forecast_type: str | None = None,
    forecast_sources: dict[str, Any] | None = None,
    forecast_run_config: dict[str, Any] | None = None,
) -> Experiment:
    experiment = Experiment(
        workspace_id=workspace_id,
        environment_id=environment_id,
        created_by=created_by,
        name=name,
        engine_id=engine_id,
        service=service,
        dataset_id=dataset_id,
        target_column=target_column,
        baseline_column=baseline_column,
        covariate_columns=covariate_columns,
        time_series_inputs=time_series_inputs or [],
        target_role=target_role,
        algorithm_ids=algorithm_ids,
        kpi_ids=kpi_ids,
        forecast_horizon_days=forecast_horizon_days,
        forecast_horizon_steps=forecast_horizon_steps,
        validation_window_days=validation_window_days,
        model_selection=model_selection or {},
        quantile_levels=quantile_levels,
        backtest_config=backtest_config,
        weather_source=weather_source,
        latitude=latitude,
        longitude=longitude,
        forecast_source_experiment_id=forecast_source_experiment_id,
        robust_quantile=robust_quantile,
        parent_id=parent_id,
        optimization_scope=optimization_scope,
        building_ids=building_ids or [],
        lec_id=lec_id,
        source_schedule_id=source_schedule_id,
        metalearn_config=metalearn_config,
        forecast_task_id=forecast_task_id,
        forecast_type=forecast_type,
        forecast_sources=forecast_sources,
        forecast_run_config=forecast_run_config,
        logs=[],
    )
    db.add(experiment)
    await db.commit()
    await db.refresh(experiment)
    return experiment


async def get_experiment(
    db: AsyncSession,
    experiment_id: int,
    *,
    created_by: int | None = None,
    workspace_id: int | None = None,
) -> Experiment | None:
    stmt = select(Experiment).where(Experiment.id == experiment_id)
    if created_by is not None:
        stmt = stmt.where(Experiment.created_by == created_by)
    if workspace_id is not None:
        stmt = stmt.where(Experiment.workspace_id == workspace_id)
    result = await db.execute(stmt.limit(1))
    return result.scalar_one_or_none()


async def list_experiments(
    db: AsyncSession,
    created_by: int,
    skip: int = 0,
    limit: int = 50,
) -> list[Experiment]:
    safe_skip, safe_limit = _clamp_pagination(
        skip, limit, maximum=MAX_EXPERIMENTS_LIMIT
    )
    if safe_limit == 0:
        return []
    result = await db.execute(
        select(Experiment)
        .where(Experiment.created_by == created_by)
        .order_by(Experiment.created_at.desc(), Experiment.id.desc())
        .offset(safe_skip)
        .limit(safe_limit)
    )
    return list(result.scalars().all())


async def list_experiments_by_schedule(
    db: AsyncSession,
    schedule_id: int,
    skip: int = 0,
    limit: int = 50,
    *,
    created_by: int | None = None,
) -> list[Experiment]:
    safe_skip, safe_limit = _clamp_pagination(
        skip, limit, maximum=MAX_EXPERIMENTS_LIMIT
    )
    if safe_limit == 0:
        return []
    stmt = select(Experiment).where(Experiment.source_schedule_id == schedule_id)
    if created_by is not None:
        stmt = stmt.where(Experiment.created_by == created_by)
    result = await db.execute(
        stmt.order_by(Experiment.created_at.desc(), Experiment.id.desc())
        .offset(safe_skip)
        .limit(safe_limit)
    )
    return list(result.scalars().all())


async def list_recent_experiments_by_schedules(
    db: AsyncSession,
    schedule_ids: Sequence[int],
    *,
    limit_per_schedule: int = 8,
) -> dict[int, list[Experiment]]:
    """Batch-fetch up to ``limit_per_schedule`` most recent experiments per schedule.

    Executes a single window-function query partitioned by ``source_schedule_id``
    so callers listing schedules avoid ``1 + N`` per-schedule lookups.
    """
    unique_ids = list(dict.fromkeys(sid for sid in schedule_ids if sid > 0))
    safe_limit = max(0, min(limit_per_schedule, MAX_EXPERIMENTS_LIMIT))
    if not unique_ids or safe_limit == 0:
        return {}

    row_num = (
        func.row_number()
        .over(
            partition_by=Experiment.source_schedule_id,
            order_by=(Experiment.created_at.desc(), Experiment.id.desc()),
        )
        .label("rn")
    )
    ranked = (
        select(
            Experiment.id.label("id"),
            Experiment.source_schedule_id.label("source_schedule_id"),
            row_num,
        )
        .where(Experiment.source_schedule_id.in_(unique_ids))
        .subquery()
    )
    stmt = (
        select(Experiment)
        .join(ranked, Experiment.id == ranked.c.id)
        .where(ranked.c.rn <= safe_limit)
        .order_by(ranked.c.source_schedule_id.asc(), ranked.c.rn.asc())
    )
    result = await db.execute(stmt)
    grouped: dict[int, list[Experiment]] = {sid: [] for sid in unique_ids}
    for exp in result.scalars().all():
        if exp.source_schedule_id is not None:
            grouped.setdefault(exp.source_schedule_id, []).append(exp)
    return grouped


async def cancel_experiment_under_way(db: AsyncSession, experiment_id: int) -> None:
    """Cancel a run that is waiting or running. One that is over stays as it is."""
    await db.execute(
        update(Experiment)
        .where(
            Experiment.id == experiment_id,
            Experiment.status.in_([ExperimentStatus.QUEUED, ExperimentStatus.RUNNING]),
        )
        .values(status=ExperimentStatus.CANCELLED, completed_at=datetime.now(UTC))
    )
    await db.commit()


async def hand_over_experiment(
    db: AsyncSession, experiment_id: int, task_id: str, *, again: bool
) -> bool:
    """Name the task of a run before a worker can have it. Of two callers one gets it.

    With ``again`` it has to be over without results, else waiting without a task.
    """
    free = (
        (Experiment.status.in_([ExperimentStatus.FAILED, ExperimentStatus.CANCELLED]),)
        if again
        else (
            Experiment.status == ExperimentStatus.QUEUED,
            Experiment.task_id.is_(None),
        )
    )
    result = await db.execute(
        update(Experiment)
        .where(Experiment.id == experiment_id, *free)
        .values(
            status=ExperimentStatus.QUEUED,
            task_id=task_id,
            started_at=None,
            completed_at=None,
            duration_sec=None,
            error_message=None,
            progress_pct=0,
            results=null(),
        )
        .returning(Experiment.id)
    )
    handed = result.scalar_one_or_none() is not None
    await db.commit()
    return handed


async def fail_waiting_experiment(
    db: AsyncSession, experiment_id: int, error_message: str
) -> None:
    """Fail a run that no worker knows of: it would wait for ever."""
    await db.execute(
        update(Experiment)
        .where(
            Experiment.id == experiment_id,
            Experiment.status == ExperimentStatus.QUEUED,
        )
        .values(
            status=ExperimentStatus.FAILED,
            completed_at=datetime.now(UTC),
            error_message=error_message,
        )
    )
    await db.commit()


async def has_experiment_under_way(db: AsyncSession, schedule_id: int) -> bool:
    """Whether a run that the schedule made is waiting or running."""
    result = await db.execute(
        select(Experiment.id)
        .where(
            Experiment.source_schedule_id == schedule_id,
            Experiment.status.in_([ExperimentStatus.QUEUED, ExperimentStatus.RUNNING]),
        )
        .limit(1)
    )
    return result.scalar_one_or_none() is not None


async def count_experiments(db: AsyncSession, created_by: int) -> int:
    result = await db.execute(
        select(func.count(Experiment.id)).where(Experiment.created_by == created_by)
    )
    return int(result.scalar_one() or 0)


class RunTakenError(RuntimeError):
    """The run was given to another worker."""


def take_experiment(experiment: Experiment, task_id: str) -> None:
    """Let the worker of ``task_id`` write to the run for as long as it is its own."""
    if experiment.task_id not in (None, task_id):
        raise RunTakenError
    inspect(experiment).info["task_id"] = task_id


async def _lock_run(db: AsyncSession, experiment: Experiment) -> None:
    """Lock the run and read its status anew. A worker that it was taken from stops."""
    state = inspect(experiment)
    if not state.persistent:
        return
    await db.refresh(
        experiment, attribute_names=["status", "task_id"], with_for_update=True
    )
    own = state.info.get("task_id")
    if own is not None and experiment.task_id not in (None, own):
        await db.rollback()
        raise RunTakenError


async def set_experiment_task(
    db: AsyncSession, experiment: Experiment, task_id: str
) -> Experiment:
    """Keep the task of a run. The worker can be further already: its status stays."""
    experiment.task_id = task_id
    await db.commit()
    await db.refresh(experiment)
    return experiment


async def update_experiment_status(
    db: AsyncSession,
    experiment: Experiment,
    status: ExperimentStatus,
    *,
    started_at: datetime | None = None,
    completed_at: datetime | None = None,
    duration_sec: float | None = None,
    error_message: str | None = None,
) -> Experiment:
    # A cancel request may have landed since this row was loaded (the runner holds
    # one Experiment object for the whole run). Re-read the status under a row lock
    # so a late COMPLETED/FAILED write never overwrites CANCELLED.
    await _lock_run(db, experiment)
    if (
        inspect(experiment).persistent
        and experiment.status == ExperimentStatus.CANCELLED
        and status != ExperimentStatus.CANCELLED
    ):
        if experiment.completed_at is None:
            experiment.completed_at = completed_at or datetime.now(UTC)
        await db.commit()
        await db.refresh(experiment)
        return experiment

    validate_status_transition(experiment.status, status)

    experiment.status = status
    if started_at is not None:
        experiment.started_at = started_at
    if completed_at is not None:
        experiment.completed_at = completed_at
    if duration_sec is not None:
        experiment.duration_sec = duration_sec
    if error_message is not None:
        experiment.error_message = error_message
    await db.commit()
    await db.refresh(experiment)
    return experiment


async def update_experiment_progress(
    db: AsyncSession,
    experiment: Experiment,
    progress_pct: int,
    log_entry: str | None = None,
) -> Experiment:
    await _lock_run(db, experiment)
    experiment.progress_pct = _clamp_progress(progress_pct)
    if log_entry is not None:
        existing_logs = list(experiment.logs or [])
        experiment.logs = [*existing_logs, log_entry]
        flag_modified(experiment, "logs")
    await db.commit()
    await db.refresh(experiment)
    return experiment


async def add_experiment_logs(
    db: AsyncSession, experiment: Experiment, entries: list[str]
) -> None:
    await _lock_run(db, experiment)
    experiment.logs = [*(experiment.logs or []), *entries]
    await db.commit()


async def update_experiment_results(
    db: AsyncSession,
    experiment: Experiment,
    results: dict[str, Any],
    progress_pct: int = 100,
) -> Experiment:
    await _lock_run(db, experiment)
    experiment.results = results
    experiment.progress_pct = _clamp_progress(progress_pct)
    await db.commit()
    await db.refresh(experiment)
    return experiment


async def delete_experiment(db: AsyncSession, experiment: Experiment) -> None:
    await db.delete(experiment)
    await db.commit()


async def rename_experiment(
    db: AsyncSession, experiment: Experiment, name: str
) -> Experiment:
    experiment.name = name
    db.add(experiment)
    await db.commit()
    await db.refresh(experiment)
    return experiment
