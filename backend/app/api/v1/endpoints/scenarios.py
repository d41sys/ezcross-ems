"""Scenario CRUD and comparison HTTP endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.scenario import (
    ScenarioCompareResponse,
    ScenarioCreate,
    ScenarioResponse,
)
from app.services import scenario_endpoint_service
from app.services.scenario_endpoint_service import ScenarioServiceError

router = APIRouter(tags=["scenarios"])


def _to_http_error(exc: ScenarioServiceError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


@router.post(
    "/environments/{eid}/scenarios",
    response_model=ScenarioResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_scenario(
    eid: int,
    scenario_in: ScenarioCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ScenarioResponse:
    try:
        return await scenario_endpoint_service.create_scenario(
            db,
            environment_id=eid,
            user_id=current_user.id,
            scenario_in=scenario_in,
        )
    except ScenarioServiceError as exc:
        raise _to_http_error(exc) from exc


@router.get("/environments/{eid}/scenarios", response_model=list[ScenarioResponse])
async def list_scenarios(
    eid: int,
    response: Response,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[ScenarioResponse]:
    try:
        items, total = await scenario_endpoint_service.list_scenarios(
            db,
            environment_id=eid,
            user_id=current_user.id,
            skip=skip,
            limit=limit,
        )
    except ScenarioServiceError as exc:
        raise _to_http_error(exc) from exc
    response.headers["X-Total-Count"] = str(total)
    return items


@router.get("/scenarios/{scenario_id}", response_model=ScenarioResponse)
async def get_scenario(
    scenario_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ScenarioResponse:
    try:
        return await scenario_endpoint_service.get_scenario(
            db,
            scenario_id=scenario_id,
            user_id=current_user.id,
        )
    except ScenarioServiceError as exc:
        raise _to_http_error(exc) from exc


@router.delete(
    "/scenarios/{scenario_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_scenario(
    scenario_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    try:
        await scenario_endpoint_service.delete_scenario(
            db,
            scenario_id=scenario_id,
            user_id=current_user.id,
        )
    except ScenarioServiceError as exc:
        raise _to_http_error(exc) from exc


@router.get(
    "/environments/{eid}/scenarios/compare",
    response_model=ScenarioCompareResponse,
)
async def compare_scenarios(
    eid: int,
    ids: str = Query(..., description="Comma-separated scenario IDs"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ScenarioCompareResponse:
    try:
        return await scenario_endpoint_service.compare_scenarios(
            db,
            environment_id=eid,
            user_id=current_user.id,
            ids=ids,
        )
    except ScenarioServiceError as exc:
        raise _to_http_error(exc) from exc
