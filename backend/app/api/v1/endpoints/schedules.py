"""Experiment schedule CRUD endpoints.

POST   /schedules          201  create a new recurring schedule
GET    /schedules          200  list schedules for the current user
GET    /schedules/{id}     200  get a single schedule
PATCH  /schedules/{id}     200  enable / disable / rename
DELETE /schedules/{id}     204  delete

Schedules trigger new experiment runs automatically via the Celery beat
task ``app.tasks.schedule_task.dispatch_due_schedules``.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints.jobs import get_job_service
from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.experiment_schedule import ExperimentSchedule
from app.models.user import User
from app.schemas.job import JobResponse
from app.services.job_service import (
    JobNotFoundError,
    JobService,
    JobWorkspaceAccessError,
)
from app.services.schedule_service import (
    RelativeTargetRule,
    compute_next_schedule_run,
    trigger_schedule_run,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/schedules", tags=["schedules"])


class ScheduleCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    template_config: dict[str, Any]
    interval_seconds: int | None = Field(default=None, ge=60)
    cron_expression: str | None = Field(default=None, max_length=128)
    start_in_seconds: int | None = Field(default=None, ge=0)
    relative_target_rule: RelativeTargetRule | None = None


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
    enabled: bool
    next_run_at: str | None
    last_run_experiment_id: int | None
    created_at: str
    recent_runs: list[ScheduleRunOut] = []

    @classmethod
    def from_orm(cls, s: ExperimentSchedule) -> ScheduleOut:
        return cls(
            id=s.id,
            owner_id=s.owner_id,
            name=s.name,
            template_config=dict(s.template_config),
            cron_expression=s.cron_expression,
            interval_seconds=s.interval_seconds,
            enabled=s.enabled,
            next_run_at=s.next_run_at.isoformat() if s.next_run_at else None,
            last_run_experiment_id=s.last_run_experiment_id,
            created_at=s.created_at.isoformat(),
            recent_runs=[],
        )


async def _attach_recent_runs(
    db: AsyncSession,
    schedule_id: int,
    limit: int = 8,
) -> list[ScheduleRunOut]:
    """Load a schedule's experiment history (via source_schedule_id)."""
    from app.repositories.experiment_repository import list_experiments_by_schedule

    if limit <= 0:
        return []
    runs = await list_experiments_by_schedule(db, schedule_id, skip=0, limit=limit)
    out: list[ScheduleRunOut] = []
    for exp in runs:
        out.append(
            ScheduleRunOut(
                id=exp.id,
                status=(
                    exp.status.value
                    if hasattr(exp.status, "value")
                    else str(exp.status)
                ),
                created_at=exp.created_at.isoformat() if exp.created_at else "",
                duration_sec=exp.duration_sec,
                metrics=(exp.results or {}).get("metrics") if exp.results else None,
                error_message=exp.error_message,
            )
        )
    return out


async def _get_owned_schedule(
    schedule_id: int, db: AsyncSession, user_id: int
) -> ExperimentSchedule:
    result = await db.execute(
        select(ExperimentSchedule).where(ExperimentSchedule.id == schedule_id)
    )
    schedule = result.scalar_one_or_none()
    if schedule is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Schedule not found"
        )
    if schedule.owner_id != user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")
    return schedule


@router.post("", response_model=ScheduleOut, status_code=status.HTTP_201_CREATED)
async def create_schedule(
    payload: ScheduleCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ScheduleOut:
    if (
        not payload.interval_seconds
        and not payload.cron_expression
        and payload.relative_target_rule is None
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                "Provide interval_seconds, cron_expression, or relative_target_rule."
            ),
        )
    first_run = compute_next_schedule_run(
        now=datetime.now(UTC),
        interval_seconds=payload.interval_seconds,
        cron_expression=payload.cron_expression,
        start_in_seconds=payload.start_in_seconds,
        relative_target_rule=payload.relative_target_rule,
    )
    if first_run is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Schedule timing could not be computed.",
        )
    template_config = {
        **payload.template_config,
        **(
            {"relative_target_rule": payload.relative_target_rule.model_dump()}
            if payload.relative_target_rule is not None
            else {}
        ),
    }

    schedule = ExperimentSchedule(
        owner_id=current_user.id,
        name=payload.name,
        template_config=template_config,
        interval_seconds=payload.interval_seconds,
        cron_expression=payload.cron_expression,
        enabled=True,
        next_run_at=first_run,
    )
    db.add(schedule)
    await db.commit()
    await db.refresh(schedule)
    logger.info("Schedule %d created by user %d", schedule.id, current_user.id)
    return ScheduleOut.from_orm(schedule)


@router.get("", response_model=list[ScheduleOut])
async def list_schedules(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[ScheduleOut]:
    result = await db.execute(
        select(ExperimentSchedule)
        .where(ExperimentSchedule.owner_id == current_user.id)
        .order_by(ExperimentSchedule.created_at.desc())
    )
    schedules = result.scalars().all()
    out: list[ScheduleOut] = []
    for s in schedules:
        item = ScheduleOut.from_orm(s)
        item.recent_runs = await _attach_recent_runs(db, s.id)
        out.append(item)
    return out


@router.get("/{schedule_id}", response_model=ScheduleOut)
async def get_schedule(
    schedule_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ScheduleOut:
    item = ScheduleOut.from_orm(
        await _get_owned_schedule(schedule_id, db, current_user.id)
    )
    item.recent_runs = await _attach_recent_runs(db, schedule_id)
    return item


@router.patch("/{schedule_id}", response_model=ScheduleOut)
async def update_schedule(
    schedule_id: int,
    payload: ScheduleUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ScheduleOut:
    schedule = await _get_owned_schedule(schedule_id, db, current_user.id)
    if payload.name is not None:
        schedule.name = payload.name
    if payload.enabled is not None:
        schedule.enabled = payload.enabled
    if payload.interval_seconds is not None:
        schedule.interval_seconds = payload.interval_seconds
    await db.commit()
    await db.refresh(schedule)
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
    """Trigger an immediate run of a schedule through the unified job contract."""
    schedule = await _get_owned_schedule(schedule_id, db, current_user.id)
    try:
        _, job = await trigger_schedule_run(db, schedule, job_service=job_service)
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
    schedule = await _get_owned_schedule(schedule_id, db, current_user.id)
    await db.delete(schedule)
    await db.commit()
