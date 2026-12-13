"""HTTP endpoints for CHP cogeneration, bivalent hybrid HP, stratified TES, and ATES/WKO."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.thermal_systems import (
    AtesSeasonalRequest,
    AtesSeasonalResponse,
    BivalentHybridHpRequest,
    BivalentHybridHpResponse,
    ChpSystemRequest,
    ChpSystemResponse,
    StratifiedTesRequest,
    StratifiedTesResponse,
)
from app.services import thermal_systems_service
from app.services.thermal_systems_service import EnvironmentNotFoundError

router = APIRouter(prefix="/thermal-systems", tags=["thermal-systems"])


@router.post("/chp-system", response_model=ChpSystemResponse)
async def evaluate_chp_system_endpoint(
    payload: ChpSystemRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ChpSystemResponse:
    """Evaluate EU EED CHP cogeneration dispatch and compare dispatch modes."""
    try:
        return await thermal_systems_service.run_chp_system(
            db, payload, user_id=current_user.id
        )
    except EnvironmentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc


@router.post("/bivalent-hybrid-hp", response_model=BivalentHybridHpResponse)
async def evaluate_bivalent_hybrid_hp_endpoint(
    payload: BivalentHybridHpRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BivalentHybridHpResponse:
    """Compare four EN 14825 / NEN 7120 bivalent hybrid heat pump dispatch strategies."""
    try:
        return await thermal_systems_service.run_bivalent_hybrid_hp(
            db, payload, user_id=current_user.id
        )
    except EnvironmentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc


@router.post("/stratified-tes", response_model=StratifiedTesResponse)
async def evaluate_stratified_tes_endpoint(
    payload: StratifiedTesRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> StratifiedTesResponse:
    """Benchmark an N-node stratified TES tank with Legionella cycles against a 1-node tank."""
    try:
        return await thermal_systems_service.run_stratified_tes(
            db, payload, user_id=current_user.id
        )
    except EnvironmentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc


@router.post("/ates-seasonal", response_model=AtesSeasonalResponse)
async def evaluate_ates_seasonal_endpoint(
    payload: AtesSeasonalRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AtesSeasonalResponse:
    """Simulate ATES / Dutch WKO seasonal storage with BRL 6000-21 imbalance compliance."""
    try:
        return await thermal_systems_service.run_ates_seasonal(
            db, payload, user_id=current_user.id
        )
    except EnvironmentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
