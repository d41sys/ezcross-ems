"""HTTP endpoints for stochastic CVaR dispatch, grid-forming BESS, and FBMC coupling."""

from __future__ import annotations

import json
from collections.abc import Callable, Coroutine
from typing import Any, NoReturn

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.stochastic_stability import (
    FbmcZonalRequest,
    FbmcZonalResponse,
    GridFormingBessRequest,
    GridFormingBessResponse,
    StochasticCvarRequest,
    StochasticCvarResponse,
)
from app.services import stochastic_stability_service
from app.services.stochastic_stability_service import (
    StochasticStabilityNotFoundError,
    StochasticStabilityValidationError,
)


def _reject_non_finite(constant: str) -> NoReturn:
    raise ValueError(f"Non-finite JSON numeric constant {constant!r} is not permitted")


class _StrictJsonRoute(APIRoute):
    """APIRoute subclass rejecting raw JSON NaN/Infinity/-Infinity with HTTP 422."""

    def get_route_handler(
        self,
    ) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original_route_handler = super().get_route_handler()

        async def strict_json_handler(request: Request) -> Response:
            body = await request.body()
            if body:
                try:
                    json.loads(body, parse_constant=_reject_non_finite)
                except ValueError as exc:
                    if not isinstance(exc, json.JSONDecodeError):
                        return JSONResponse(
                            status_code=422,
                            content={
                                "detail": [
                                    {
                                        "loc": ["body"],
                                        "msg": str(exc),
                                        "type": "value_error.json_non_finite",
                                    }
                                ]
                            },
                        )
            return await original_route_handler(request)

        return strict_json_handler


router = APIRouter(
    prefix="/stochastic-stability",
    tags=["stochastic-stability"],
    route_class=_StrictJsonRoute,
)


@router.post("/stochastic-cvar", response_model=StochasticCvarResponse)
async def evaluate_stochastic_cvar(
    payload: StochasticCvarRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> StochasticCvarResponse:
    """Solve two-stage stochastic CVaR / VSS / EVPI dispatch and Pareto frontier."""
    try:
        return await stochastic_stability_service.run_stochastic_cvar(
            db, int(current_user.id), payload
        )
    except StochasticStabilityNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except StochasticStabilityValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/grid-forming-bess", response_model=GridFormingBessResponse)
async def evaluate_grid_forming_bess(
    payload: GridFormingBessRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> GridFormingBessResponse:
    """Co-valuate Grid-Forming BESS stability headroom, RfG 2.0 event, and weak-grid SCR."""
    try:
        return await stochastic_stability_service.run_grid_forming_bess(
            db, int(current_user.id), payload
        )
    except StochasticStabilityNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except StochasticStabilityValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/fbmc-zonal", response_model=FbmcZonalResponse)
async def evaluate_fbmc_zonal(
    payload: FbmcZonalRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> FbmcZonalResponse:
    """Simulate EU Core FBMC zonal coupling against isolated autarky and 70% MinRAM."""
    try:
        return await stochastic_stability_service.run_fbmc_zonal(
            db, int(current_user.id), payload
        )
    except StochasticStabilityNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except StochasticStabilityValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
