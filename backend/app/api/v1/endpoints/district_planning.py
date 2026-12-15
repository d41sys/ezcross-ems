"""District Planning HTTP API endpoints.

Thin FastAPI adapter — all business logic, DB hydration, ownership checks, and
pure calculation orchestration live in ``DistrictPlanningService``.
"""

from __future__ import annotations

from typing import NoReturn

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.district_planning import (
    LecEnergySharingStudyRequest,
    LecEnergySharingStudyResponse,
    MicrogridResilienceStudyRequest,
    MicrogridResilienceStudyResponse,
    ProjectFinanceStudyRequest,
    ProjectFinanceStudyResponse,
)
from app.services.district_planning_service import (
    DistrictPlanningError,
    DistrictPlanningNotFoundError,
    DistrictPlanningService,
    DistrictPlanningValidationError,
)

router = APIRouter(prefix="/district-planning", tags=["district-planning"])


def _get_service() -> DistrictPlanningService:
    return DistrictPlanningService()


def _raise_http_error(exc: DistrictPlanningError) -> NoReturn:
    if isinstance(exc, DistrictPlanningNotFoundError):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    if isinstance(exc, DistrictPlanningValidationError):
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="District planning evaluation failed",
    ) from exc


@router.post(
    "/project-finance",
    response_model=ProjectFinanceStudyResponse,
    status_code=status.HTTP_200_OK,
)
async def evaluate_project_finance_endpoint(
    request: ProjectFinanceStudyRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: DistrictPlanningService = Depends(_get_service),
) -> ProjectFinanceStudyResponse:
    """Evaluate district project finance bankability with explicit baseline delta."""
    try:
        return await service.evaluate_project_finance_study(
            db, user_id=current_user.id, request=request
        )
    except DistrictPlanningError as exc:
        _raise_http_error(exc)


@router.post(
    "/microgrid-resilience",
    response_model=MicrogridResilienceStudyResponse,
    status_code=status.HTTP_200_OK,
)
async def evaluate_microgrid_resilience_endpoint(
    request: MicrogridResilienceStudyRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: DistrictPlanningService = Depends(_get_service),
) -> MicrogridResilienceStudyResponse:
    """Evaluate IEEE 1547 / EN 50549 islanding resilience, sweep, and N-0/N-1 reserve."""
    try:
        return await service.evaluate_microgrid_resilience_study(
            db, user_id=current_user.id, request=request
        )
    except DistrictPlanningError as exc:
        _raise_http_error(exc)


@router.post(
    "/lec-energy-sharing",
    response_model=LecEnergySharingStudyResponse,
    status_code=status.HTTP_200_OK,
)
async def evaluate_lec_energy_sharing_endpoint(
    request: LecEnergySharingStudyRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: DistrictPlanningService = Depends(_get_service),
) -> LecEnergySharingStudyResponse:
    """Evaluate EU RED II / EMD 2024/1711 LEC energy-sharing allocation and Shapley fairness."""
    try:
        return await service.evaluate_lec_energy_sharing_study(
            db, user_id=current_user.id, request=request
        )
    except DistrictPlanningError as exc:
        _raise_http_error(exc)
