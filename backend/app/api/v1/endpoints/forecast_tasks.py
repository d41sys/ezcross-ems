"""API endpoints for the Forecast Workbench."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.repositories import dataset_repository, workspace_repository
from app.schemas.forecast_task import (
    ForecastCrawlRequest,
    ForecastModelCatalogResponse,
    ForecastRunSummary,
    ForecastSeriesResponse,
    ForecastTaskCreate,
    ForecastTaskResponse,
    ForecastTaskUpdate,
    ForecastType,
    HistoricalCrawlRequest,
    ProfileRequest,
    ScheduleRequest,
)
from app.services import forecast_task_service

router = APIRouter(prefix="/forecast-tasks", tags=["forecast-tasks"])

_MAX_SKIP = 10_000
_MAX_LIMIT = 200


def _validate_clean_name(name: str | None) -> None:
    if name is None:
        return
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Task name cannot contain control characters.",
        )
    if not name.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Task name cannot be blank.",
        )


async def _verify_workspace_access(
    db: AsyncSession,
    workspace_id: int | None,
    user_id: int,
) -> None:
    if workspace_id is None:
        return
    if workspace_id < 1:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="workspace_id must be a positive integer.",
        )
    workspace = await workspace_repository.get_by_id(db, workspace_id)
    if workspace is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found",
        )
    member = await workspace_repository.get_member(db, workspace_id, user_id)
    if member is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not a member of this workspace",
        )


async def _verify_dataset_access(
    db: AsyncSession,
    dataset_id: int | None,
    user_id: int,
) -> None:
    if dataset_id is None:
        return
    if dataset_id < 1:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="dataset_id must be a positive integer.",
        )
    dataset = await dataset_repository.get_by_id(db, dataset_id)
    if dataset is None or dataset.uploaded_by != user_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Dataset {dataset_id} not found",
        )


@router.get("", response_model=list[ForecastTaskResponse])
async def list_forecast_tasks(
    workspace_id: int | None = Query(default=None, ge=1),
    skip: int = Query(default=0, ge=0, le=_MAX_SKIP),
    limit: int = Query(default=50, ge=1, le=_MAX_LIMIT),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[ForecastTaskResponse]:
    """List forecast tasks for current user with bounded pagination."""
    await _verify_workspace_access(db, workspace_id, user.id)
    tasks = await forecast_task_service.list_forecast_tasks(
        db, user_id=user.id, workspace_id=workspace_id
    )
    page = tasks[skip : skip + limit]
    return [await forecast_task_service.enrich_task_response(db, t) for t in page]


@router.post(
    "", response_model=ForecastTaskResponse, status_code=status.HTTP_201_CREATED
)
async def create_forecast_task(
    data: ForecastTaskCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ForecastTaskResponse:
    """Create a new forecast task after verifying workspace and dataset access."""
    _validate_clean_name(data.name)
    await _verify_workspace_access(db, data.workspace_id, user.id)
    await _verify_dataset_access(db, data.dataset_id, user.id)
    task = await forecast_task_service.create_forecast_task(
        db, user_id=user.id, data=data
    )
    return await forecast_task_service.enrich_task_response(db, task)


@router.get("/model-catalog", response_model=ForecastModelCatalogResponse)
async def get_model_catalog(
    forecast_type: ForecastType = Query("electric_demand"),
    _user: User = Depends(get_current_user),
) -> ForecastModelCatalogResponse:
    """Forecast engines and models with parameters and live availability."""
    catalog = await run_in_threadpool(
        forecast_task_service.get_model_catalog, forecast_type
    )
    return ForecastModelCatalogResponse.model_validate(catalog)


@router.get("/{task_id}", response_model=ForecastTaskResponse)
async def get_forecast_task(
    task_id: Annotated[int, Path(ge=1)],
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ForecastTaskResponse:
    """Get a forecast task by ID."""
    task = await forecast_task_service.get_forecast_task(
        db, task_id=task_id, user_id=user.id
    )
    return await forecast_task_service.enrich_task_response(db, task)


@router.patch("/{task_id}", response_model=ForecastTaskResponse)
async def update_forecast_task(
    task_id: Annotated[int, Path(ge=1)],
    data: ForecastTaskUpdate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ForecastTaskResponse:
    """Update a forecast task after verifying workspace and dataset access."""
    _validate_clean_name(data.name)
    await _verify_workspace_access(db, data.workspace_id, user.id)
    await _verify_dataset_access(db, data.dataset_id, user.id)
    task = await forecast_task_service.update_forecast_task(
        db, task_id=task_id, user_id=user.id, data=data
    )
    return await forecast_task_service.enrich_task_response(db, task)


@router.delete("/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_forecast_task(
    task_id: Annotated[int, Path(ge=1)],
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    """Delete a forecast task and its attached schedules."""
    await forecast_task_service.delete_forecast_task(
        db, task_id=task_id, user_id=user.id
    )


@router.post("/{task_id}/historical-data/crawl", response_model=dict[str, Any])
async def crawl_historical_data(
    task_id: Annotated[int, Path(ge=1)],
    req: HistoricalCrawlRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Crawl historical metering data via IoE/NGSI-LD adapter."""
    return await forecast_task_service.crawl_historical_data(
        db, task_id=task_id, user_id=user.id, req=req
    )


