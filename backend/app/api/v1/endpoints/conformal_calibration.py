"""API endpoints for online conformal calibration, probabilistic UQ, and reconciliation."""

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
from app.schemas.conformal_calibration import (
    HierarchicalReconciliationRequest,
    HierarchicalReconciliationResponse,
    LoadPvAciRequest,
    LoadPvAciResponse,
    RegimeShiftBacktestRequest,
    RegimeShiftBacktestResponse,
)
from app.services import conformal_calibration_service
from app.services.conformal_calibration_service import ConformalCalibrationError


def _reject_non_finite_constant(token: str) -> Any:
    raise ValueError(f"Non-finite JSON constant is not allowed: {token}")


class _StrictJsonRoute(APIRoute):
    """Reject raw unquoted JSON NaN/Infinity/-Infinity with HTTP 422 before parsing."""

    def get_route_handler(
        self,
    ) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original_handler = super().get_route_handler()

        async def strict_handler(request: Request) -> Response:
            content_type = (request.headers.get("content-type") or "").lower()
            if "application/json" in content_type or content_type == "":
                body = await request.body()
                if body:
                    try:
                        json.loads(
                            body.decode("utf-8"),
                            parse_constant=_reject_non_finite_constant,
                        )
                    except UnicodeDecodeError:
                        return JSONResponse(
                            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            content={"detail": "Request body must be valid UTF-8 JSON"},
                        )
                    except ValueError as exc:
                        detail = (
                            "Non-finite JSON constant (NaN/Infinity) is not allowed"
                            if "Non-finite" in str(exc)
                            else f"Invalid JSON payload: {exc}"
                        )
                        return JSONResponse(
                            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            content={"detail": detail},
                        )
            return await original_handler(request)

        return strict_handler


router = APIRouter(
    prefix="/conformal-calibration",
    tags=["conformal-calibration"],
    route_class=_StrictJsonRoute,
)


@router.post(
    "/load-pv-aci",
    response_model=LoadPvAciResponse,
    status_code=status.HTTP_200_OK,
)
async def calibrate_load_pv_aci(
    request: LoadPvAciRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Run static split-conformal vs online ACI vs drift-coupled ACI calibration."""
    try:
        return await conformal_calibration_service.run_load_pv_aci(
            db,
            user_id=current_user.id,
            request=request,
        )
    except ConformalCalibrationError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=str(exc),
        ) from exc


@router.post(
    "/regime-shift-backtest",
    response_model=RegimeShiftBacktestResponse,
    status_code=status.HTTP_200_OK,
)
async def run_regime_shift_backtest(
    request: RegimeShiftBacktestRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Run deterministic variance/bias regime-shift stress backtest."""
    try:
        return await conformal_calibration_service.run_regime_shift_backtest(
            db,
            user_id=current_user.id,
            request=request,
        )
    except ConformalCalibrationError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=str(exc),
        ) from exc


@router.post(
    "/hierarchical-reconciliation",
    response_model=HierarchicalReconciliationResponse,
    status_code=status.HTTP_200_OK,
)
async def reconcile_hierarchical(
    request: HierarchicalReconciliationRequest,
    _current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Run coherent hierarchical forecast reconciliation (MinT/WLS/OLS/BU/TD)."""
    try:
        return conformal_calibration_service.run_hierarchical_reconciliation(
            request=request,
        )
    except ConformalCalibrationError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=str(exc),
        ) from exc
