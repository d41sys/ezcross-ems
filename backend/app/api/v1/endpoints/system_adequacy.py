"""REST API endpoints for the System Adequacy Studio.

Exposes four authenticated planning and pre-study verification endpoints under
``/api/v1/system-adequacy/*`` with strict RFC-8259 JSON non-finite rejection
(HTTP 422 on raw ``NaN`` / ``Infinity`` / ``-Infinity``).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Coroutine
from typing import Any, NoReturn

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.system_adequacy import (
    ElccSynergyRequest,
    ElccSynergyResponse,
    LdesDunkelflauteRequest,
    LdesDunkelflauteResponse,
    TelemetryIntegrityRequest,
    TelemetryIntegrityResponse,
    WindIec61400Request,
    WindIec61400Response,
)
from app.services import system_adequacy_service
from app.services.system_adequacy_service import SystemAdequacyServiceError


class _NonFiniteJsonConstantError(ValueError):
    """Raised when a raw JSON payload contains NaN, Infinity, or -Infinity."""


def _reject_non_finite(token: str) -> NoReturn:
    raise _NonFiniteJsonConstantError(
        f"Non-finite JSON constant {token!r} is not allowed"
    )


class _StrictJsonRoute(APIRoute):
    """APIRoute subclass rejecting non-finite raw JSON constants with HTTP 422."""

    def get_route_handler(
        self,
    ) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original_handler = super().get_route_handler()

        async def strict_handler(request: Request) -> Response:
            content_type = request.headers.get("content-type", "").lower()
            if "application/json" in content_type or content_type.endswith("+json"):
                body = await request.body()
                if body:
                    try:
                        json.loads(
                            body.decode("utf-8"),
                            parse_constant=_reject_non_finite,
                        )
                    except _NonFiniteJsonConstantError:
                        return JSONResponse(
                            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            content={
                                "detail": (
                                    "Non-finite JSON constant (NaN/Infinity) "
                                    "is not allowed"
                                )
                            },
                        )
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        pass
            return await original_handler(request)

        return strict_handler


router = APIRouter(
    prefix="/system-adequacy",
    tags=["system-adequacy"],
    route_class=_StrictJsonRoute,
)


@router.post(
    "/elcc-synergy",
    response_model=ElccSynergyResponse,
    status_code=status.HTTP_200_OK,
)
async def compute_elcc_synergy(
    request: ElccSynergyRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ElccSynergyResponse:
    """Compute ENTSO-E ERAA adequacy KPIs and PV/Wind/BESS portfolio ELCC synergy."""
    try:
        return await system_adequacy_service.run_elcc_synergy(
            db,
            user_id=current_user.id,
            request=request,
        )
    except SystemAdequacyServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post(
    "/ldes-dunkelflaute",
    response_model=LdesDunkelflauteResponse,
    status_code=status.HTTP_200_OK,
)
async def compute_ldes_dunkelflaute(
    request: LdesDunkelflauteRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> LdesDunkelflauteResponse:
    """Run exact multi-week Dunkelflaute LDES dispatch with 4h BESS benchmark."""
    try:
        return await system_adequacy_service.run_ldes_dunkelflaute(
            db,
            user_id=current_user.id,
            request=request,
        )
    except SystemAdequacyServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post(
    "/wind-iec61400",
    response_model=WindIec61400Response,
    status_code=status.HTTP_200_OK,
)
async def compute_wind_iec61400(
    request: WindIec61400Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> WindIec61400Response:
    """Run IEC 61400 wind farm yield, Jensen wake, curtailment, and Betz audit."""
    try:
        return await system_adequacy_service.run_wind_iec61400(
            db,
            user_id=current_user.id,
            request=request,
        )
    except SystemAdequacyServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post(
    "/telemetry-integrity",
    response_model=TelemetryIntegrityResponse,
    status_code=status.HTTP_200_OK,
)
async def compute_telemetry_integrity(
    request: TelemetryIntegrityRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> TelemetryIntegrityResponse:
    """Run pre-study IEC 62351 / ISO 15118-20 DER telemetry integrity audit."""
    try:
        return await system_adequacy_service.run_telemetry_integrity(
            db,
            user_id=current_user.id,
            request=request,
        )
    except SystemAdequacyServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
