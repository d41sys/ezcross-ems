"""Application service for Local Energy Community (LEC) operations."""

from __future__ import annotations

import math
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import invalidate
from app.models.environment import Environment
from app.models.lec import LEC
from app.repositories import building as building_repo
from app.repositories import lec as lec_repo
from app.repositories import workspace_repository
from app.repositories.environment import get_environment
from app.schemas.config import ScopedParameters
from app.schemas.lec import (
    LECBuildingAdd,
    LECCreate,
    LECResponse,
    LECTopologies,
    LECUpdate,
)
from app.services.config_service import ConfigService

# What the community panel saves the column ``transformer_capacity_kw`` as. The two are
# written together here, so that they cannot disagree.
_TRANSFORMER_KEY = "lec.transformer_kw"


class LECServiceError(Exception):
    """Base domain error raised by LEC service operations."""

    status_code: int = 500

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class LECNotFoundError(LECServiceError):
    """Raised when an environment or LEC is missing or not accessible."""

    status_code = 404


class LECBuildingNotFoundError(LECNotFoundError):
    """Raised when a building is missing or outside the LEC's environment."""

    status_code = 404


class LECParameterError(LECServiceError):
    """Raised when a parameter cannot be a setting of a LEC."""

    status_code = 422


def _transformer_kw(value: Any) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
        or value <= 0
    ):
        raise LECParameterError("Transformer capacity must be more than 0 kW")
    return float(value)


async def _get_authorized_environment(
    db: AsyncSession,
    environment_id: int,
    user_id: int,
) -> Environment:
    if environment_id <= 0:
        raise LECNotFoundError("Environment not found")
    environment = await get_environment(db, environment_id)
    if environment is None or environment.user_id != user_id:
        raise LECNotFoundError("Environment not found")
    if environment.workspace_id is not None:
        member = await workspace_repository.get_member(
            db, environment.workspace_id, user_id
        )
        if member is None:
            raise LECNotFoundError("Environment not found")
    return environment


async def _get_authorized_lec(
    db: AsyncSession,
    lec_id: int,
    user_id: int,
) -> LEC:
    if lec_id <= 0:
        raise LECNotFoundError("LEC not found")
    lec = await lec_repo.get_lec(db, lec_id)
    if lec is None:
        raise LECNotFoundError("LEC not found")
    environment = await get_environment(db, lec.environment_id)
    if environment is None or environment.user_id != user_id:
        raise LECNotFoundError("LEC not found")
    if environment.workspace_id is not None:
        member = await workspace_repository.get_member(
            db, environment.workspace_id, user_id
        )
        if member is None:
            raise LECNotFoundError("LEC not found")
    return lec


def _build_lec_response(lec: LEC, building_ids: list[int]) -> LECResponse:
    response = LECResponse.model_validate(lec)
    response.building_ids = list(building_ids)
    return response


async def _lec_response(db: AsyncSession, lec: LEC) -> LECResponse:
    building_ids = await lec_repo.get_lec_building_ids(
        db, lec.id, environment_id=lec.environment_id
    )
    return _build_lec_response(lec, building_ids)


async def create_lec_for_environment(
    db: AsyncSession,
    environment_id: int,
    user_id: int,
    payload: LECCreate,
) -> LECResponse:
    await _get_authorized_environment(db, environment_id, user_id)
    lec = await lec_repo.create_lec(db, environment_id=environment_id, data=payload)
    await invalidate("project_summary")
    return _build_lec_response(lec, [])


async def list_lecs_for_environment(
    db: AsyncSession,
    environment_id: int,
    user_id: int,
) -> list[LECResponse]:
    await _get_authorized_environment(db, environment_id, user_id)
    lecs = await lec_repo.get_lecs_by_environment(db, environment_id)
    if not lecs:
        return []
    building_ids_map = await lec_repo.get_building_ids_by_lec_ids(
        db,
        [lec.id for lec in lecs],
        environment_id=environment_id,
    )
    return [_build_lec_response(lec, building_ids_map.get(lec.id, [])) for lec in lecs]


