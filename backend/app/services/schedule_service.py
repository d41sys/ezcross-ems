from __future__ import annotations

import logging
from datetime import UTC, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession as AsyncSession

from app.models.dataset import Dataset
from app.models.environment import Environment
from app.models.experiment import Experiment
from app.models.experiment_schedule import ExperimentSchedule
from app.repositories import workspace_repository
from app.repositories.experiment_repository import (
    create_experiment,
    fail_waiting_experiment,
    has_experiment_under_way,
    list_recent_experiments_by_schedules,
)
from app.schemas.job import JobKind, JobResponse, JobTrigger
from app.services.forecast_task_service import create_forecast_run
from app.services.job_service import (
    NO_WORKER,
    JobDispatcher,
    JobNotFoundError,
    JobService,
    JobWorkspaceAccessError,
    get_default_job_service,
)

logger = logging.getLogger(__name__)


class ScheduleServiceError(Exception):
    """Base domain error raised by schedule service operations."""

    status_code: int = 500

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class ScheduleNotFoundError(ScheduleServiceError):
    """Raised when a schedule does not exist."""

    status_code = 404


class ScheduleForbiddenError(ScheduleServiceError):
    """Raised when a user does not own the requested schedule."""

    status_code = 403


class ScheduleValidationError(ScheduleServiceError):
    """Raised when schedule timing or configuration is invalid."""

    status_code = 422


class ScheduleBusyError(ScheduleServiceError):
    """Raised when a run is asked for while one of the same schedule is under way."""

    status_code = 409


def known_timezone(value: str) -> str:
    """The name of a time zone, or ``ValueError`` when nobody knows it."""
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        raise ValueError(f"Unknown timezone {value!r}") from exc
    return value


class RelativeTargetRule(BaseModel):
    """Run at a local wall-clock time for a relative target date.

    Example: forecast tomorrow before 09:00 today is represented as
    ``target_date_offset_days=1`` and ``execute_time="09:00"``.
    """

    target_date_offset_days: int = Field(ge=0, le=30)
    execute_time: str = Field(pattern=r"^\d{2}:\d{2}$")
    timezone: str = Field(default="UTC", min_length=1, max_length=64)

    @field_validator("execute_time")
    @classmethod
    def validate_execute_time(cls, value: str) -> str:
        hour_text, minute_text = value.split(":", maxsplit=1)
        hour = int(hour_text)
        minute = int(minute_text)
        if hour > 23 or minute > 59:
            raise ValueError("execute_time must be a valid HH:MM value")
        return value

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        return known_timezone(value)


def _next_relative_target_run(
    now: datetime,
    rule: RelativeTargetRule,
) -> datetime:
    local_zone = ZoneInfo(rule.timezone)
    local_now = now.astimezone(local_zone)
    hour_text, minute_text = rule.execute_time.split(":", maxsplit=1)
    execution_time = time(hour=int(hour_text), minute=int(minute_text))
    local_execution = datetime.combine(
        local_now.date(),
        execution_time,
        tzinfo=local_zone,
    )
    if local_execution <= local_now:
        local_execution = local_execution + timedelta(days=1)
    return local_execution.astimezone(UTC)


def _parse_relative_target_rule(
    value: RelativeTargetRule | dict[str, Any] | None,
) -> RelativeTargetRule | None:
    if value is None:
        return None
    if isinstance(value, RelativeTargetRule):
        return value
    return RelativeTargetRule.model_validate(value)


_DAY_SECONDS = 86_400


def _schedule_zone(name: str | None) -> ZoneInfo:
    """The zone that a schedule is set in. UTC for one without a zone that is known."""
    try:
        return ZoneInfo(known_timezone(name or "UTC"))
    except ValueError:
        return ZoneInfo("UTC")


# In template_config: the time of day of a schedule of whole days.
_TIME_OF_DAY = "time_of_day"


def _with_time_of_day(
    config: dict[str, Any] | None,
    run: datetime | None,
    interval_seconds: int | None,
    zone: ZoneInfo,
) -> dict[str, Any]:
    """``config`` with the time of day of ``run``, when it does not have one yet.

    It is kept apart from the next run: on the day the clock goes forward a run at 02:30
    happens at 03:30, and the days after it are at 02:30 again.
    """
    kept = dict(config or {})
    if run is not None and interval_seconds and interval_seconds % _DAY_SECONDS == 0:
        kept.setdefault(_TIME_OF_DAY, run.astimezone(zone).strftime("%H:%M:%S"))
    return kept


