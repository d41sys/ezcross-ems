from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.config import ScopedParameters
from app.schemas.lec import (
    LECBuildingAdd,
    LECCreate,
    LECResponse,
    LECTopologies,
    LECUpdate,
)
from app.services import lec_service
from app.services.lec_service import (
    LECBuildingNotFoundError,
    LECNotFoundError,
    LECParameterError,
)

router = APIRouter(tags=["lecs"])


def _to_not_found(exc: LECNotFoundError | LECBuildingNotFoundError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@router.post(
    "/environments/{eid}/lecs",
    response_model=LECResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_lec_endpoint(
    eid: int,
    payload: LECCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> LECResponse:
    try:
        return await lec_service.create_lec_for_environment(
            db, eid, current_user.id, payload
        )
    except (LECNotFoundError, LECBuildingNotFoundError) as exc:
        raise _to_not_found(exc) from exc


@router.get("/environments/{eid}/lecs", response_model=list[LECResponse])
async def list_lecs(
    eid: int,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[LECResponse]:
    try:
        items = await lec_service.list_lecs_for_environment(db, eid, current_user.id)
    except (LECNotFoundError, LECBuildingNotFoundError) as exc:
        raise _to_not_found(exc) from exc
    response.headers["X-Total-Count"] = str(len(items))
    return items


@router.get("/lecs/{lec_id}", response_model=LECResponse)
async def get_lec_endpoint(
    lec_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> LECResponse:
    try:
        return await lec_service.get_lec_detail(db, lec_id, current_user.id)
    except (LECNotFoundError, LECBuildingNotFoundError) as exc:
        raise _to_not_found(exc) from exc


@router.patch("/lecs/{lec_id}", response_model=LECResponse)
async def update_lec_endpoint(
    lec_id: int,
    payload: LECUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> LECResponse:
    try:
        return await lec_service.update_lec_detail(db, lec_id, current_user.id, payload)
    except (LECNotFoundError, LECBuildingNotFoundError) as exc:
        raise _to_not_found(exc) from exc


@router.delete("/lecs/{lec_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_lec_endpoint(
    lec_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    try:
        await lec_service.delete_lec_detail(db, lec_id, current_user.id)
    except (LECNotFoundError, LECBuildingNotFoundError) as exc:
        raise _to_not_found(exc) from exc


@router.post("/lecs/{lec_id}/buildings", response_model=LECResponse)
async def add_building_to_lec_endpoint(
    lec_id: int,
    payload: LECBuildingAdd,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> LECResponse:
    try:
        return await lec_service.add_building_to_lec(
            db, lec_id, current_user.id, payload
        )
    except (LECNotFoundError, LECBuildingNotFoundError) as exc:
        raise _to_not_found(exc) from exc


@router.delete("/lecs/{lec_id}/buildings/{building_id}", response_model=LECResponse)
async def remove_building_from_lec_endpoint(
    lec_id: int,
    building_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> LECResponse:
    try:
        return await lec_service.remove_building_from_lec(
            db, lec_id, building_id, current_user.id
        )
    except (LECNotFoundError, LECBuildingNotFoundError) as exc:
        raise _to_not_found(exc) from exc


@router.get("/lecs/{lec_id}/topologies", response_model=LECTopologies)
async def get_lec_topologies_endpoint(
    lec_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> LECTopologies:
    try:
        return await lec_service.get_lec_topologies(db, lec_id, current_user.id)
    except (LECNotFoundError, LECBuildingNotFoundError) as exc:
        raise _to_not_found(exc) from exc


@router.get("/lecs/{lec_id}/parameters", response_model=ScopedParameters)
async def get_lec_parameters_endpoint(
    lec_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ScopedParameters:
    try:
        return await lec_service.get_lec_parameters(db, lec_id, current_user.id)
    except (LECNotFoundError, LECBuildingNotFoundError) as exc:
        raise _to_not_found(exc) from exc


@router.put("/lecs/{lec_id}/parameters", response_model=ScopedParameters)
async def update_lec_parameters_endpoint(
    lec_id: int,
    payload: ScopedParameters,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ScopedParameters:
    try:
        return await lec_service.update_lec_parameters(
            db, lec_id, current_user.id, payload
        )
    except LECParameterError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except (LECNotFoundError, LECBuildingNotFoundError) as exc:
        raise _to_not_found(exc) from exc


@router.put("/lecs/{lec_id}/topologies", response_model=LECTopologies)
async def update_lec_topologies_endpoint(
    lec_id: int,
    payload: LECTopologies,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> LECTopologies:
    try:
        return await lec_service.update_lec_topologies(
            db, lec_id, current_user.id, payload
        )
    except (LECNotFoundError, LECBuildingNotFoundError) as exc:
        raise _to_not_found(exc) from exc