@router.post("/{task_id}/profile", response_model=dict[str, Any])
async def profile_forecast_task(
    task_id: Annotated[int, Path(ge=1)],
    req: ProfileRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Calculate and persist the EDA profile for a task."""
    await _verify_dataset_access(db, req.dataset_id, user.id)
    return await forecast_task_service.profile_forecast_task(
        db, task_id=task_id, user_id=user.id, req=req
    )


@router.get("/{task_id}/series", response_model=ForecastSeriesResponse)
async def get_forecast_series(
    task_id: Annotated[int, Path(ge=1)],
    day: date | None = Query(
        None,
        alias="date",
        description="Calendar day (YYYY-MM-DD); defaults to the last day with data",
    ),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ForecastSeriesResponse:
    """Native-resolution target values of the task dataset for one calendar day."""
    series = await forecast_task_service.get_forecast_series(
        db, task_id=task_id, user_id=user.id, day=day
    )
    return ForecastSeriesResponse.model_validate(series)


@router.post("/{task_id}/forecast-data/crawl", response_model=dict[str, Any])
async def crawl_forecast_data(
    task_id: Annotated[int, Path(ge=1)],
    req: ForecastCrawlRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Verify future covariate coverage through forecast horizon."""
    return await forecast_task_service.crawl_forecast_data(
        db, task_id=task_id, user_id=user.id, req=req
    )


@router.post("/{task_id}/run", response_model=dict[str, Any])
async def run_forecast_task(
    task_id: Annotated[int, Path(ge=1)],
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Execute forecast task and create an experiment."""
    exp = await forecast_task_service.run_forecast_task(
        db, task_id=task_id, user_id=user.id
    )
    return {
        "experiment_id": exp.id,
        "status": exp.status.value if hasattr(exp.status, "value") else str(exp.status),
        "name": exp.name,
        "results": exp.results,
    }


@router.get("/{task_id}/runs", response_model=list[ForecastRunSummary])
async def list_forecast_task_runs(
    task_id: Annotated[int, Path(ge=1)],
    skip: int = Query(default=0, ge=0, le=_MAX_SKIP),
    limit: int = Query(default=50, ge=1, le=_MAX_LIMIT),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[ForecastRunSummary]:
    """Every run (experiment) of a forecast task, newest first, with bounded pagination."""
    runs = await forecast_task_service.list_forecast_task_runs(
        db, task_id=task_id, user_id=user.id
    )
    page = runs[skip : skip + limit]
    return [ForecastRunSummary.model_validate(run) for run in page]


@router.put("/{task_id}/schedule", response_model=dict[str, Any])
async def schedule_forecast_task(
    task_id: Annotated[int, Path(ge=1)],
    req: ScheduleRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Save or update recurrence schedule for a forecast task."""
    sched = await forecast_task_service.schedule_forecast_task(
        db, task_id=task_id, user_id=user.id, req=req
    )
    return {
        "schedule_id": sched.id,
        "name": sched.name,
        "enabled": sched.enabled,
        "next_run_at": sched.next_run_at.isoformat() if sched.next_run_at else None,
        "timezone": sched.timezone,
        "interval_seconds": sched.interval_seconds,
    }


@router.delete("/{task_id}/schedule", status_code=status.HTTP_204_NO_CONTENT)
async def delete_forecast_task_schedule(
    task_id: Annotated[int, Path(ge=1)],
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    """Remove schedule from forecast task."""
    await forecast_task_service.delete_forecast_task_schedule(
        db, task_id=task_id, user_id=user.id
    )
