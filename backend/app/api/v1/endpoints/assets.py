from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import invalidate
from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.asset import Asset
from app.models.environment import Environment
from app.models.user import User
from app.repositories.asset import (
    count_assets,
    create_asset,
    delete_asset,
    get_asset,
    get_assets,
    get_assets_by_building,
)
from app.repositories.building import get_building
from app.repositories.environment import get_environment
from app.repositories.lec import get_lecs_by_environment
from app.schemas.asset import AssetCreate, AssetResponse, AssetUpdate
from app.schemas.config import ScopedParameters
from app.services.asset_parameters import (
    AssetSizeError,
    save_asset,
    save_asset_parameters,
)
from app.services.config_service import ConfigService

router = APIRouter(tags=["assets"])


async def _get_environment_or_404(
    db: AsyncSession, environment_id: int, user_id: int
) -> Environment:
    environment = await get_environment(db, environment_id)
    if environment is None or environment.user_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Environment not found"
        )
    return environment


async def _get_asset_or_404(db: AsyncSession, asset_id: int, user_id: int) -> Asset:
    asset = await get_asset(db, asset_id)
    if asset is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found"
        )
    environment = await get_environment(db, asset.environment_id)
    if environment is None or environment.user_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found"
        )
    return asset


async def _validate_asset_building_scope(
    db: AsyncSession, environment_id: int, payload: AssetCreate
) -> None:
    if payload.building_id is not None:
        building = await get_building(db, payload.building_id)
        if building is None or building.environment_id != environment_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="building_id must belong to the target environment",
            )
        return

    lecs = await get_lecs_by_environment(db, environment_id)
    if lecs:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="building_id is required when creating assets in an LEC environment",
        )


@router.get("/assets", response_model=list[AssetResponse])
async def list_assets_global(
    response: Response,
    building_id: int | None = None,
    environment_id: int | None = None,
    skip: int = Query(default=0, ge=0, le=10_000),
    limit: int = Query(default=50, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[AssetResponse]:
    """Return assets filtered by building_id or environment_id.

    At least one of building_id or environment_id must be supplied.
    Ownership is verified in both cases before returning data.
    """
    if building_id is None and environment_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Either building_id or environment_id query parameter must be provided"
            ),
        )

    if building_id is not None:
        building = await get_building(db, building_id)
        if building is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Building not found"
            )
        env = await get_environment(db, building.environment_id)
        if env is None or env.user_id != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Building not found"
            )
        assets = await get_assets_by_building(db, building_id, skip=skip, limit=limit)
        response.headers["X-Total-Count"] = str(
            await count_assets(db, building.environment_id, building_id=building_id)
        )
        return [AssetResponse.model_validate(a) for a in assets]

    # environment_id path (already validated above that at least one is set)
    assert environment_id is not None  # noqa: S101
    await _get_environment_or_404(db, environment_id, current_user.id)
    assets = await get_assets(db, environment_id, skip=skip, limit=limit)
    total = await count_assets(db, environment_id)
    response.headers["X-Total-Count"] = str(total)
    return [AssetResponse.model_validate(a) for a in assets]


@router.post(
    "/assets",
    response_model=AssetResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_asset_global(
    payload: AssetCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AssetResponse:
    """Create an asset identified by building_id in the request body.

    Ownership of the parent building/environment is verified before creation.
    """
    if payload.building_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="building_id is required when creating an asset via this endpoint",
        )

    building = await get_building(db, payload.building_id)
    if building is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Building not found"
        )
    env = await get_environment(db, building.environment_id)
    if env is None or env.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Building not found"
        )

    asset = await create_asset(
        db, environment_id=building.environment_id, **payload.model_dump()
    )
    await invalidate("project_summary")
    return AssetResponse.model_validate(asset)


@router.get("/environments/{eid}/assets", response_model=list[AssetResponse])
async def list_assets(
    eid: int,
    response: Response,
    skip: int = 0,
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[AssetResponse]:
    await _get_environment_or_404(db, eid, current_user.id)
    assets = await get_assets(db, eid, skip=skip, limit=limit)
    total = await count_assets(db, eid)
    response.headers["X-Total-Count"] = str(total)
    return [AssetResponse.model_validate(a) for a in assets]


@router.post(
    "/environments/{eid}/assets",
    response_model=AssetResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_asset_endpoint(
    eid: int,
    payload: AssetCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AssetResponse:
    await _get_environment_or_404(db, eid, current_user.id)
    await _validate_asset_building_scope(db, eid, payload)
    asset = await create_asset(db, environment_id=eid, **payload.model_dump())
    await invalidate("project_summary")
    return AssetResponse.model_validate(asset)


@router.get("/assets/{asset_id}", response_model=AssetResponse)
async def get_asset_endpoint(
    asset_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AssetResponse:
    asset = await _get_asset_or_404(db, asset_id, current_user.id)
    return AssetResponse.model_validate(asset)


@router.patch("/assets/{asset_id}", response_model=AssetResponse)
async def update_asset_endpoint(
    asset_id: int,
    payload: AssetUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AssetResponse:
    asset = await _get_asset_or_404(db, asset_id, current_user.id)
    if payload.building_id is not None:
        building = await get_building(db, payload.building_id)
        if building is None or building.environment_id != asset.environment_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Building not found",
            )
    updated = await save_asset(
        db, asset, payload.model_dump(exclude_none=True), user_id=current_user.id
    )
    await invalidate("project_summary")
    return AssetResponse.model_validate(updated)


@router.get("/assets/{asset_id}/parameters", response_model=ScopedParameters)
async def get_asset_parameters_endpoint(
    asset_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ScopedParameters:
    asset = await _get_asset_or_404(db, asset_id, current_user.id)
    parameters = await ConfigService.get_scope_map(db, scope="asset", scope_id=asset.id)
    return ScopedParameters(parameters=parameters)


@router.put("/assets/{asset_id}/parameters", response_model=ScopedParameters)
async def update_asset_parameters_endpoint(
    asset_id: int,
    payload: ScopedParameters,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ScopedParameters:
    asset = await _get_asset_or_404(db, asset_id, current_user.id)
    try:
        merged = await save_asset_parameters(
            db, asset, payload.parameters, user_id=current_user.id
        )
    except AssetSizeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    await invalidate("project_summary")
    return ScopedParameters(parameters=merged)


@router.delete("/assets/{asset_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_asset_endpoint(
    asset_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    asset = await _get_asset_or_404(db, asset_id, current_user.id)
    await delete_asset(db, asset)
    await invalidate("project_summary")
