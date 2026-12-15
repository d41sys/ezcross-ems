"""EU Regulatory Readiness & 24/7 Clean-Energy Compliance Studio API endpoints."""

from __future__ import annotations

import json
from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.clean_energy_compliance import (
    EpbdSriRequest,
    EpbdSriResponse,
    HourlyGooRequest,
    HourlyGooResponse,
    PpaHedgeRequest,
    PpaHedgeResponse,
    SriCatalogueResponse,
    SriMethodLiteral,
)
from app.services import clean_energy_compliance_service
from app.services.clean_energy_compliance_service import CleanEnergyComplianceError


def _reject_non_finite_json_constant(token: str) -> Any:
    raise ValueError(f"Non-finite JSON token {token!r} is not allowed")


class _StrictJsonRoute(APIRoute):
    """Reject non-standard JSON NaN/Infinity tokens cleanly with HTTP 422."""

    def get_route_handler(
        self,
    ) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original_handler = super().get_route_handler()

        async def strict_handler(request: Request) -> Response:
            content_type = request.headers.get("content-type", "")
            if "json" in content_type.lower():
                raw_body = await request.body()
                if raw_body:
                    try:
                        json.loads(
                            raw_body,
                            parse_constant=_reject_non_finite_json_constant,
                        )
                    except (ValueError, UnicodeDecodeError) as exc:
                        return JSONResponse(
                            status_code=422,
                            content={"detail": str(exc)},
                        )
            return await original_handler(request)

        return strict_handler


router = APIRouter(
    prefix="/clean-energy-compliance",
    tags=["clean-energy-compliance"],
    route_class=_StrictJsonRoute,
)


@router.get("/sri-catalogue", response_model=SriCatalogueResponse)
async def get_sri_catalogue(
    method: SriMethodLiteral = Query(default="A"),
    _current_user: User = Depends(get_current_user),
) -> SriCatalogueResponse:
    """Return the EU Delegated Regulation 2020/2155 SRI service catalogue."""
    try:
        return await clean_energy_compliance_service.get_sri_catalogue(method=method)
    except CleanEnergyComplianceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.post("/epbd-sri", response_model=EpbdSriResponse)
async def evaluate_epbd_sri(
    payload: EpbdSriRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> EpbdSriResponse:
    """Evaluate EPBD 2024/1275 compliance, EU SRI score, and budget-optimal retrofits."""
    try:
        return await clean_energy_compliance_service.evaluate_epbd_sri(
            db=db,
            user_id=current_user.id,
            request=payload,
        )
    except CleanEnergyComplianceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.post("/hourly-goo", response_model=HourlyGooResponse)
async def evaluate_hourly_goo(
    payload: HourlyGooRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> HourlyGooResponse:
    """Evaluate 24/7 hourly CFE & EU RFNBO GoO matching with storage shifting."""
    try:
        return await clean_energy_compliance_service.evaluate_hourly_goo(
            db=db,
            user_id=current_user.id,
            request=payload,
        )
    except CleanEnergyComplianceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.post("/ppa-hedge", response_model=PpaHedgeResponse)
async def evaluate_ppa_hedge(
    payload: PpaHedgeRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PpaHedgeResponse:
    """Evaluate EFET PPA / EU EMD Two-Way CfD hedge risk and renewable capture metrics."""
    try:
        return await clean_energy_compliance_service.evaluate_ppa_hedge(
            db=db,
            user_id=current_user.id,
            request=payload,
        )
    except CleanEnergyComplianceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
