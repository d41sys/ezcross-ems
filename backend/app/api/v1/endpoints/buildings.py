from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import invalidate
from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.building import Building
from app.models.environment import Environment
from app.models.user import User
from app.repositories.building import (
    count_buildings,
    create_building,
    delete_building,
    get_building,
    get_buildings,
    set_energy_hub,
    update_building,
)
from app.repositories.environment import get_environment
from app.schemas.building import BuildingCreate, BuildingResponse, BuildingUpdate
from app.schemas.config import ScopedParameters
from app.services.config_service import ConfigService

router = APIRouter(tags=["buildings"])


async def _get_environment_or_404(
    db: AsyncSession, environment_id: int, user_id: int
) -> Environment:
    environment = await get_environment(db, environment_id)
    if environment is None or environment.user_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Environment not found"
        )
    return environment


async def _get_building_or_404(
    db: AsyncSession, building_id: int, user_id: int
) -> Building:
    building = await get_building(db, building_id)
    if building is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Building not found"
        )
    environment = await get_environment(db, building.environment_id)
    if environment is None or environment.user_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Building not found"
        )
    return building


@router.get("/environments/{eid}/buildings", response_model=list[BuildingResponse])
async def list_buildings(
    eid: int,
    response: Response,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[BuildingResponse]:
    await _get_environment_or_404(db, eid, current_user.id)
    buildings = await get_buildings(db, eid, skip=skip, limit=limit)
    total = await count_buildings(db, eid)
    response.headers["X-Total-Count"] = str(total)
    return [BuildingResponse.model_validate(b) for b in buildings]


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
    await _get_environment_or_404(db, eid, current_user.id)
    building = await create_building(db, environment_id=eid, **payload.model_dump())
    await invalidate("environment_summary")
    return BuildingResponse.model_validate(building)


@router.get("/buildings/{building_id}", response_model=BuildingResponse)
async def get_building_endpoint(
    building_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BuildingResponse:
    building = await _get_building_or_404(db, building_id, current_user.id)
    return BuildingResponse.model_validate(building)


@router.patch("/buildings/{building_id}", response_model=BuildingResponse)
async def update_building_endpoint(
    building_id: int,
    payload: BuildingUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BuildingResponse:
    building = await _get_building_or_404(db, building_id, current_user.id)
    updates = payload.model_dump(exclude_none=True)
    wants_energy_hub = updates.pop("is_energy_hub", None)
    if updates:
        building = await update_building(db, building, **updates)
    if wants_energy_hub is True:
        building = await set_energy_hub(db, building.id)
    elif wants_energy_hub is False:
        building = await update_building(db, building, is_energy_hub=False)
    await invalidate("environment_summary")
    return BuildingResponse.model_validate(building)


@router.get("/buildings/{building_id}/parameters", response_model=ScopedParameters)
async def get_building_parameters_endpoint(
    building_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ScopedParameters:
    building = await _get_building_or_404(db, building_id, current_user.id)
    parameters = await ConfigService.get_scope_map(
        db, scope="building", scope_id=building.id
    )
    return ScopedParameters(parameters=parameters)


@router.put("/buildings/{building_id}/parameters", response_model=ScopedParameters)
async def update_building_parameters_endpoint(
    building_id: int,
    payload: ScopedParameters,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ScopedParameters:
    building = await _get_building_or_404(db, building_id, current_user.id)
    await ConfigService.set_many(
        db,
        scope="building",
        scope_id=building.id,
        parameters=payload.parameters,
        updated_by=current_user.id,
    )
    merged = await ConfigService.get_scope_map(
        db, scope="building", scope_id=building.id
    )
    await invalidate("environment_summary")
    return ScopedParameters(parameters=merged)


@router.delete("/buildings/{building_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_building_endpoint(
    building_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    building = await _get_building_or_404(db, building_id, current_user.id)
    await delete_building(db, building)
    await invalidate("environment_summary")
