"""EV fleet depot smart-charging (V1G/V2G) and AFIR BESS booster sizing endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.ev_depot import (
    AfirBoosterSizingRequest,
    AfirBoosterSizingResponse,
    EvDepotSimulationRequest,
    EvDepotSimulationResponse,
)
from app.services import ev_depot_service
from app.services.ev_depot_service import EvDepotServiceError

router = APIRouter(prefix="/ev-depot", tags=["ev-depot"])


@router.post("/simulate", response_model=EvDepotSimulationResponse)
async def simulate_ev_depot(
    payload: EvDepotSimulationRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> EvDepotSimulationResponse:
    """Simulate uncontrolled baseline vs smart V1G/V2G EV fleet depot scheduling."""
    try:
        return await ev_depot_service.simulate_ev_depot(
            db, payload, user_id=current_user.id
        )
    except EvDepotServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.post("/afir-booster-sizing", response_model=AfirBoosterSizingResponse)
async def size_afir_booster(
    payload: AfirBoosterSizingRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AfirBoosterSizingResponse:
    """Assess EU AFIR (2023/1804) hub compliance and size co-located BESS booster."""
    try:
        return await ev_depot_service.size_afir_booster(
            db, payload, user_id=current_user.id
        )
    except EvDepotServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