def _next_interval_run(
    planned: datetime,
    now: datetime,
    interval_seconds: int,
    zone: ZoneInfo,
    time_of_day: str | None = None,
) -> datetime:
    """The first time after ``now`` in the rhythm of ``planned``.

    An interval of whole days keeps its time of day in ``zone`` when the clock changes.
    """
    interval = timedelta(seconds=interval_seconds)
    whole_days = interval_seconds % _DAY_SECONDS == 0
    start = planned.astimezone(zone if whole_days else UTC)
    if whole_days and time_of_day:
        hour, minute, second = (int(part) for part in time_of_day.split(":"))
        start = start.replace(hour=hour, minute=minute, second=second)
    steps = max(1, (now - planned) // interval)
    while (following := (start + steps * interval).astimezone(UTC)) <= now:
        steps += 1
    return following


def compute_next_schedule_run(
    *,
    now: datetime,
    interval_seconds: int | None,
    cron_expression: str | None,
    start_in_seconds: int | None = None,
    relative_target_rule: RelativeTargetRule | dict[str, Any] | None = None,
    timezone: str | None = None,
) -> datetime | None:
    """Compute a schedule fire time from interval, cron, or relative rule.

    A cron expression and an interval of whole days are read in ``timezone``.
    """
    now_utc = now.astimezone(UTC)
    if start_in_seconds is not None:
        return now_utc + timedelta(seconds=start_in_seconds)
    if interval_seconds and interval_seconds > 0:
        return _next_interval_run(
            now_utc, now_utc, interval_seconds, _schedule_zone(timezone)
        )
    if cron_expression:
        try:
            from croniter import croniter  # type: ignore[import-untyped]

            local_now = now_utc.astimezone(_schedule_zone(timezone))
            result: datetime = croniter(cron_expression, local_now).get_next(datetime)
            return result.astimezone(UTC).replace(microsecond=0)
        except Exception:
            return None
    parsed_rule = _parse_relative_target_rule(relative_target_rule)
    if parsed_rule is not None:
        return _next_relative_target_run(now_utc, parsed_rule)
    return None


def next_usual_run(schedule: ExperimentSchedule, now: datetime) -> datetime | None:
    """The next usual time of a schedule whose own next time may be past.

    An interval keeps its rhythm: one that ran at 06:00 runs at 06:00 again.
    """
    planned = schedule.next_run_at
    if planned is not None and planned > now:
        return planned
    if planned is not None and schedule.interval_seconds:
        return _next_interval_run(
            planned,
            now,
            schedule.interval_seconds,
            _schedule_zone(schedule.timezone),
            (schedule.template_config or {}).get(_TIME_OF_DAY),
        )
    return compute_next_schedule_run(
        now=now,
        interval_seconds=schedule.interval_seconds,
        cron_expression=schedule.cron_expression,
        relative_target_rule=(schedule.template_config or {}).get(
            "relative_target_rule"
        ),
        timezone=schedule.timezone,
    )


_MAX_PG_INT32 = 2_147_483_647


def _parse_optional_positive_int(raw: Any, field_name: str) -> int | None:
    """Validate an optional positive 32-bit integer field from ``template_config``."""
    if raw is None:
        return None
    if (
        isinstance(raw, bool)
        or not isinstance(raw, int)
        or raw < 1
        or raw > _MAX_PG_INT32
    ):
        raise ValueError(f"{field_name} must be a positive integer")
    return raw


def _extract_time_series_inputs(
    config: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[int]]:
    """Validate ``time_series_inputs`` and extract any referenced dataset IDs."""
    raw_inputs = config.get("time_series_inputs")
    if raw_inputs is None:
        return [], []
    if not isinstance(raw_inputs, list):
        raise ValueError("template_config.time_series_inputs must be a list")

    validated_inputs: list[dict[str, Any]] = []
    dataset_ids: list[int] = []
    for idx, entry in enumerate(raw_inputs):
        if not isinstance(entry, dict):
            raise ValueError(
                f"template_config.time_series_inputs[{idx}] must be an object"
            )
        ts_dataset_id = _parse_optional_positive_int(
            entry.get("dataset_id"),
            f"template_config.time_series_inputs[{idx}].dataset_id",
        )
        if ts_dataset_id is not None:
            dataset_ids.append(ts_dataset_id)
        validated_inputs.append(entry)
    return validated_inputs, dataset_ids


async def _validate_schedule_resources(
    db: AsyncSession,
    owner_id: int,
    *,
    workspace_id: int | None,
    environment_id: int | None,
    dataset_ids: list[int],
) -> None:
    """Enforce ownership/workspace membership for resources referenced by a schedule."""
    if environment_id is not None:
        env_result = await db.execute(
            select(Environment).where(Environment.id == environment_id)
        )
        env = env_result.scalar_one_or_none()
        if env is None:
            raise JobNotFoundError(f"Environment {environment_id} not found")
        if env.user_id != owner_id:
            raise JobWorkspaceAccessError("You do not have access to this environment")

    unique_dataset_ids = list(dict.fromkeys(dataset_ids))
    if not unique_dataset_ids:
        return

    ds_result = await db.execute(
        select(Dataset).where(Dataset.id.in_(unique_dataset_ids))
    )
    datasets_by_id = {ds.id: ds for ds in ds_result.scalars().all()}

    # workspace_id has already been verified for owner_id when present.
    verified_workspaces: set[int] = (
        {workspace_id} if workspace_id is not None else set()
    )
    for ds_id in unique_dataset_ids:
        dataset = datasets_by_id.get(ds_id)
        if dataset is None:
            raise JobNotFoundError(f"Dataset {ds_id} not found")
        if dataset.workspace_id is not None:
            if dataset.workspace_id not in verified_workspaces:
                member = await workspace_repository.get_member(
                    db, dataset.workspace_id, owner_id
                )
                if member is None:
                    raise JobWorkspaceAccessError(
                        "You do not have access to this dataset's workspace"
                    )
                verified_workspaces.add(dataset.workspace_id)
        elif dataset.uploaded_by != owner_id:
            raise JobWorkspaceAccessError("You do not have access to this dataset")


async def _create_template_run(
    db: AsyncSession, schedule: ExperimentSchedule, job_service: JobService
) -> Experiment:
    """Make the experiment that the template of a schedule describes."""
    config = dict(schedule.template_config or {})
    workspace_id = _parse_optional_positive_int(
        config.get("workspace_id"), "template_config.workspace_id"
    )
    environment_id = _parse_optional_positive_int(
        config.get("environment_id"), "template_config.environment_id"
    )
    dataset_id = _parse_optional_positive_int(
        config.get("dataset_id"), "template_config.dataset_id"
    )
    time_series_inputs, ts_dataset_ids = _extract_time_series_inputs(config)
    referenced_dataset_ids = [
        *([dataset_id] if dataset_id is not None else []),
        *ts_dataset_ids,
    ]
    if workspace_id is not None:
        await job_service.validate_workspace_access(db, schedule.owner_id, workspace_id)

    await _validate_schedule_resources(
        db,
        schedule.owner_id,
        workspace_id=workspace_id,
        environment_id=environment_id,
        dataset_ids=referenced_dataset_ids,
    )

    return await create_experiment(
        db,
        created_by=schedule.owner_id,
        environment_id=environment_id,
        workspace_id=workspace_id,
        name=f"{schedule.name} (auto)",
        engine_id=config.get("engine_id", "innova"),
        service=config.get("service", "forecasting"),
        source_schedule_id=schedule.id,
        dataset_id=dataset_id,
        target_column=config.get("target_column"),
        baseline_column=config.get("baseline_column"),
        covariate_columns=config.get("covariate_columns", []),
        algorithm_ids=config.get("algorithm_ids", []),
        kpi_ids=config.get("kpi_ids", []),
        time_series_inputs=time_series_inputs,
        target_role=config.get("target_role", "load"),
        forecast_horizon_days=config.get("forecast_horizon_days", 60),
        forecast_horizon_steps=config.get("forecast_horizon_steps"),
        validation_window_days=config.get("validation_window_days"),
        model_selection=config.get("model_selection", {}),
        quantile_levels=config.get("quantile_levels"),
        backtest_config=config.get("backtest_config"),
        weather_source=config.get("weather_source"),
    )


async def trigger_schedule_run(
    db: AsyncSession,
    schedule: ExperimentSchedule,
    *,
    job_service: JobService | None = None,
    dispatcher: JobDispatcher | None = None,
) -> tuple[Experiment, JobResponse]:
    """Create an Experiment for *schedule* and start it via ``JobService``."""
    service = job_service or get_default_job_service()
    if schedule.forecast_task_id is not None:
        exp = await create_forecast_run(
            db,
            schedule.forecast_task_id,
            schedule.owner_id,
            source_schedule_id=schedule.id,
        )
    else:
        exp = await _create_template_run(db, schedule, service)

    try:
        job = await service.start_job(
            user_id=schedule.owner_id,
            kind=JobKind.SCHEDULED,
            workspace_id=exp.workspace_id,
            target_id=exp.id,
            payload={
                "experiment_id": exp.id,
                "schedule_id": schedule.id,
                "schedule_name": schedule.name,
                "engine_id": exp.engine_id,
                "service": exp.service,
            },
            trigger=JobTrigger.SCHEDULE,
            schedule_id=schedule.id,
            name=f"{schedule.name} (scheduled)",
            db=db,
            dispatcher=dispatcher,
        )
    except JobWorkspaceAccessError as exc:
        await fail_waiting_experiment(db, exp.id, str(exc))
        raise
    except Exception:
        await fail_waiting_experiment(db, exp.id, NO_WORKER)
        raise

    await db.execute(
        update(ExperimentSchedule)
        .where(ExperimentSchedule.id == schedule.id)
        .values(last_run_experiment_id=exp.id)
    )
    await db.commit()
    await db.refresh(exp)

    logger.info(
        "Schedule %d dispatched experiment %d via job %s (task %s)",
        schedule.id,
        exp.id,
        job.job_id,
        job.celery_task_id,
    )
    return exp, job


async def run_schedule_now(
    db: AsyncSession,
    *,
    schedule_id: int,
    owner_id: int,
    job_service: JobService | None = None,
) -> JobResponse:
    """Make one run of an owned schedule, paused or not. Its next usual time stays.

    The lock on the schedule is held until its new run is stored, so that of two
    requests at once the second one sees the run of the first.
    """
    schedule = await get_owned_schedule(
        db, schedule_id=schedule_id, owner_id=owner_id, lock=True
    )
    if await has_experiment_under_way(db, schedule.id):
        raise ScheduleBusyError("A run of this schedule is still under way.")
    _, job = await trigger_schedule_run(db, schedule, job_service=job_service)
    return job


async def run_due_schedules(
    db: AsyncSession,
    *,
    now: datetime | None = None,
    job_service: JobService | None = None,
    dispatcher: JobDispatcher | None = None,
) -> list[JobResponse]:
    """Claim all enabled due schedules and dispatch each through ``JobService``."""
    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    result = await db.execute(
        select(ExperimentSchedule).where(
            ExperimentSchedule.enabled == True,  # noqa: E712
            ExperimentSchedule.next_run_at != None,  # noqa: E711
            ExperimentSchedule.next_run_at <= now_utc,
        )
    )
    due = list(result.scalars().all())
    if not due:
        logger.debug("No due experiment schedules.")
        return []

    logger.info("run_due_schedules: %d due schedule(s)", len(due))
    dispatched_jobs: list[JobResponse] = []

    for schedule in due:
        try:
            # One from before the time of day was kept takes that of its planned run.
            schedule.template_config = _with_time_of_day(
                schedule.template_config,
                schedule.next_run_at,
                schedule.interval_seconds,
                _schedule_zone(schedule.timezone),
            )
            next_run = next_usual_run(schedule, now_utc)
            if next_run is None and schedule.cron_expression:
                logger.warning("Invalid cron expression %r", schedule.cron_expression)

            # Advance next_run_at BEFORE enqueueing. Of two that look at the same time,
            # only the one that still finds the old time makes the run.
            claimed = await db.scalar(
                update(ExperimentSchedule)
                .where(
                    ExperimentSchedule.id == schedule.id,
                    ExperimentSchedule.enabled.is_(True),
                    ExperimentSchedule.next_run_at == schedule.next_run_at,
                )
                .values(next_run_at=next_run)
                .returning(ExperimentSchedule.id)
            )
            await db.commit()
            if claimed is None:
                continue

            _, job = await trigger_schedule_run(
                db,
                schedule,
                job_service=job_service,
                dispatcher=dispatcher,
            )
            dispatched_jobs.append(job)
        except Exception as exc:  # noqa: BLE001 — per-schedule; don't abort others
            logger.exception("Schedule %d failed to dispatch: %s", schedule.id, exc)

    return dispatched_jobs


async def create_user_schedule(
    db: AsyncSession,
    *,
    owner_id: int,
    name: str,
    template_config: dict[str, Any],
    interval_seconds: int | None = None,
    cron_expression: str | None = None,
    start_in_seconds: int | None = None,
    relative_target_rule: RelativeTargetRule | None = None,
    timezone: str | None = None,
) -> ExperimentSchedule:
    """Validate timing, persist a new recurring schedule, and return it."""
    if not interval_seconds and not cron_expression and relative_target_rule is None:
        raise ScheduleValidationError(
            "Provide interval_seconds, cron_expression, or relative_target_rule."
        )
    first_run = compute_next_schedule_run(
        now=datetime.now(UTC),
        interval_seconds=interval_seconds,
        cron_expression=cron_expression,
        start_in_seconds=start_in_seconds,
        relative_target_rule=relative_target_rule,
        timezone=timezone,
    )
    if first_run is None:
        raise ScheduleValidationError("Schedule timing could not be computed.")

    merged_config: dict[str, Any] = {
        **template_config,
        **(
            {"relative_target_rule": relative_target_rule.model_dump()}
            if relative_target_rule is not None
            else {}
        ),
    }

    schedule = ExperimentSchedule(
        owner_id=owner_id,
        name=name,
        template_config=_with_time_of_day(
            merged_config, first_run, interval_seconds, _schedule_zone(timezone)
        ),
        interval_seconds=interval_seconds,
        cron_expression=cron_expression,
        timezone=timezone,
        enabled=True,
        next_run_at=first_run,
    )
    db.add(schedule)
    await db.commit()
    await db.refresh(schedule)
    logger.info("Schedule %d created by user %d", schedule.id, owner_id)
    return schedule


async def get_owned_schedule(
    db: AsyncSession,
    *,
    schedule_id: int,
    owner_id: int,
    lock: bool = False,
) -> ExperimentSchedule:
    """Fetch a schedule by ID and enforce owner access."""
    stmt = select(ExperimentSchedule).where(ExperimentSchedule.id == schedule_id)
    if lock:
        stmt = stmt.with_for_update()
    result = await db.execute(stmt)
    schedule = result.scalar_one_or_none()
    if schedule is None:
        raise ScheduleNotFoundError("Schedule not found")
    if schedule.owner_id != owner_id:
        raise ScheduleForbiddenError("Forbidden")
    return schedule


async def list_user_schedules_with_recent_runs(
    db: AsyncSession,
    *,
    owner_id: int,
    recent_runs_limit: int = 8,
) -> list[tuple[ExperimentSchedule, list[Experiment]]]:
    """List a user's schedules and batch-load recent runs in 2 queries total."""
    result = await db.execute(
        select(ExperimentSchedule)
        .where(ExperimentSchedule.owner_id == owner_id)
        .order_by(ExperimentSchedule.created_at.desc())
    )
    schedules = list(result.scalars().all())
    if not schedules:
        return []

    runs_by_schedule = await list_recent_experiments_by_schedules(
        db,
        [schedule.id for schedule in schedules],
        limit_per_schedule=recent_runs_limit,
    )
    return [(schedule, runs_by_schedule.get(schedule.id, [])) for schedule in schedules]


async def get_user_schedule_with_recent_runs(
    db: AsyncSession,
    *,
    schedule_id: int,
    owner_id: int,
    recent_runs_limit: int = 8,
) -> tuple[ExperimentSchedule, list[Experiment]]:
    """Fetch an owned schedule along with its recent experiment runs."""
    schedule = await get_owned_schedule(db, schedule_id=schedule_id, owner_id=owner_id)
    runs_by_schedule = await list_recent_experiments_by_schedules(
        db,
        [schedule.id],
        limit_per_schedule=recent_runs_limit,
    )
    return schedule, runs_by_schedule.get(schedule.id, [])


async def update_user_schedule(
    db: AsyncSession,
    *,
    schedule_id: int,
    owner_id: int,
    name: str | None = None,
    enabled: bool | None = None,
    interval_seconds: int | None = None,
) -> ExperimentSchedule:
    """Update mutable fields on an owned schedule and persist the changes.

    A schedule that is resumed does not make up for the times it was paused.
    """
    schedule = await get_owned_schedule(db, schedule_id=schedule_id, owner_id=owner_id)
    if name is not None:
        schedule.name = name
    if interval_seconds is not None:
        if interval_seconds != schedule.interval_seconds:
            config = dict(schedule.template_config or {})
            config.pop(_TIME_OF_DAY, None)
            schedule.template_config = config
        schedule.interval_seconds = interval_seconds
    if enabled is not None:
        if enabled and not schedule.enabled:
            schedule.next_run_at = next_usual_run(schedule, datetime.now(UTC))
        schedule.enabled = enabled
    await db.commit()
    await db.refresh(schedule)
    return schedule


async def delete_user_schedule(
    db: AsyncSession,
    *,
    schedule_id: int,
    owner_id: int,
) -> None:
    """Delete an owned schedule."""
    schedule = await get_owned_schedule(db, schedule_id=schedule_id, owner_id=owner_id)
    await db.delete(schedule)
    await db.commit()
