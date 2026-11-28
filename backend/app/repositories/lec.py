from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.building import Building
from app.models.lec import LEC
from app.schemas.lec import LECCreate, LECTopologies, LECUpdate


async def create_lec(db: AsyncSession, environment_id: int, data: LECCreate) -> LEC:
    lec = LEC(environment_id=environment_id, **data.model_dump())
    db.add(lec)
    await db.commit()
    await db.refresh(lec)
    return lec


async def get_lecs_by_environment(db: AsyncSession, environment_id: int) -> list[LEC]:
    result = await db.execute(select(LEC).where(LEC.environment_id == environment_id))
    return list(result.scalars().all())


async def get_lec(db: AsyncSession, lec_id: int) -> LEC | None:
    result = await db.execute(select(LEC).where(LEC.id == lec_id))
    return result.scalar_one_or_none()


async def update_lec(db: AsyncSession, lec: LEC, data: LECUpdate) -> LEC:
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(lec, field, value)
    await db.commit()
    await db.refresh(lec)
    return lec


async def update_lec_topologies(db: AsyncSession, lec: LEC, data: LECTopologies) -> LEC:
    lec.topologies = {
        key: [row.model_dump() for row in rows] for key, rows in data.topologies.items()
    }
    await db.commit()
    await db.refresh(lec)
    return lec


async def delete_lec(db: AsyncSession, lec: LEC) -> None:
    await db.delete(lec)
    await db.commit()


async def assign_building_to_lec(
    db: AsyncSession, lec_id: int, building_id: int
) -> Building:
    """Assign a building to a LEC by setting building.lec_id."""
    result = await db.execute(select(Building).where(Building.id == building_id))
    building = result.scalar_one()
    building.lec_id = lec_id
    await db.commit()
    await db.refresh(building)
    return building


async def unassign_building_from_lec(
    db: AsyncSession, lec_id: int, building_id: int
) -> None:
    """Clear lec_id on building if it belongs to this LEC."""
    await db.execute(
        update(Building)
        .where(Building.id == building_id, Building.lec_id == lec_id)
        .values(lec_id=None)
    )
    await db.commit()


async def get_lec_building_ids(db: AsyncSession, lec_id: int) -> list[int]:
    result = await db.execute(select(Building.id).where(Building.lec_id == lec_id))
    return list(result.scalars().all())
