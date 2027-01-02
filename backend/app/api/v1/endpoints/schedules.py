"""Experiment schedule CRUD endpoints.

POST   /schedules          201  create a new recurring schedule
GET    /schedules          200  list schedules for the current user
GET    /schedules/{id}     200  get a single schedule
PATCH  /schedules/{id}     200  enable / disable / rename
POST   /schedules/{id}/trigger  201  make one run now
DELETE /schedules/{id}     204  delete

Schedules trigger new experiment runs automatically via the Celery beat
task ``app.tasks.schedule_task.dispatch_due_schedules``.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import AfterValidator, BaseModel, Field

from app.api.v1.endpoints.jobs import get_job_service
from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.experiment import Experiment
from app.models.experiment_schedule import ExperimentSchedule
from app.models.user import User
from app.schemas.job import JobResponse
from app.services.job_service import (
    JobNotFoundError,
    JobService,
    JobWorkspaceAccessError,
)
from app.services.schedule_service import (
    AsyncSession,
    RelativeTargetRule,
    ScheduleServiceError,
    create_user_schedule,
    delete_user_schedule,
    get_user_schedule_with_recent_runs,
    known_timezone,
    list_user_schedules_with_recent_runs,
    run_schedule_now,
    update_user_schedule,
)

router = APIRouter(prefix="/schedules", tags=["schedules"])


class ScheduleCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    template_config: dict[str, Any]
    interval_seconds: int | None = Field(default=None, ge=60)
    cron_expression: str | None = Field(default=None, max_length=128)
    start_in_seconds: int | None = Field(default=None, ge=0)
    relative_target_rule: RelativeTargetRule | None = None
    timezone: Annotated[str, AfterValidator(known_timezone)] | None = Field(
        default=None,
        max_length=64,
        description="IANA zone of the cron expression and of an interval of whole days. UTC when empty.",
    )


class ScheduleUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    enabled: bool | None = None
    interval_seconds: int | None = Field(default=None, ge=60)


class ScheduleRunOut(BaseModel):
    id: int
    status: str
    created_at: str
    duration_sec: float | None
    metrics: dict[str, Any] | None
    error_message: str | None


class ScheduleOut(BaseModel):
    id: int
    owner_id: int
    name: str
    template_config: dict[str, Any]
    cron_expression: str | None
    interval_seconds: int | None
    timezone: str
    enabled: bool
    next_run_at: str | None
    last_run_experiment_id: int | None
    created_at: str
    recent_runs: list[ScheduleRunOut] = []

    @classmethod
    def from_orm(
        cls,
        s: ExperimentSchedule,
        recent_runs: Sequence[Experiment] | None = None,
    ) -> ScheduleOut:
        return cls(
            id=s.id,
            owner_id=s.owner_id,
            name=s.name,
            template_config=dict(s.template_config),
            cron_expression=s.cron_expression,
            interval_seconds=s.interval_seconds,
            timezone=s.timezone or "UTC",
            enabled=s.enabled,
            next_run_at=s.next_run_at.isoformat() if s.next_run_at else None,
            last_run_experiment_id=s.last_run_experiment_id,
            created_at=s.created_at.isoformat(),
            recent_runs=[_run_to_out(exp) for exp in (recent_runs or ())],
        )


def _run_to_out(exp: Experiment) -> ScheduleRunOut:
    return ScheduleRunOut(
        id=exp.id,
        status=(exp.status.value if hasattr(exp.status, "value") else str(exp.status)),
        created_at=exp.created_at.isoformat() if exp.created_at else "",
        duration_sec=exp.duration_sec,
        metrics=(exp.results or {}).get("metrics") if exp.results else None,
        error_message=exp.error_message,
    )


def _to_http_error(exc: ScheduleServiceError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


@router.post("", response_model=ScheduleOut, status_code=status.HTTP_201_CREATED)
async def create_schedule(
    payload: ScheduleCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ScheduleOut:
    try:
        schedule = await create_user_schedule(
            db,
            owner_id=current_user.id,
            name=payload.name,
            template_config=payload.template_config,
            interval_seconds=payload.interval_seconds,
            cron_expression=payload.cron_expression,
            start_in_seconds=payload.start_in_seconds,
            relative_target_rule=payload.relative_target_rule,
            timezone=payload.timezone,
        )
    except ScheduleServiceError as exc:
        raise _to_http_error(exc) from exc
    return ScheduleOut.from_orm(schedule)


@router.get("", response_model=list[ScheduleOut])
async def list_schedules(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[ScheduleOut]:
    rows = await list_user_schedules_with_recent_runs(db, owner_id=current_user.id)
    return [
        ScheduleOut.from_orm(schedule, recent_runs) for schedule, recent_runs in rows
    ]


@router.get("/{schedule_id}", response_model=ScheduleOut)
async def get_schedule(
    schedule_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ScheduleOut:
    try:
        schedule, recent_runs = await get_user_schedule_with_recent_runs(
            db,
            schedule_id=schedule_id,
            owner_id=current_user.id,
        )
    except ScheduleServiceError as exc:
        raise _to_http_error(exc) from exc
    return ScheduleOut.from_orm(schedule, recent_runs)


@router.patch("/{schedule_id}", response_model=ScheduleOut)
async def update_schedule(
    schedule_id: int,
    payload: ScheduleUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ScheduleOut:
    try:
        schedule = await update_user_schedule(
            db,
            schedule_id=schedule_id,
            owner_id=current_user.id,
            name=payload.name,
            enabled=payload.enabled,
            interval_seconds=payload.interval_seconds,
        )
    except ScheduleServiceError as exc:
        raise _to_http_error(exc) from exc
    return ScheduleOut.from_orm(schedule)


@router.post(
    "/{schedule_id}/trigger",
    response_model=JobResponse,
    status_code=status.HTTP_201_CREATED,
)
async def trigger_schedule_endpoint(
    schedule_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    job_service: JobService = Depends(get_job_service),
) -> JobResponse:
    """Make one run of a schedule now, unless one of it is under way (409)."""
    try:
        job = await run_schedule_now(
            db,
            schedule_id=schedule_id,
            owner_id=current_user.id,
            job_service=job_service,
        )
    except ScheduleServiceError as exc:
        raise _to_http_error(exc) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    except JobNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except JobWorkspaceAccessError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc
    return job


@router.delete("/{schedule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_schedule(
    schedule_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    try:
        await delete_user_schedule(
            db, schedule_id=schedule_id, owner_id=current_user.id
        )
    except ScheduleServiceError as exc:
        raise _to_http_error(exc) from exc
