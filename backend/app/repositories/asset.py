from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Asset
from app.models.enums import AssetType


async def get_assets(
    db: AsyncSession, environment_id: int, skip: int = 0, limit: int = 50
) -> list[Asset]:
    result = await db.execute(
        select(Asset)
        .where(Asset.environment_id == environment_id)
        .offset(skip)
        .limit(limit)
    )
    return list(result.scalars().all())


async def get_assets_by_building(
    db: AsyncSession, building_id: int, skip: int = 0, limit: int = 50
) -> list[Asset]:
    result = await db.execute(
        select(Asset).where(Asset.building_id == building_id).offset(skip).limit(limit)
    )
    return list(result.scalars().all())


async def count_assets(db: AsyncSession, environment_id: int) -> int:
    result = await db.execute(
        select(func.count())
        .select_from(Asset)
        .where(Asset.environment_id == environment_id)
    )
    return result.scalar_one()


async def get_asset(db: AsyncSession, asset_id: int) -> Asset | None:
    result = await db.execute(select(Asset).where(Asset.id == asset_id))
    return result.scalar_one_or_none()


async def create_asset(
    db: AsyncSession, environment_id: int, **kwargs: object
) -> Asset:
    # Convert asset_type string to enum if needed
    if "asset_type" in kwargs and isinstance(kwargs["asset_type"], str):
        kwargs["asset_type"] = AssetType(kwargs["asset_type"])
    # The column attribute is metadata_ but callers pass "metadata"
    if "metadata" in kwargs:
        kwargs["metadata_"] = kwargs.pop("metadata")
    asset = Asset(environment_id=environment_id, **kwargs)
    db.add(asset)
    await db.commit()
    await db.refresh(asset)
    return asset


async def update_asset(db: AsyncSession, asset: Asset, **kwargs: object) -> Asset:
    if "metadata" in kwargs:
        kwargs["metadata_"] = kwargs.pop("metadata")
    for k, v in kwargs.items():
        if v is not None:
            setattr(asset, k, v)
    await db.commit()
    await db.refresh(asset)
    return asset


async def delete_asset(db: AsyncSession, asset: Asset) -> None:
    await db.delete(asset)
    await db.commit()
