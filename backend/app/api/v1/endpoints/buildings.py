"""Building CRUD and scoped parameter HTTP endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.building import BuildingCreate, BuildingResponse, BuildingUpdate
from app.schemas.config import ScopedParameters
from app.services import building_endpoint_service
from app.services.building_endpoint_service import BuildingServiceError

router = APIRouter(tags=["buildings"])


def _to_http_error(exc: BuildingServiceError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


@router.get("/environments/{eid}/buildings", response_model=list[BuildingResponse])
async def list_buildings(
    eid: int,
    response: Response,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[BuildingResponse]:
    try:
        items, total = await building_endpoint_service.list_buildings(
            db,
            environment_id=eid,
            user_id=current_user.id,
            skip=skip,
            limit=limit,
        )
    except BuildingServiceError as exc:
        raise _to_http_error(exc) from exc
    response.headers["X-Total-Count"] = str(total)
    return items


@router.post(
    "/environments/{eid}/buildings",
    response_model=BuildingResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_building_endpoint(
    eid: int,
    payload: BuildingCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BuildingResponse:
    try:
        return await building_endpoint_service.create_building(
            db,
            environment_id=eid,
            user_id=current_user.id,
            payload=payload,
        )
    except BuildingServiceError as exc:
        raise _to_http_error(exc) from exc


@router.get("/buildings/{building_id}", response_model=BuildingResponse)
async def get_building_endpoint(
    building_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BuildingResponse:
    try:
        return await building_endpoint_service.get_building(
            db,
            building_id=building_id,
            user_id=current_user.id,
        )
    except BuildingServiceError as exc:
        raise _to_http_error(exc) from exc


@router.patch("/buildings/{building_id}", response_model=BuildingResponse)
async def update_building_endpoint(
    building_id: int,
    payload: BuildingUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BuildingResponse:
    try:
        return await building_endpoint_service.update_building(
            db,
            building_id=building_id,
            user_id=current_user.id,
            payload=payload,
        )
    except BuildingServiceError as exc:
        raise _to_http_error(exc) from exc


@router.get("/buildings/{building_id}/parameters", response_model=ScopedParameters)
async def get_building_parameters_endpoint(
    building_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ScopedParameters:
    try:
        return await building_endpoint_service.get_building_parameters(
            db,
            building_id=building_id,
            user_id=current_user.id,
        )
    except BuildingServiceError as exc:
        raise _to_http_error(exc) from exc


@router.put("/buildings/{building_id}/parameters", response_model=ScopedParameters)
async def update_building_parameters_endpoint(
    building_id: int,
    payload: ScopedParameters,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ScopedParameters:
    try:
        return await building_endpoint_service.update_building_parameters(
            db,
            building_id=building_id,
            user_id=current_user.id,
            payload=payload,
        )
    except BuildingServiceError as exc:
        raise _to_http_error(exc) from exc


@router.delete("/buildings/{building_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_building_endpoint(
    building_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    try:
        await building_endpoint_service.delete_building(
            db,
            building_id=building_id,
            user_id=current_user.id,
        )
    except BuildingServiceError as exc:
        raise _to_http_error(exc) from exc