async def get_lec_detail(
    db: AsyncSession,
    lec_id: int,
    user_id: int,
) -> LECResponse:
    lec = await _get_authorized_lec(db, lec_id, user_id)
    return await _lec_response(db, lec)


async def update_lec_detail(
    db: AsyncSession,
    lec_id: int,
    user_id: int,
    payload: LECUpdate,
) -> LECResponse:
    lec = await _get_authorized_lec(db, lec_id, user_id)
    if payload.transformer_capacity_kw is not None:
        for row in await ConfigService.list_params(db, scope="lec", scope_id=lec.id):
            if row.key == _TRANSFORMER_KEY:
                row.value_json = payload.transformer_capacity_kw
                row.updated_by = user_id
    # Commits the column and the parameter together.
    updated = await lec_repo.update_lec(db, lec, data=payload)
    await invalidate("project_summary")
    return await _lec_response(db, updated)


async def delete_lec_detail(
    db: AsyncSession,
    lec_id: int,
    user_id: int,
) -> None:
    lec = await _get_authorized_lec(db, lec_id, user_id)
    await lec_repo.delete_lec(db, lec)
    await invalidate("project_summary")


async def add_building_to_lec(
    db: AsyncSession,
    lec_id: int,
    user_id: int,
    payload: LECBuildingAdd,
) -> LECResponse:
    lec = await _get_authorized_lec(db, lec_id, user_id)
    building = await building_repo.get_building(db, payload.building_id)
    if building is None or building.environment_id != lec.environment_id:
        raise LECBuildingNotFoundError("Building not found")
    await lec_repo.assign_building_to_lec(
        db,
        lec_id=lec.id,
        building_id=building.id,
        environment_id=lec.environment_id,
    )
    await invalidate("project_summary")
    return await _lec_response(db, lec)


async def remove_building_from_lec(
    db: AsyncSession,
    lec_id: int,
    building_id: int,
    user_id: int,
) -> LECResponse:
    lec = await _get_authorized_lec(db, lec_id, user_id)
    await lec_repo.unassign_building_from_lec(
        db,
        lec_id=lec.id,
        building_id=building_id,
        environment_id=lec.environment_id,
    )
    await invalidate("project_summary")
    return await _lec_response(db, lec)


async def get_lec_topologies(
    db: AsyncSession,
    lec_id: int,
    user_id: int,
) -> LECTopologies:
    lec = await _get_authorized_lec(db, lec_id, user_id)
    return LECTopologies.model_validate({"topologies": lec.topologies or {}})


async def update_lec_topologies(
    db: AsyncSession,
    lec_id: int,
    user_id: int,
    payload: LECTopologies,
) -> LECTopologies:
    lec = await _get_authorized_lec(db, lec_id, user_id)
    updated = await lec_repo.update_lec_topologies(db, lec, payload)
    await invalidate("project_summary")
    return LECTopologies.model_validate({"topologies": updated.topologies or {}})


async def get_lec_parameters(
    db: AsyncSession,
    lec_id: int,
    user_id: int,
) -> ScopedParameters:
    lec = await _get_authorized_lec(db, lec_id, user_id)
    parameters = await ConfigService.get_scope_map(db, scope="lec", scope_id=lec.id)
    return ScopedParameters(parameters=parameters)


async def update_lec_parameters(
    db: AsyncSession,
    lec_id: int,
    user_id: int,
    payload: ScopedParameters,
) -> ScopedParameters:
    lec = await _get_authorized_lec(db, lec_id, user_id)
    if _TRANSFORMER_KEY in payload.parameters:
        lec.transformer_capacity_kw = _transformer_kw(
            payload.parameters[_TRANSFORMER_KEY]
        )
    # Commits the column and the parameters together.
    await ConfigService.set_many(
        db,
        scope="lec",
        scope_id=lec.id,
        parameters=payload.parameters,
        updated_by=user_id,
    )
    merged = await ConfigService.get_scope_map(db, scope="lec", scope_id=lec.id)
    await invalidate("project_summary")
    return ScopedParameters(parameters=merged)
