"""Baseline-delta KPI comparison and committed-schedule imbalance endpoints.

Routes
------
POST   /kpi/baseline-delta       200  compare baseline vs candidate simulation runs
POST   /kpi/schedule-imbalance   200  compute schedule deviation & BRP settlement
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.baseline_delta import (
    BaselineDeltaRequest,
    BaselineDeltaResponse,
    ScheduleImbalanceRequest,
    ScheduleImbalanceResponse,
)
from app.services.baseline_delta_service import (
    BaselineDeltaNotFoundError,
    BaselineDeltaValidationError,
    compute_run_baseline_delta,
    evaluate_schedule_imbalance,
)

router = APIRouter(tags=["kpi"])


@router.post(
    "/kpi/baseline-delta",
    response_model=BaselineDeltaResponse,
    status_code=status.HTTP_200_OK,
)
async def baseline_delta_endpoint(
    payload: BaselineDeltaRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BaselineDeltaResponse:
    """Compare two owned completed simulations and compute baseline-delta & imbalance KPIs."""
    try:
        return await compute_run_baseline_delta(
            db,
            user=current_user,
            candidate_simulation_id=payload.candidate_simulation_id,
            baseline_simulation_id=payload.baseline_simulation_id,
            committed_schedule_kw=payload.committed_schedule_kw,
            imbalance_short_price_eur_mwh=payload.imbalance_short_price_eur_mwh,
            imbalance_long_price_eur_mwh=payload.imbalance_long_price_eur_mwh,
            timestep_minutes=payload.timestep_minutes,
        )
    except BaselineDeltaNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except BaselineDeltaValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


@router.post(
    "/kpi/schedule-imbalance",
    response_model=ScheduleImbalanceResponse,
    status_code=status.HTTP_200_OK,
)
async def schedule_imbalance_endpoint(
    payload: ScheduleImbalanceRequest,
    current_user: User = Depends(get_current_user),
) -> ScheduleImbalanceResponse:
    """Compute per-interval schedule deviation, imbalance volume, and BRP settlement."""
    _ = current_user
    try:
        return evaluate_schedule_imbalance(payload)
    except BaselineDeltaValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
