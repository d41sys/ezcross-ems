"""Wasserstein DRO dispatch HTTP endpoints wrapping ``dro_dispatch_service``."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.dro_dispatch import (
    DroDispatchSolveRequest,
    DroDispatchSolveResponse,
    DroRadiusFrontierRequest,
    DroRadiusFrontierResponse,
)
from app.services import dro_dispatch_service
from app.services.dro_dispatch_service import DroDispatchServiceError

router = APIRouter(prefix="/dro-dispatch", tags=["dro-dispatch"])


@router.post(
    "/solve",
    response_model=DroDispatchSolveResponse,
    status_code=status.HTTP_200_OK,
)
async def solve_dro_dispatch_endpoint(
    request: DroDispatchSolveRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DroDispatchSolveResponse:
    """Solve Type-1 Wasserstein DRO dispatch with P50 & SAA baselines and OOS shift stress."""
    try:
        return await dro_dispatch_service.solve_dro_dispatch(db, current_user, request)
    except DroDispatchServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.post(
    "/radius-frontier",
    response_model=DroRadiusFrontierResponse,
    status_code=status.HTTP_200_OK,
)
async def dro_radius_frontier_endpoint(
    request: DroRadiusFrontierRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DroRadiusFrontierResponse:
    """Sweep Wasserstein ambiguity radii to map worst-case cost vs OOS CVaR95."""
    try:
        return await dro_dispatch_service.solve_dro_radius_frontier(
            db, current_user, request
        )
    except DroDispatchServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
