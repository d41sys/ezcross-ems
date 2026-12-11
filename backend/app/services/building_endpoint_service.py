"""Application service for building CRUD and scoped parameter endpoints."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import invalidate
from app.models.building import Building
from app.models.environment import Environment
from app.repositories import building as building_repo
from app.repositories.environment import get_environment
from app.schemas.building import BuildingCreate, BuildingResponse, BuildingUpdate
from app.schemas.config import ScopedParameters
from app.services.config_service import ConfigService


class BuildingServiceError(Exception):
    """Base domain error raised by building endpoint operations."""

    status_code: int = 500

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class BuildingNotFoundError(BuildingServiceError):
    """Raised when an environment or building is missing or not owned by the caller."""

    status_code = 404


async def get_owned_environment(
    db: AsyncSession,
    *,
    environment_id: int,
    user_id: int,
) -> Environment:
    environment = await get_environment(db, environment_id)
    if environment is None or environment.user_id != user_id:
        raise BuildingNotFoundError("Environment not found")
    return environment


async def get_owned_building(
    db: AsyncSession,
    *,
    building_id: int,
    user_id: int,
) -> Building:
    building = await building_repo.get_building(db, building_id)
    if building is None:
        raise BuildingNotFoundError("Building not found")
    environment = await get_environment(db, building.environment_id)
    if environment is None or environment.user_id != user_id:
        raise BuildingNotFoundError("Building not found")
    return building


async def list_buildings(
    db: AsyncSession,
    *,
    environment_id: int,
    user_id: int,
    skip: int = 0,
    limit: int = 50,
) -> tuple[list[BuildingResponse], int]:
    await get_owned_environment(db, environment_id=environment_id, user_id=user_id)
    buildings = await building_repo.get_buildings(
        db, environment_id, skip=skip, limit=limit
    )
    total = await building_repo.count_buildings(db, environment_id)
    return [BuildingResponse.model_validate(b) for b in buildings], total


async def create_building(
    db: AsyncSession,
    *,
    environment_id: int,
    user_id: int,
    payload: BuildingCreate,
) -> BuildingResponse:
    await get_owned_environment(db, environment_id=environment_id, user_id=user_id)
    building = await building_repo.create_building(
        db, environment_id=environment_id, **payload.model_dump()
    )
    await invalidate("environment_summary")
    return BuildingResponse.model_validate(building)


async def get_building(
    db: AsyncSession,
    *,
    building_id: int,
    user_id: int,
) -> BuildingResponse:
    building = await get_owned_building(db, building_id=building_id, user_id=user_id)
    return BuildingResponse.model_validate(building)


async def update_building(
    db: AsyncSession,
    *,
    building_id: int,
    user_id: int,
    payload: BuildingUpdate,
) -> BuildingResponse:
    building = await get_owned_building(db, building_id=building_id, user_id=user_id)
    updates = payload.model_dump(exclude_none=True)
    wants_energy_hub = updates.pop("is_energy_hub", None)
    if updates:
        building = await building_repo.update_building(db, building, **updates)
    if wants_energy_hub is True:
        building = await building_repo.set_energy_hub(db, building.id)
    elif wants_energy_hub is False:
        building = await building_repo.update_building(
            db, building, is_energy_hub=False
        )
    await invalidate("environment_summary")
    return BuildingResponse.model_validate(building)


async def get_building_parameters(
    db: AsyncSession,
    *,
    building_id: int,
    user_id: int,
) -> ScopedParameters:
    building = await get_owned_building(db, building_id=building_id, user_id=user_id)
    parameters = await ConfigService.get_scope_map(
        db, scope="building", scope_id=building.id
    )
    return ScopedParameters(parameters=parameters)


async def update_building_parameters(
    db: AsyncSession,
    *,
    building_id: int,
    user_id: int,
    payload: ScopedParameters,
) -> ScopedParameters:
    building = await get_owned_building(db, building_id=building_id, user_id=user_id)
    await ConfigService.set_many(
        db,
        scope="building",
        scope_id=building.id,
        parameters=payload.parameters,
        updated_by=user_id,
    )
    merged = await ConfigService.get_scope_map(
        db, scope="building", scope_id=building.id
    )
    await invalidate("environment_summary")
    return ScopedParameters(parameters=merged)


async def delete_building(
    db: AsyncSession,
    *,
    building_id: int,
    user_id: int,
) -> None:
    building = await get_owned_building(db, building_id=building_id, user_id=user_id)
    await building_repo.delete_building(db, building)
    await invalidate("environment_summary")
