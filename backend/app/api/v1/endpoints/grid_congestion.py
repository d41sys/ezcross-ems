"""API endpoints for European grid congestion, ATR85/GOPACS, and hybrid cable pooling."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.core.deps import get_current_user
from app.models import User
from app.schemas.grid_congestion import (
    CablePoolingStudyRequest,
    CablePoolingStudyResponse,
    FeederHostingStudyRequest,
    FeederHostingStudyResponse,
    GopacsAtr85StudyRequest,
    GopacsAtr85StudyResponse,
)
from app.services.grid_congestion_service import (
    GridCongestionService,
    get_grid_congestion_service,
)

router = APIRouter(prefix="/grid-congestion", tags=["grid-congestion"])


@router.post("/feeder-hosting", response_model=FeederHostingStudyResponse)
async def run_feeder_hosting_study(
    payload: FeederHostingStudyRequest,
    service: GridCongestionService = Depends(get_grid_congestion_service),
    current_user: User = Depends(get_current_user),
) -> FeederHostingStudyResponse:
    """Evaluate radial feeder AC power flow, Volt-Var compliance delta, and nodal hosting capacity."""
    return await service.run_feeder_hosting_study(payload, current_user.id)


@router.post("/gopacs-atr85", response_model=GopacsAtr85StudyResponse)
async def run_gopacs_atr85_study(
    payload: GopacsAtr85StudyRequest,
    service: GridCongestionService = Depends(get_grid_congestion_service),
    current_user: User = Depends(get_current_user),
) -> GopacsAtr85StudyResponse:
    """Evaluate multi-MTU GOPACS IDCONS clearing and ATR85/TDTR dynamic operating envelopes."""
    return await service.run_gopacs_atr85_study(payload, current_user.id)


@router.post("/cable-pooling", response_model=CablePoolingStudyResponse)
async def run_cable_pooling_study(
    payload: CablePoolingStudyRequest,
    service: GridCongestionService = Depends(get_grid_congestion_service),
    current_user: User = Depends(get_current_user),
) -> CablePoolingStudyResponse:
    """Simulate PV + Wind + DC/AC-coupled BESS hybrid cable pooling under a shared export cap."""
    return await service.run_cable_pooling_study(payload, current_user.id)
