"""HTTP endpoints for the Grid Code & VVO workbench.

Thin router delegating all business logic, DB hydration, and calculation
execution to ``app.services.grid_code_vvo_service``.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.grid_code_vvo import (
    GridCodeComplianceRequest,
    GridCodeComplianceResponse,
    OltcVvoRequest,
    OltcVvoResponse,
    ThreePhaseUnbalancedRequest,
    ThreePhaseUnbalancedResponse,
)
from app.services import grid_code_vvo_service
from app.services.grid_code_vvo_service import GridCodeVvoServiceError

router = APIRouter(prefix="/grid-code-vvo", tags=["grid-code-vvo"])


@router.post("/three-phase-unbalanced", response_model=ThreePhaseUnbalancedResponse)
async def run_three_phase_unbalanced_pf(
    data: ThreePhaseUnbalancedRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ThreePhaseUnbalancedResponse:
    """Run 3-phase unbalanced 4-wire LV power flow & active phase-balancing dispatch."""
    try:
        return await grid_code_vvo_service.run_three_phase_unbalanced(db, user.id, data)
    except GridCodeVvoServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.post("/oltc-vvo", response_model=OltcVvoResponse)
async def run_oltc_vvo(
    data: OltcVvoRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> OltcVvoResponse:
    """Optimize discrete OLTC tap schedules coupled with IEEE 1547 Volt-Var control."""
    try:
        return await grid_code_vvo_service.run_oltc_vvo(db, user.id, data)
    except GridCodeVvoServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.post("/grid-code-compliance", response_model=GridCodeComplianceResponse)
async def run_grid_code_compliance(
    data: GridCodeComplianceRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> GridCodeComplianceResponse:
    """Evaluate EN 50549-1, EU 2016/631 LFSM droop, EN 50160, and IEC 60076-7 compliance."""
    try:
        return await grid_code_vvo_service.run_grid_code_compliance(db, user.id, data)
    except GridCodeVvoServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
