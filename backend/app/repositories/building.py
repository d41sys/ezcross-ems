from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.building import Building


async def get_buildings_by_lec_id(db: AsyncSession, lec_id: int) -> list[Building]:
    """Get buildings in a specific LEC."""
    result = await db.execute(select(Building).where(Building.lec_id == lec_id))
    return list(result.scalars().all())


async def get_buildings_by_ids(
    db: AsyncSession, building_ids: list[int]
) -> list[Building]:
    """Get buildings by their IDs."""
    if not building_ids:
        return []
    result = await db.execute(select(Building).where(Building.id.in_(building_ids)))
    return list(result.scalars().all())


async def get_buildings(
    db: AsyncSession,
    environment_id: int,
    skip: int = 0,
    limit: int = 50,
    ids: list[int] | None = None,
) -> list[Building]:
    query = select(Building).where(Building.environment_id == environment_id)
    if ids:
        query = query.where(Building.id.in_(ids))
    else:
        query = query.offset(skip).limit(limit)
    result = await db.execute(query)
    return list(result.scalars().all())


async def count_buildings(db: AsyncSession, environment_id: int) -> int:
    result = await db.execute(
        select(func.count())
        .select_from(Building)
        .where(Building.environment_id == environment_id)
    )
    return result.scalar_one()


async def get_building(db: AsyncSession, building_id: int) -> Building | None:
    result = await db.execute(select(Building).where(Building.id == building_id))
    return result.scalar_one_or_none()


async def create_building(
    db: AsyncSession, environment_id: int, **kwargs: object
) -> Building:
    building = Building(environment_id=environment_id, **kwargs)
    db.add(building)
    await db.commit()
    await db.refresh(building)
    return building


async def update_building(
    db: AsyncSession, building: Building, **kwargs: object
) -> Building:
    for k, v in kwargs.items():
        if v is not None:
            setattr(building, k, v)
    await db.commit()
    await db.refresh(building)
    return building


async def delete_building(db: AsyncSession, building: Building) -> None:
    await db.delete(building)
    await db.commit()


async def set_energy_hub(db: AsyncSession, building_id: int) -> Building:
    """Set this building as the only energy hub in its LEC."""
    result = await db.execute(select(Building).where(Building.id == building_id))
    building = result.scalar_one()
    if building.lec_id is not None:
        # Demote all other hubs in the same LEC
        await db.execute(
            update(Building)
            .where(Building.lec_id == building.lec_id, Building.id != building_id)
            .values(is_energy_hub=False)
        )
    building.is_energy_hub = True
    await db.commit()
    await db.refresh(building)
    return building
