"""API endpoints for Agrivoltaics, BIPV Smart Glazing, and SWRO Desalination DR."""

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
from app.schemas.agri_bipv_desalination import (
    AgrivoltaicsRequest,
    AgrivoltaicsResponse,
    BipvSmartGlazingRequest,
    BipvSmartGlazingResponse,
    SwroDesalinationRequest,
    SwroDesalinationResponse,
)
from app.services import agri_bipv_desalination_service
from app.services.agri_bipv_desalination_service import (
    AgriBipvDesalinationNotFoundError,
    AgriBipvDesalinationValidationError,
)


def _reject_non_finite_constant(constant: str) -> Any:
    raise ValueError(f"Non-finite JSON constant {constant!r} is not allowed")


class _StrictJsonRoute(APIRoute):
    """Reject raw non-finite JSON literals (NaN, Infinity, -Infinity) with HTTP 422."""

    def get_route_handler(
        self,
    ) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original_handler = super().get_route_handler()

        async def strict_handler(request: Request) -> Response:
            body = await request.body()
            if body:
                try:
                    json.loads(
                        body.decode("utf-8"),
                        parse_constant=_reject_non_finite_constant,
                    )
                except ValueError as exc:
                    if "Non-finite JSON constant" in str(exc):
                        return JSONResponse(
                            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            content={"detail": str(exc)},
                        )
            return await original_handler(request)

        return strict_handler


router = APIRouter(
    prefix="/agri-bipv-desalination",
    tags=["agri-bipv-desalination"],
    route_class=_StrictJsonRoute,
)


@router.post("/agrivoltaics", response_model=AgrivoltaicsResponse)
async def evaluate_agrivoltaics(
    payload: AgrivoltaicsRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AgrivoltaicsResponse:
    """Co-optimize bifacial agrivoltaic tracker tilt for dual PV and crop harvest."""
    try:
        return await agri_bipv_desalination_service.run_agrivoltaics_co_optimization(
            db, current_user.id, payload
        )
    except AgriBipvDesalinationNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except AgriBipvDesalinationValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc


@router.post("/bipv-smart-glazing", response_model=BipvSmartGlazingResponse)
async def evaluate_bipv_smart_glazing(
    payload: BipvSmartGlazingRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BipvSmartGlazingResponse:
    """Co-simulate vertical BIPV facades, electrochromic glazing tint, and HVAC load."""
    try:
        return await agri_bipv_desalination_service.run_bipv_smart_glazing(
            db, current_user.id, payload
        )
    except AgriBipvDesalinationNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except AgriBipvDesalinationValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc


@router.post("/swro-desalination", response_model=SwroDesalinationResponse)
async def evaluate_swro_desalination(
    payload: SwroDesalinationRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SwroDesalinationResponse:
    """Optimize SWRO desalination demand response dispatch, PX-ERD physics, and LCOW."""
    try:
        return await agri_bipv_desalination_service.run_swro_desalination(
            db, current_user.id, payload
        )
    except AgriBipvDesalinationNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except AgriBipvDesalinationValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
