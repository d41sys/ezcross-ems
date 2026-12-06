from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import invalidate
from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.environment import Environment
from app.models.lec import LEC
from app.models.user import User
from app.repositories.building import get_building
from app.repositories.environment import get_environment
from app.repositories.lec import (
    assign_building_to_lec,
    create_lec,
    delete_lec,
    get_lec,
    get_lec_building_ids,
    get_lecs_by_environment,
    unassign_building_from_lec,
    update_lec,
    update_lec_topologies,
)
from app.schemas.config import ScopedParameters
from app.schemas.lec import (
    LECBuildingAdd,
    LECCreate,
    LECResponse,
    LECTopologies,
    LECUpdate,
)
from app.services.config_service import ConfigService

router = APIRouter(tags=["lecs"])


async def _get_environment_or_404(
    db: AsyncSession, environment_id: int, user_id: int
) -> Environment:
    environment = await get_environment(db, environment_id)
    if environment is None or environment.user_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Environment not found"
        )
    return environment


async def _get_lec_or_404(db: AsyncSession, lec_id: int, user_id: int) -> LEC:
    lec = await get_lec(db, lec_id)
    if lec is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="LEC not found"
        )
    # Verify ownership via environment
    environment = await get_environment(db, lec.environment_id)
    if environment is None or environment.user_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="LEC not found"
        )
    return lec


async def _lec_response(db: AsyncSession, lec: LEC) -> LECResponse:
    """Build a LECResponse with building_ids populated."""
    building_ids = await get_lec_building_ids(db, lec.id)
    resp = LECResponse.model_validate(lec)
    resp.building_ids = building_ids
    return resp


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
    await _get_environment_or_404(db, eid, current_user.id)
    lec = await create_lec(db, environment_id=eid, data=payload)
    await invalidate("project_summary")
    return await _lec_response(db, lec)


@router.get("/environments/{eid}/lecs", response_model=list[LECResponse])
async def list_lecs(
    eid: int,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[LECResponse]:
    await _get_environment_or_404(db, eid, current_user.id)
    lecs = await get_lecs_by_environment(db, eid)
    response.headers["X-Total-Count"] = str(len(lecs))
    return [await _lec_response(db, lec) for lec in lecs]


@router.get("/lecs/{lec_id}", response_model=LECResponse)
async def get_lec_endpoint(
    lec_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> LECResponse:
    lec = await _get_lec_or_404(db, lec_id, current_user.id)
    return await _lec_response(db, lec)


@router.patch("/lecs/{lec_id}", response_model=LECResponse)
async def update_lec_endpoint(
    lec_id: int,
    payload: LECUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> LECResponse:
    lec = await _get_lec_or_404(db, lec_id, current_user.id)
    updated = await update_lec(db, lec, data=payload)
    await invalidate("project_summary")
    return await _lec_response(db, updated)


@router.delete("/lecs/{lec_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_lec_endpoint(
    lec_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    lec = await _get_lec_or_404(db, lec_id, current_user.id)
    await delete_lec(db, lec)
    await invalidate("project_summary")


@router.post("/lecs/{lec_id}/buildings", response_model=LECResponse)
async def add_building_to_lec_endpoint(
    lec_id: int,
    payload: LECBuildingAdd,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> LECResponse:
    lec = await _get_lec_or_404(db, lec_id, current_user.id)
    building = await get_building(db, payload.building_id)
    if building is None or building.environment_id != lec.environment_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Building not found",
        )
    await assign_building_to_lec(db, lec_id=lec.id, building_id=building.id)
    await invalidate("project_summary")
    return await _lec_response(db, lec)


@router.delete("/lecs/{lec_id}/buildings/{building_id}", response_model=LECResponse)
async def remove_building_from_lec_endpoint(
    lec_id: int,
    building_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> LECResponse:
    lec = await _get_lec_or_404(db, lec_id, current_user.id)
    await unassign_building_from_lec(db, lec_id=lec.id, building_id=building_id)
    await invalidate("project_summary")
    return await _lec_response(db, lec)


@router.get("/lecs/{lec_id}/topologies", response_model=LECTopologies)
async def get_lec_topologies_endpoint(
    lec_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> LECTopologies:
    lec = await _get_lec_or_404(db, lec_id, current_user.id)
    return LECTopologies.model_validate({"topologies": lec.topologies or {}})


@router.get("/lecs/{lec_id}/parameters", response_model=ScopedParameters)
async def get_lec_parameters_endpoint(
    lec_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ScopedParameters:
    lec = await _get_lec_or_404(db, lec_id, current_user.id)
    parameters = await ConfigService.get_scope_map(db, scope="lec", scope_id=lec.id)
    return ScopedParameters(parameters=parameters)


@router.put("/lecs/{lec_id}/parameters", response_model=ScopedParameters)
async def update_lec_parameters_endpoint(
    lec_id: int,
    payload: ScopedParameters,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ScopedParameters:
    lec = await _get_lec_or_404(db, lec_id, current_user.id)
    await ConfigService.set_many(
        db,
        scope="lec",
        scope_id=lec.id,
        parameters=payload.parameters,
        updated_by=current_user.id,
    )
    merged = await ConfigService.get_scope_map(db, scope="lec", scope_id=lec.id)
    await invalidate("project_summary")
    return ScopedParameters(parameters=merged)


@router.put("/lecs/{lec_id}/topologies", response_model=LECTopologies)
async def update_lec_topologies_endpoint(
    lec_id: int,
    payload: LECTopologies,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> LECTopologies:
    lec = await _get_lec_or_404(db, lec_id, current_user.id)
    updated = await update_lec_topologies(db, lec, payload)
    await invalidate("project_summary")
    return LECTopologies.model_validate({"topologies": updated.topologies or {}})
