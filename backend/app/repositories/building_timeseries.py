from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.building_timeseries import BuildingTimeSeries
from app.models.enums import ProfileKind


async def upsert_building_timeseries(
    db: AsyncSession,
    *,
    building_id: int,
    kind: ProfileKind,
    year: int,
    values: list[float],
    cadence_minutes: int = 60,
    unit: str = "kW",
) -> BuildingTimeSeries:
    existing = await get_building_timeseries(
        db,
        building_id=building_id,
        kind=kind,
        year=year,
    )
    if existing is None:
        existing = BuildingTimeSeries(
            building_id=building_id,
            kind=kind,
            year=year,
            values=values,
            cadence_minutes=cadence_minutes,
            unit=unit,
            row_count=len(values),
        )
        db.add(existing)
    else:
        existing.values = values
        existing.cadence_minutes = cadence_minutes
        existing.unit = unit
        existing.row_count = len(values)

    await db.commit()
    await db.refresh(existing)
    return existing


async def get_building_timeseries(
    db: AsyncSession,
    *,
    building_id: int,
    kind: ProfileKind,
    year: int,
) -> BuildingTimeSeries | None:
    result = await db.execute(
        select(BuildingTimeSeries).where(
            BuildingTimeSeries.building_id == building_id,
            BuildingTimeSeries.kind == kind,
            BuildingTimeSeries.year == year,
        )
    )
    return result.scalar_one_or_none()


async def list_building_timeseries(
    db: AsyncSession,
    *,
    building_id: int,
) -> list[BuildingTimeSeries]:
    result = await db.execute(
        select(BuildingTimeSeries)
        .where(BuildingTimeSeries.building_id == building_id)
        .order_by(BuildingTimeSeries.year, BuildingTimeSeries.kind)
    )
    return list(result.scalars().all())


async def delete_building_timeseries(
    db: AsyncSession,
    *,
    building_id: int,
    kind: ProfileKind,
    year: int,
) -> bool:
    existing = await get_building_timeseries(
        db,
        building_id=building_id,
        kind=kind,
        year=year,
    )
    if existing is None:
        return False
    await db.delete(existing)
    await db.commit()
    return True
