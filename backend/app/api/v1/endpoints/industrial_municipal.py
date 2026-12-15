"""FastAPI endpoints for Industrial Process Decarbonization & Municipal Flex Studio."""

from __future__ import annotations

import json
from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.industrial_municipal import (
    FuelSwitchingEtsRequest,
    FuelSwitchingEtsResponse,
    SteamAirFlexRequest,
    SteamAirFlexResponse,
    UrbanPublicFlexRequest,
    UrbanPublicFlexResponse,
    WaterPumpingRequest,
    WaterPumpingResponse,
)
from app.services import industrial_municipal_service
from app.services.industrial_municipal_service import EnvironmentNotFoundError


def _reject_non_finite_constant(token: str) -> Any:
    """Reject non-standard JSON tokens (NaN, Infinity, -Infinity) with ValueError."""
    raise ValueError(f"Non-finite JSON constant not allowed: {token}")


class _StrictJsonRoute(APIRoute):
    """Custom route rejecting raw JSON NaN/Infinity with HTTP 422 before FastAPI serialization."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original_handler = super().get_route_handler()

        async def strict_handler(request: Request) -> Response:
            body = await request.body()
            if body:
                try:
                    json.loads(body, parse_constant=_reject_non_finite_constant)
                except (ValueError, UnicodeDecodeError) as exc:
                    return JSONResponse(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        content={
                            "detail": [
                                {
                                    "type": "json_invalid",
                                    "loc": ["body"],
                                    "msg": str(exc),
                                }
                            ]
                        },
                    )
            return await original_handler(request)

        return strict_handler


router = APIRouter(
    prefix="/industrial-municipal",
    tags=["industrial-municipal"],
    route_class=_StrictJsonRoute,
)


@router.post("/fuel-switching-ets", response_model=FuelSwitchingEtsResponse)
async def evaluate_fuel_switching_ets(
    payload: FuelSwitchingEtsRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> FuelSwitchingEtsResponse:
    """Co-optimize industrial process-heat fuel switching under EU ETS & CBAM."""
    try:
        return await industrial_municipal_service.run_fuel_switching_ets(
            db, current_user.id, payload
        )
    except EnvironmentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except (ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc


@router.post("/steam-air-flex", response_model=SteamAirFlexResponse)
async def evaluate_steam_air_flex(
    payload: SteamAirFlexRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SteamAirFlexResponse:
    """Optimize compressed-air receiver tank and Ruths steam accumulator flexibility."""
    try:
        return await industrial_municipal_service.run_steam_air_flex(
            db, current_user.id, payload
        )
    except EnvironmentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except (ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc


@router.post("/water-pumping", response_model=WaterPumpingResponse)
async def evaluate_water_pumping(
    payload: WaterPumpingRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> WaterPumpingResponse:
    """Simulate municipal water/WWTP pumping, elevated reservoir & biogas CHP flexibility."""
    try:
        return await industrial_municipal_service.run_water_pumping(
            db, current_user.id, payload
        )
    except EnvironmentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except (ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc


@router.post("/urban-public-flex", response_model=UrbanPublicFlexResponse)
async def evaluate_urban_public_flex(
    payload: UrbanPublicFlexRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> UrbanPublicFlexResponse:
    """Co-optimize EN 13201 adaptive street lighting and battery-swap cabinets on a municipal feeder."""
    try:
        return await industrial_municipal_service.run_urban_public_flex(
            db, current_user.id, payload
        )
    except EnvironmentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except (ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
