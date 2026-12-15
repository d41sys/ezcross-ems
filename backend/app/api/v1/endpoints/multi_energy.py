"""Multi-Energy District Thermal, Sector-Coupling & District Heating API endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.multi_energy import (
    DistrictHeatingRequest,
    DistrictHeatingResponse,
    SectorCouplingRequest,
    SectorCouplingResponse,
    ThermalFlexRequest,
    ThermalFlexResponse,
)
from app.services import multi_energy_service

router = APIRouter(prefix="/multi-energy", tags=["multi-energy"])


@router.post("/thermal-flex", response_model=ThermalFlexResponse)
async def evaluate_thermal_flex(
    payload: ThermalFlexRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ThermalFlexResponse:
    """Evaluate ISO 13790 5R1C building thermal dynamics and EN 16798-1 flexibility."""
    return await multi_energy_service.evaluate_thermal_flex(
        db=db,
        request=payload,
        user_id=current_user.id,
    )


@router.post("/sector-coupling", response_model=SectorCouplingResponse)
async def evaluate_sector_coupling(
    payload: SectorCouplingRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SectorCouplingResponse:
    """Evaluate multi-carrier sector-coupling flexibility vs an uncoupled baseline."""
    return await multi_energy_service.evaluate_sector_coupling(
        db=db,
        request=payload,
        user_id=current_user.id,
    )


@router.post("/district-heating", response_model=DistrictHeatingResponse)
async def evaluate_district_heating(
    payload: DistrictHeatingRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DistrictHeatingResponse:
    """Evaluate 4GDH / 5GDHC network hydraulics, EN 13941 losses, and 3GDH baseline delta."""
    return await multi_energy_service.evaluate_district_heating(
        db=db,
        request=payload,
        user_id=current_user.id,
    )
