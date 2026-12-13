from collections.abc import Sequence

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.building import Building
from app.models.lec import LEC
from app.schemas.lec import LECCreate, LECTopologies, LECUpdate

MAX_PAGE_LIMIT = 1000
_UPDATABLE_LEC_FIELDS: frozenset[str] = frozenset(
    {"name", "description", "transformer_capacity_kw"}
)


async def create_lec(db: AsyncSession, environment_id: int, data: LECCreate) -> LEC:
    """Create a LEC scoped to an environment."""
    lec = LEC(environment_id=environment_id, **data.model_dump())
    db.add(lec)
    await db.commit()
    await db.refresh(lec)
    return lec


async def get_lecs_by_environment(
    db: AsyncSession,
    environment_id: int,
    *,
    skip: int = 0,
    limit: int | None = None,
) -> list[LEC]:
    """List LECs in an environment in deterministic order with optional pagination."""
    stmt = (
        select(LEC)
        .where(LEC.environment_id == environment_id)
        .order_by(LEC.id)
        .offset(max(0, skip))
    )
    if limit is not None:
        stmt = stmt.limit(max(1, min(limit, MAX_PAGE_LIMIT)))
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def get_lec(
    db: AsyncSession,
    lec_id: int,
    *,
    environment_id: int | None = None,
) -> LEC | None:
    """Fetch a LEC by ID, optionally scoped to an environment."""
    stmt = select(LEC).where(LEC.id == lec_id)
    if environment_id is not None:
        stmt = stmt.where(LEC.environment_id == environment_id)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def update_lec(db: AsyncSession, lec: LEC, data: LECUpdate) -> LEC:
    """Update allowed mutable fields on a LEC."""
    for field, value in data.model_dump(exclude_unset=True).items():
        if field not in _UPDATABLE_LEC_FIELDS:
            raise ValueError(f"Unsupported or immutable LEC field: {field!r}")
        setattr(lec, field, value)
    await db.commit()
    await db.refresh(lec)
    return lec


async def update_lec_topologies(db: AsyncSession, lec: LEC, data: LECTopologies) -> LEC:
    """Replace topology definitions on a LEC."""
    lec.topologies = {
        key: [row.model_dump() for row in rows] for key, rows in data.topologies.items()
    }
    await db.commit()
    await db.refresh(lec)
    return lec


async def delete_lec(db: AsyncSession, lec: LEC) -> None:
    """Delete a LEC and commit the transaction."""
    await db.delete(lec)
    await db.commit()


async def assign_building_to_lec(
    db: AsyncSession,
    lec_id: int,
    building_id: int,
    *,
    environment_id: int | None = None,
) -> Building:
    """Assign a building to a LEC, enforcing same-environment isolation."""
    lec = await get_lec(db, lec_id, environment_id=environment_id)
    if lec is None:
        raise ValueError(f"LEC {lec_id} not found")

    result = await db.execute(
        select(Building).where(
            Building.id == building_id,
            Building.environment_id == lec.environment_id,
        )
    )
    building = result.scalar_one_or_none()
    if building is None:
        raise ValueError(
            f"Building {building_id} not found in environment {lec.environment_id}"
        )

    building.lec_id = lec_id
    await db.commit()
    await db.refresh(building)
    return building


async def unassign_building_from_lec(
    db: AsyncSession,
    lec_id: int,
    building_id: int,
    *,
    environment_id: int | None = None,
) -> None:
    """Clear lec_id on a building if it belongs to this LEC (and environment)."""
    stmt = update(Building).where(
        Building.id == building_id,
        Building.lec_id == lec_id,
    )
    if environment_id is not None:
        stmt = stmt.where(Building.environment_id == environment_id)
    await db.execute(stmt.values(lec_id=None))
    await db.commit()


async def get_lec_building_ids(
    db: AsyncSession,
    lec_id: int,
    *,
    environment_id: int | None = None,
) -> list[int]:
    """Return building IDs assigned to a LEC in deterministic order."""
    stmt = select(Building.id).where(Building.lec_id == lec_id)
    if environment_id is not None:
        stmt = stmt.where(Building.environment_id == environment_id)
    stmt = stmt.order_by(Building.id)
    result = await db.execute(stmt)
    return [int(bid) for bid in result.scalars().all()]


async def get_building_ids_by_lec_ids(
    db: AsyncSession,
    lec_ids: Sequence[int],
    *,
    environment_id: int | None = None,
) -> dict[int, list[int]]:
    """Return building IDs grouped by LEC ID in a single batched query."""
    valid_ids = list(dict.fromkeys(lid for lid in lec_ids if lid > 0))
    if not valid_ids:
        return {}

    grouped: dict[int, list[int]] = {lid: [] for lid in valid_ids}
    stmt = select(Building.lec_id, Building.id).where(Building.lec_id.in_(valid_ids))
    if environment_id is not None:
        stmt = stmt.where(Building.environment_id == environment_id)
    stmt = stmt.order_by(Building.lec_id, Building.id)

    result = await db.execute(stmt)
    for lec_id, building_id in result.all():
        if lec_id is not None:
            grouped[int(lec_id)].append(int(building_id))
    return grouped
