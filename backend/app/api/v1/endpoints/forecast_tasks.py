"""API endpoints for the Forecast Workbench."""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, Query, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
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


@router.get("", response_model=list[ForecastTaskResponse])
async def list_forecast_tasks(
    workspace_id: int | None = Query(None),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[ForecastTaskResponse]:
    """List forecast tasks for current user."""
    tasks = await forecast_task_service.list_forecast_tasks(
        db, user_id=user.id, workspace_id=workspace_id
    )
    return [await forecast_task_service.enrich_task_response(db, t) for t in tasks]


@router.post(
    "", response_model=ForecastTaskResponse, status_code=status.HTTP_201_CREATED
)
async def create_forecast_task(
    data: ForecastTaskCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ForecastTaskResponse:
    """Create a new forecast task."""
    task = await forecast_task_service.create_forecast_task(
        db, user_id=user.id, data=data
    )
    return await forecast_task_service.enrich_task_response(db, task)


@router.get("/model-catalog", response_model=ForecastModelCatalogResponse)
async def get_model_catalog(
    forecast_type: ForecastType = Query("electric_demand"),
    user: User = Depends(get_current_user),
) -> ForecastModelCatalogResponse:
    """Forecast engines and models with parameters and live availability."""
    catalog = await run_in_threadpool(
        forecast_task_service.get_model_catalog, forecast_type
    )
    return ForecastModelCatalogResponse.model_validate(catalog)


@router.get("/{task_id}", response_model=ForecastTaskResponse)
async def get_forecast_task(
    task_id: int,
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
    task_id: int,
    data: ForecastTaskUpdate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ForecastTaskResponse:
    """Update a forecast task."""
    task = await forecast_task_service.update_forecast_task(
        db, task_id=task_id, user_id=user.id, data=data
    )
    return await forecast_task_service.enrich_task_response(db, task)


@router.delete("/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_forecast_task(
    task_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    """Delete a forecast task and its attached schedules."""
    await forecast_task_service.delete_forecast_task(
        db, task_id=task_id, user_id=user.id
    )


@router.post("/{task_id}/historical-data/crawl", response_model=dict[str, Any])
async def crawl_historical_data(
    task_id: int,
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
    task_id: int,
    req: ProfileRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Calculate and persist the EDA profile for a task."""
    return await forecast_task_service.profile_forecast_task(
        db, task_id=task_id, user_id=user.id, req=req
    )


@router.get("/{task_id}/series", response_model=ForecastSeriesResponse)
async def get_forecast_series(
    task_id: int,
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
    task_id: int,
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
    task_id: int,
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
    task_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[ForecastRunSummary]:
    """Every run (experiment) of a forecast task, newest first."""
    runs = await forecast_task_service.list_forecast_task_runs(
        db, task_id=task_id, user_id=user.id
    )
    return [ForecastRunSummary.model_validate(run) for run in runs]


@router.put("/{task_id}/schedule", response_model=dict[str, Any])
async def schedule_forecast_task(
    task_id: int,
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
    task_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    """Remove schedule from forecast task."""
    await forecast_task_service.delete_forecast_task_schedule(
        db, task_id=task_id, user_id=user.id
    )
