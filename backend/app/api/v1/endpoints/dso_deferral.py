"""HTTP endpoints for DSO Substation CapEx Deferral, IEEE 738 DLR, and IEEE 519 Harmonics."""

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
from app.schemas.dso_deferral import (
    DynamicLineRatingRequest,
    DynamicLineRatingResponse,
    PowerQualityHarmonicsRequest,
    PowerQualityHarmonicsResponse,
    SubstationDeferralRequest,
    SubstationDeferralResponse,
)
from app.services import dso_deferral_service
from app.services.dso_deferral_service import DsoDeferralServiceError


def _reject_non_finite_constant(token: str) -> Any:
    """Reject raw non-standard JSON constants (NaN, Infinity, -Infinity)."""
    raise ValueError(f"Non-finite JSON constant '{token}' is not allowed")


class _StrictJsonRoute(APIRoute):
    """Route handler that rejects raw JSON NaN/Infinity tokens with HTTP 422."""

    def get_route_handler(
        self,
    ) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original_route_handler = super().get_route_handler()

        async def strict_json_route_handler(request: Request) -> Response:
            body = await request.body()
            if body:
                try:
                    json.loads(
                        body.decode("utf-8"),
                        parse_constant=_reject_non_finite_constant,
                    )
                except ValueError as exc:
                    return JSONResponse(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        content={"detail": f"Invalid JSON payload: {exc}"},
                    )
            return await original_route_handler(request)

        return strict_json_route_handler


router = APIRouter(
    prefix="/dso-deferral",
    tags=["dso-deferral"],
    route_class=_StrictJsonRoute,
)


@router.post(
    "/substation-deferral",
    response_model=SubstationDeferralResponse,
)
async def analyze_substation_deferral(
    data: SubstationDeferralRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SubstationDeferralResponse:
    """Run IEC 60076-7 thermal load sharing, N-1 contingency, and BESS CapEx deferral."""
    try:
        return await dso_deferral_service.run_substation_deferral(
            db, current_user.id, data
        )
    except DsoDeferralServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.post(
    "/dynamic-line-rating",
    response_model=DynamicLineRatingResponse,
)
async def analyze_dynamic_line_rating(
    data: DynamicLineRatingRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DynamicLineRatingResponse:
    """Run IEEE Std 738 Dynamic Line Rating (DLR) vs Static Line Rating (SLR) corridor study."""
    try:
        return await dso_deferral_service.run_dynamic_line_rating(
            db, current_user.id, data
        )
    except DsoDeferralServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.post(
    "/power-quality-harmonics",
    response_model=PowerQualityHarmonicsResponse,
)
async def analyze_power_quality_harmonics(
    data: PowerQualityHarmonicsRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PowerQualityHarmonicsResponse:
    """Run IEEE 519-2022 harmonics, IEEE C57.110 K-factor derating, and reactive/APF optimization."""
    try:
        return await dso_deferral_service.run_power_quality_harmonics(
            db, current_user.id, data
        )
    except DsoDeferralServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
