"""FastAPI endpoints for Maritime, Aviation & Rail Electrified Transport Hubs Studio."""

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
from app.schemas.transport_hubs import (
    AirportEgseRequest,
    AirportEgseResponse,
    PortColdIroningRequest,
    PortColdIroningResponse,
    RailRegenEssRequest,
    RailRegenEssResponse,
)
from app.services import transport_hubs_service
from app.services.transport_hubs_service import EnvironmentNotFoundError


def _reject_non_finite_constant(token: str) -> Any:
    """Reject non-standard JSON tokens (NaN, Infinity, -Infinity) with ValueError."""
    raise ValueError(f"Non-finite JSON constant not allowed: {token}")


class _StrictJsonRoute(APIRoute):
    """Custom route rejecting raw JSON NaN/Infinity with HTTP 422 before FastAPI deserialization."""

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
    prefix="/transport-hubs",
    tags=["transport-hubs"],
    route_class=_StrictJsonRoute,
)


@router.post("/port-cold-ironing", response_model=PortColdIroningResponse)
async def evaluate_port_cold_ironing(
    payload: PortColdIroningRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PortColdIroningResponse:
    """Simulate multi-berth ISO/IEC/IEEE 80005 port cold-ironing OPS microgrid & FuelEU Maritime compliance."""
    try:
        return await transport_hubs_service.run_port_cold_ironing(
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


@router.post("/airport-egse", response_model=AirportEgseResponse)
async def evaluate_airport_egse(
    payload: AirportEgseRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AirportEgseResponse:
    """Simulate airport eGSE, electric aircraft turnaround, PV & BESS microgrid dispatch."""
    try:
        return await transport_hubs_service.run_airport_egse(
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


@router.post("/rail-regen-ess", response_model=RailRegenEssResponse)
async def evaluate_rail_regen_ess(
    payload: RailRegenEssRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> RailRegenEssResponse:
    """Simulate EN 50163 rail/metro regenerative braking capture, wayside ESS, and peak shaving."""
    try:
        return await transport_hubs_service.run_rail_regen_ess(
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
