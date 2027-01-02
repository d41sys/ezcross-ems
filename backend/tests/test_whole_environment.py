"""What counts an environment counts all of it, and not its first page."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Asset
from app.models.building import Building
from app.models.enums import AssetType, BuildingType
from app.repositories.asset import MAX_LIMIT, get_assets, get_assets_by_building
from app.repositories.building import get_buildings
from app.services.experiment_runner import _load_scoped_buildings

# More than the largest page.
MANY = MAX_LIMIT + 1


async def _fill(db: AsyncSession, environment_id: int) -> int:
    """Add MANY buildings, the first of which has MANY assets, and return its ID."""
    buildings = [
        Building(
            name=f"House {i}",
            building_type=BuildingType.RESIDENTIAL,
            floor_area_m2=100.0,
            environment_id=environment_id,
        )
        for i in range(MANY)
    ]
    db.add_all(buildings)
    await db.flush()
    db.add_all(
        Asset(
            name=f"PV {i}",
            asset_type=AssetType.SOLAR_PV,
            capacity_kw=1.0,
            environment_id=environment_id,
            building_id=buildings[0].id,
        )
        for i in range(MANY)
    )
    await db.commit()
    return buildings[0].id


async def test_all_is_read_unless_a_page_is_asked_for(
    db: AsyncSession, environment_id: int
) -> None:
    building_id = await _fill(db, environment_id)

    assert len(await get_buildings(db, environment_id)) == MANY
    assets = await get_assets(db, environment_id)
    assert len(assets) == MANY
    assert len(await get_assets_by_building(db, building_id)) == MANY

    page = await get_assets(db, environment_id, skip=MANY - 2, limit=50)
    assert [a.id for a in page] == [a.id for a in assets[-2:]]
    assert len(await get_assets(db, environment_id, limit=MANY)) == MAX_LIMIT


async def test_an_experiment_of_an_environment_is_of_all_its_buildings(
    db: AsyncSession, environment_id: int
) -> None:
    await _fill(db, environment_id)
    experiment = SimpleNamespace(
        id=1,
        environment_id=environment_id,
        lec_id=None,
        building_ids=None,
        optimization_scope="individual",
    )
    assert len(await _load_scoped_buildings(db, cast(Any, experiment))) == MANY
