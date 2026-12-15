"""P2X green hydrogen value chain, ISO 6976 gas blending, and SAE J2601 HRS endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.p2x_hydrogen import (
    HydrogenRefuelingStationRequest,
    HydrogenRefuelingStationResponse,
    HydrogenValueChainRequest,
    HydrogenValueChainResponse,
    PowerToGasBlendingRequest,
    PowerToGasBlendingResponse,
)
from app.services.p2x_hydrogen_service import (
    EnvironmentNotFoundError,
    P2xHydrogenService,
    get_p2x_hydrogen_service,
)

router = APIRouter(prefix="/p2x-hydrogen", tags=["p2x-hydrogen"])


@router.post(
    "/value-chain",
    response_model=HydrogenValueChainResponse,
)
async def run_hydrogen_value_chain(
    payload: HydrogenValueChainRequest,
    service: P2xHydrogenService = Depends(get_p2x_hydrogen_service),
    current_user: User = Depends(get_current_user),
) -> HydrogenValueChainResponse:
    """Evaluate green hydrogen electrolyser, storage, EU RFNBO compliance, and LCOH."""
    try:
        return await service.evaluate_value_chain(payload, user_id=current_user.id)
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
    "/gas-blending",
    response_model=PowerToGasBlendingResponse,
)
async def run_power_to_gas_blending(
    payload: PowerToGasBlendingRequest,
    service: P2xHydrogenService = Depends(get_p2x_hydrogen_service),
    current_user: User = Depends(get_current_user),
) -> PowerToGasBlendingResponse:
    """Evaluate ISO 6976 H2 gas blending, Sabatier methanation, and pipeline linepack."""
    try:
        return await service.evaluate_gas_blending(payload, user_id=current_user.id)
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
    "/refueling-station",
    response_model=HydrogenRefuelingStationResponse,
)
async def run_hydrogen_refueling_station(
    payload: HydrogenRefuelingStationRequest,
    service: P2xHydrogenService = Depends(get_p2x_hydrogen_service),
    current_user: User = Depends(get_current_user),
) -> HydrogenRefuelingStationResponse:
    """Evaluate SAE J2601 H35/H70 refueling station dispatch, cascade, and AFIR Art. 6."""
    try:
        return await service.evaluate_refueling_station(
            payload, user_id=current_user.id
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
