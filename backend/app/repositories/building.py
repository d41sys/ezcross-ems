from collections.abc import Sequence

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.building import Building

MAX_PAGE_LIMIT = 1000

_MUTABLE_BUILDING_FIELDS: frozenset[str] = frozenset(
    {
        "name",
        "building_type",
        "floor_area_m2",
        "num_floors",
        "construction_year",
        "height_m",
        "latitude",
        "longitude",
        "is_energy_hub",
        "connected_to_network",
        "heating_demand_kwh_m2_yr",
        "cooling_demand_kwh_m2_yr",
        "electricity_demand_kwh_m2_yr",
        "metadata_",
        "lec_id",
    }
)


def _normalize_building_fields(kwargs: dict[str, object]) -> dict[str, object]:
    """Validate and normalize building column kwargs against the mutable allowlist."""
    if "metadata" in kwargs and "metadata_" in kwargs:
        raise ValueError("Cannot specify both 'metadata' and 'metadata_'")

    normalized: dict[str, object] = {}
    for key, value in kwargs.items():
        mapped_key = "metadata_" if key == "metadata" else key
        if mapped_key not in _MUTABLE_BUILDING_FIELDS:
            raise ValueError(f"Unsupported or immutable building field: {key!r}")
        normalized[mapped_key] = value
    return normalized


async def get_buildings_by_lec_id(
    db: AsyncSession,
    lec_id: int,
    *,
    environment_id: int | None = None,
) -> list[Building]:
    """Get buildings in a specific LEC, optionally scoped to an environment."""
    stmt = select(Building).where(Building.lec_id == lec_id)
    if environment_id is not None:
        stmt = stmt.where(Building.environment_id == environment_id)
    stmt = stmt.order_by(Building.id)
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def get_buildings_by_ids(
    db: AsyncSession,
    building_ids: Sequence[int],
    *,
    environment_id: int | None = None,
) -> list[Building]:
    """Get buildings by their IDs, short-circuiting empty collections."""
    unique_ids = list(dict.fromkeys(building_ids))
    if not unique_ids:
        return []
    stmt = select(Building).where(Building.id.in_(unique_ids))
    if environment_id is not None:
        stmt = stmt.where(Building.environment_id == environment_id)
    stmt = stmt.order_by(Building.id)
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def get_buildings(
    db: AsyncSession,
    environment_id: int,
    skip: int = 0,
    limit: int | None = None,
    ids: Sequence[int] | None = None,
) -> list[Building]:
    """List the buildings in an environment: all of them, a page, or those with these IDs."""
    query = select(Building).where(Building.environment_id == environment_id)
    if ids:
        unique_ids = list(dict.fromkeys(ids))
        query = query.where(Building.id.in_(unique_ids)).order_by(Building.id)
    else:
        query = query.order_by(Building.id).offset(max(0, skip))
        if limit is not None:
            query = query.limit(max(1, min(limit, MAX_PAGE_LIMIT)))
    result = await db.execute(query)
    return list(result.scalars().all())


async def count_buildings(
    db: AsyncSession, environment_id: int, *, lec_id: int | None = None
) -> int:
    """Count the buildings of an environment, or of one of its communities."""
    stmt = (
        select(func.count())
        .select_from(Building)
        .where(Building.environment_id == environment_id)
    )
    if lec_id is not None:
        stmt = stmt.where(Building.lec_id == lec_id)
    result = await db.execute(stmt)
    return int(result.scalar_one())


async def get_building(
    db: AsyncSession,
    building_id: int,
    *,
    environment_id: int | None = None,
) -> Building | None:
    """Fetch a single building by ID, optionally scoped to an environment."""
    stmt = select(Building).where(Building.id == building_id)
    if environment_id is not None:
        stmt = stmt.where(Building.environment_id == environment_id)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def create_building(
    db: AsyncSession, environment_id: int, **kwargs: object
) -> Building:
    """Create a building within an environment using validated fields."""
    fields = _normalize_building_fields(kwargs)
    building = Building(environment_id=environment_id, **fields)
    db.add(building)
    await db.commit()
    await db.refresh(building)
    return building


async def update_building(
    db: AsyncSession, building: Building, **kwargs: object
) -> Building:
    """Update non-None mutable fields on an existing building."""
    fields = _normalize_building_fields(kwargs)
    for key, value in fields.items():
        if value is not None:
            setattr(building, key, value)
    await db.commit()
    await db.refresh(building)
    return building


async def delete_building(db: AsyncSession, building: Building) -> None:
    """Delete a building and commit the transaction."""
    await db.delete(building)
    await db.commit()


async def set_energy_hub(
    db: AsyncSession,
    building_id: int,
    *,
    environment_id: int | None = None,
) -> Building:
    """Set this building as the only energy hub in its LEC within its environment."""
    building = await get_building(db, building_id, environment_id=environment_id)
    if building is None:
        raise ValueError(f"Building {building_id} not found")

    if building.lec_id is not None:
        # Demote all other hubs in the same LEC and environment.
        await db.execute(
            update(Building)
            .where(
                Building.lec_id == building.lec_id,
                Building.environment_id == building.environment_id,
                Building.id != building_id,
            )
            .values(is_energy_hub=False)
        )
    building.is_energy_hub = True
    await db.commit()
    await db.refresh(building)
    return building
