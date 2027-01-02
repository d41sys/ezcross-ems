import math
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.building_timeseries import BuildingTimeSeries
from app.models.enums import ProfileKind

MAX_PAGE_LIMIT = 1000
_MIN_YEAR = 1900
_MAX_YEAR = 2200
_MAX_CADENCE_MINUTES = 1440
_MAX_UNIT_LENGTH = 16


def _validate_timeseries_inputs(
    *,
    year: int,
    values: Sequence[float],
    cadence_minutes: int,
    unit: str,
) -> tuple[list[float], str]:
    """Validate timeseries payload before writing to JSONB and metadata columns."""
    if not (_MIN_YEAR <= year <= _MAX_YEAR):
        raise ValueError(f"year must be between {_MIN_YEAR} and {_MAX_YEAR}")
    if not (1 <= cadence_minutes <= _MAX_CADENCE_MINUTES):
        raise ValueError(
            f"cadence_minutes must be between 1 and {_MAX_CADENCE_MINUTES}"
        )

    cleaned_unit = unit.strip()
    if not cleaned_unit or len(cleaned_unit) > _MAX_UNIT_LENGTH:
        raise ValueError(
            f"unit must be 1..{_MAX_UNIT_LENGTH} non-whitespace characters"
        )

    cleaned_values: list[float] = []
    for raw in values:
        val = float(raw)
        if not math.isfinite(val):
            raise ValueError("timeseries values must all be finite numbers")
        cleaned_values.append(val)

    return cleaned_values, cleaned_unit


async def upsert_building_timeseries(
    db: AsyncSession,
    *,
    building_id: int,
    kind: ProfileKind,
    year: int,
    values: Sequence[float],
    cadence_minutes: int = 60,
    unit: str = "kW",
) -> BuildingTimeSeries:
    """Insert or update a building's timeseries profile for a given kind and year."""
    cleaned_values, cleaned_unit = _validate_timeseries_inputs(
        year=year,
        values=values,
        cadence_minutes=cadence_minutes,
        unit=unit,
    )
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
            values=cleaned_values,
            cadence_minutes=cadence_minutes,
            unit=cleaned_unit,
            row_count=len(cleaned_values),
        )
        db.add(existing)
    else:
        existing.values = cleaned_values
        existing.cadence_minutes = cadence_minutes
        existing.unit = cleaned_unit
        existing.row_count = len(cleaned_values)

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
    """Fetch a single building timeseries profile by natural key."""
    result = await db.execute(
        select(BuildingTimeSeries).where(
            BuildingTimeSeries.building_id == building_id,
            BuildingTimeSeries.kind == kind,
            BuildingTimeSeries.year == year,
        )
    )
    return result.scalar_one_or_none()


async def get_buildings_timeseries_batch(
    db: AsyncSession,
    *,
    building_ids: Sequence[int],
    year: int,
    kinds: Sequence[ProfileKind] = (ProfileKind.DEMAND, ProfileKind.PV),
) -> dict[tuple[int, ProfileKind], BuildingTimeSeries]:
    """Batch-fetch timeseries profiles for multiple buildings and kinds in one query."""
    unique_ids = list(dict.fromkeys(bid for bid in building_ids if bid > 0))
    unique_kinds = list(dict.fromkeys(kinds))
    if not unique_ids or not unique_kinds:
        return {}

    result = await db.execute(
        select(BuildingTimeSeries).where(
            BuildingTimeSeries.building_id.in_(unique_ids),
            BuildingTimeSeries.year == year,
            BuildingTimeSeries.kind.in_(unique_kinds),
        )
    )
    return {(row.building_id, row.kind): row for row in result.scalars().all()}


async def get_newest_building_profiles(
    db: AsyncSession,
    *,
    building_ids: Sequence[int],
) -> dict[tuple[int, ProfileKind], tuple[int, list[float]]]:
    """Year and values of the newest profile of each building and kind."""
    unique_ids = list(dict.fromkeys(bid for bid in building_ids if bid > 0))
    if not unique_ids:
        return {}

    result = await db.execute(
        select(
            BuildingTimeSeries.building_id,
            BuildingTimeSeries.kind,
            BuildingTimeSeries.year,
            BuildingTimeSeries.values,
        )
        .ext(distinct_on(BuildingTimeSeries.building_id, BuildingTimeSeries.kind))
        .where(BuildingTimeSeries.building_id.in_(unique_ids))
        .order_by(
            BuildingTimeSeries.building_id,
            BuildingTimeSeries.kind,
            BuildingTimeSeries.year.desc(),
        )
    )
    return {
        (building_id, kind): (year, values)
        for building_id, kind, year, values in result.all()
    }


async def get_buildings_profile_years(
    db: AsyncSession,
    *,
    building_ids: Sequence[int],
) -> dict[tuple[int, ProfileKind], list[int]]:
    """Years each building has a stored profile for, per kind, without the values."""
    unique_ids = list(dict.fromkeys(bid for bid in building_ids if bid > 0))
    if not unique_ids:
        return {}

    result = await db.execute(
        select(
            BuildingTimeSeries.building_id,
            BuildingTimeSeries.kind,
            BuildingTimeSeries.year,
        )
        .where(BuildingTimeSeries.building_id.in_(unique_ids))
        .order_by(BuildingTimeSeries.year)
    )
    years: dict[tuple[int, ProfileKind], list[int]] = {}
    for building_id, kind, year in result.all():
        years.setdefault((building_id, kind), []).append(year)
    return years


async def list_building_timeseries(
    db: AsyncSession,
    *,
    building_id: int,
    skip: int = 0,
    limit: int | None = None,
) -> list[BuildingTimeSeries]:
    """List timeseries profiles for a building in deterministic order."""
    stmt = (
        select(BuildingTimeSeries)
        .where(BuildingTimeSeries.building_id == building_id)
        .order_by(
            BuildingTimeSeries.year,
            BuildingTimeSeries.kind,
            BuildingTimeSeries.id,
        )
        .offset(max(0, skip))
    )
    if limit is not None:
        stmt = stmt.limit(max(1, min(limit, MAX_PAGE_LIMIT)))
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def delete_building_timeseries(
    db: AsyncSession,
    *,
    building_id: int,
    kind: ProfileKind,
    year: int,
) -> bool:
    """Delete a building timeseries profile if present; return whether one existed."""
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
