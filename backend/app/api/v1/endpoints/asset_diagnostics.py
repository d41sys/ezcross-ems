"""Asset Diagnostics & Commissioning HTTP endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Path
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.asset_diagnostics import (
    BessThermalRequest,
    BessThermalResponse,
    PvIec61724Request,
    PvIec61724Response,
    SecondLifeRacksRequest,
    SecondLifeRacksResponse,
    SiteValidationResponse,
)
from app.services import asset_diagnostics_service
from app.services.asset_diagnostics_service import AssetDiagnosticsError

router = APIRouter(prefix="/asset-diagnostics", tags=["asset-diagnostics"])


@router.post("/second-life-racks", response_model=SecondLifeRacksResponse)
async def analyze_second_life_racks_endpoint(
    payload: SecondLifeRacksRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SecondLifeRacksResponse:
    """Synthesize matched second-life BESS racks, optimal dispatch, KKT sharing, and economics."""
    try:
        return await asset_diagnostics_service.run_second_life_bess_racks(
            db, payload, user_id=current_user.id
        )
    except AssetDiagnosticsError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.post("/bess-thermal", response_model=BessThermalResponse)
async def analyze_bess_thermal_endpoint(
    payload: BessThermalRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BessThermalResponse:
    """Compare fixed-setpoint BESS TMS vs Arrhenius-aware pre-cooling and static setpoint Pareto."""
    try:
        return await asset_diagnostics_service.run_bess_thermal_diagnostics(
            db, payload, user_id=current_user.id
        )
    except AssetDiagnosticsError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.post("/pv-iec61724", response_model=PvIec61724Response)
async def analyze_pv_iec61724_endpoint(
    payload: PvIec61724Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PvIec61724Response:
    """Evaluate PV Faiman cell temperature, IEC 61724-1 PR, inverter clipping, and fault diagnosis."""
    try:
        return await asset_diagnostics_service.run_pv_iec61724_diagnostics(
            db, payload, user_id=current_user.id
        )
    except AssetDiagnosticsError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.get(
    "/site-validation/{environment_id}",
    response_model=SiteValidationResponse,
)
async def validate_site_commissioning_endpoint(
    environment_id: int = Path(..., ge=1),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SiteValidationResponse:
    """Validate an owned DB Environment's buildings, assets, and export limits before simulation."""
    try:
        return await asset_diagnostics_service.validate_environment_site(
            db, environment_id=environment_id, user_id=current_user.id
        )
    except AssetDiagnosticsError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
