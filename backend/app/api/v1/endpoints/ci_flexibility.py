"""HTTP endpoints for Commercial & Industrial demand-response flexibility evaluations."""

from __future__ import annotations

import json
from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.ci_flexibility import (
    ChillerTesRequest,
    ChillerTesResponse,
    ColdChainDRRequest,
    ColdChainDRResponse,
    DatacenterFlexRequest,
    DatacenterFlexResponse,
    IndustrialBatchDRRequest,
    IndustrialBatchDRResponse,
)
from app.services import ci_flexibility_service
from app.services.ci_flexibility_service import CIFlexibilityNotFoundError


def _reject_non_finite(token: str) -> Any:
    raise ValueError(f"Non-finite JSON constant not allowed: {token}")


class _StrictJsonRoute(APIRoute):
    """APIRoute subclass rejecting raw JSON NaN/Infinity/-Infinity with HTTP 422."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original_route_handler = super().get_route_handler()

        async def strict_json_route_handler(request: Request) -> Response:
            content_type = request.headers.get("content-type", "")
            if request.method in ("POST", "PUT", "PATCH") and (
                not content_type or "json" in content_type.lower()
            ):
                body = await request.body()
                if body:
                    try:
                        json.loads(
                            body.decode("utf-8"),
                            parse_constant=_reject_non_finite,
                        )
                    except (
                        UnicodeDecodeError,
                        json.JSONDecodeError,
                        ValueError,
                    ) as exc:
                        return JSONResponse(
                            status_code=422,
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
            return await original_route_handler(request)

        return strict_json_route_handler


router = APIRouter(
    prefix="/ci-flexibility",
    tags=["ci-flexibility"],
    route_class=_StrictJsonRoute,
)


@router.post("/industrial-batch-dr", response_model=IndustrialBatchDRResponse)
async def evaluate_industrial_batch_dr_endpoint(
    payload: IndustrialBatchDRRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> IndustrialBatchDRResponse:
    """Evaluate industrial batch DAG load-shifting and demand-response value."""
    try:
        return await ci_flexibility_service.run_industrial_batch_dr(
            db, current_user.id, payload
        )
    except CIFlexibilityNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/cold-chain-dr", response_model=ColdChainDRResponse)
async def evaluate_cold_chain_dr_endpoint(
    payload: ColdChainDRRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ColdChainDRResponse:
    """Evaluate HACCP-safe two-node cold-chain thermal-inertia DR."""
    try:
        return await ci_flexibility_service.run_cold_chain_dr(
            db, current_user.id, payload
        )
    except CIFlexibilityNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/datacenter-flex", response_model=DatacenterFlexResponse)
async def evaluate_datacenter_flex_endpoint(
    payload: DatacenterFlexRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DatacenterFlexResponse:
    """Evaluate data center workload shifting, N+1 UPS reserve, and waste-heat recovery."""
    try:
        return await ci_flexibility_service.run_datacenter_flex(
            db, current_user.id, payload
        )
    except CIFlexibilityNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/chiller-tes", response_model=ChillerTesResponse)
async def evaluate_chiller_tes_endpoint(
    payload: ChillerTesRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ChillerTesResponse:
    """Evaluate commercial chiller plant with chilled-water or ice TES flexibility."""
    try:
        return await ci_flexibility_service.run_chiller_tes(
            db, current_user.id, payload
        )
    except CIFlexibilityNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
