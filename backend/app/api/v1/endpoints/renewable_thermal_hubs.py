"""API endpoints for the Renewable District Thermal & Prosumer Hubs studio."""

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
from app.schemas.renewable_thermal_hubs import (
    GeothermalOrcRequest,
    GeothermalOrcResponse,
    GreenhouseHubRequest,
    GreenhouseHubResponse,
    SolarPtesRequest,
    SolarPtesResponse,
    WteBiomassChpRequest,
    WteBiomassChpResponse,
)
from app.services.renewable_thermal_hubs_service import (
    EnvironmentNotFoundError,
    run_geothermal_orc_district,
    run_greenhouse_energy_hub,
    run_solar_thermal_ptes,
    run_wte_biomass_chp_hub,
)


def _reject_non_finite(token: str) -> Any:
    raise ValueError(f"Non-finite JSON constant is not allowed: {token}")


class _StrictJsonRoute(APIRoute):
    """Reject raw unquoted NaN/Infinity/-Infinity JSON literals with HTTP 422."""

    def get_route_handler(
        self,
    ) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original_handler = super().get_route_handler()

        async def strict_json_handler(request: Request) -> Response:
            body = await request.body()
            if body:
                try:
                    json.loads(
                        body.decode("utf-8"),
                        parse_constant=_reject_non_finite,
                    )
                except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                    return JSONResponse(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        content={"detail": f"Invalid JSON payload: {exc}"},
                    )
            return await original_handler(request)

        return strict_json_handler


router = APIRouter(
    prefix="/renewable-thermal-hubs",
    tags=["renewable-thermal-hubs"],
    route_class=_StrictJsonRoute,
)


@router.post("/solar-ptes", response_model=SolarPtesResponse)
async def solar_ptes_dispatch(
    request: SolarPtesRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SolarPtesResponse:
    """Run ISO 9806 solar thermal field + stratified PTES district dispatch."""
    try:
        return await run_solar_thermal_ptes(db, current_user.id, request)
    except EnvironmentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc


@router.post("/geothermal-orc", response_model=GeothermalOrcResponse)
async def geothermal_orc_dispatch(
    request: GeothermalOrcRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> GeothermalOrcResponse:
    """Run deep geothermal doublet + binary ORC + TES district cogeneration dispatch."""
    try:
        return await run_geothermal_orc_district(db, current_user.id, request)
    except EnvironmentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc


@router.post("/wte-biomass-chp", response_model=WteBiomassChpResponse)
async def wte_biomass_chp_dispatch(
    request: WteBiomassChpRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> WteBiomassChpResponse:
    """Run WtE / biomass extraction-condensing CHP + flue-gas condensation dispatch."""
    try:
        return await run_wte_biomass_chp_hub(db, current_user.id, request)
    except EnvironmentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc


@router.post("/greenhouse-hub", response_model=GreenhouseHubResponse)
async def greenhouse_hub_simulation(
    request: GreenhouseHubRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> GreenhouseHubResponse:
    """Run Dutch horticultural greenhouse CHP + HP + PAR LED + CO2 hub simulation."""
    try:
        return await run_greenhouse_energy_hub(db, current_user.id, request)
    except EnvironmentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
