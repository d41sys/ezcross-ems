"""API endpoints for Network-Aware LinDistFlow ADMM & TSO-DSO P-Q FOR."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.network_flex import (
    NetworkAdmmOpfRequest,
    NetworkAdmmOpfResponse,
    PqFeasibleOperatingRegionRequest,
    PqFeasibleOperatingRegionResponse,
)
from app.services.network_admm_service import (
    EnvironmentNotFoundError,
    run_network_aware_admm_opf,
    run_pq_feasible_operating_region,
)

router = APIRouter(prefix="/network-flex", tags=["network-flex"])


@router.post(
    "/admm-opf",
    response_model=NetworkAdmmOpfResponse,
    status_code=status.HTTP_200_OK,
)
async def solve_network_aware_admm_endpoint(
    payload: NetworkAdmmOpfRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> NetworkAdmmOpfResponse:
    """Solve privacy-preserving LinDistFlow ADMM LEC coordination vs copper-plate."""
    try:
        return await run_network_aware_admm_opf(
            db, user_id=current_user.id, request=payload
        )
    except EnvironmentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc


@router.post(
    "/pq-for",
    response_model=PqFeasibleOperatingRegionResponse,
    status_code=status.HTTP_200_OK,
)
async def compute_pq_for_endpoint(
    payload: PqFeasibleOperatingRegionRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PqFeasibleOperatingRegionResponse:
    """Compute Copper-Plate vs Network-Aware LinDistFlow TSO-DSO P-Q FOR."""
    try:
        return await run_pq_feasible_operating_region(
            db, user_id=current_user.id, request=payload
        )
    except EnvironmentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
