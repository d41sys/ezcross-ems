from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.asset import Asset
from app.models.building import Building
from app.models.environment import Environment
from app.models.user import User
from app.services.import_export import export_assets_csv, export_buildings_csv

router = APIRouter(prefix="/environments/{eid}/export", tags=["import-export"])


async def _require_environment(eid: int, user: User, db: AsyncSession) -> Environment:
    r = await db.execute(
        select(Environment).where(Environment.id == eid, Environment.user_id == user.id)
    )
    e = r.scalar_one_or_none()
    if not e:
        raise HTTPException(404, "Environment not found")
    return e


@router.get("/assets.csv")
async def export_assets(
    eid: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    await _require_environment(eid, current_user, db)
    result = await db.execute(select(Asset).where(Asset.environment_id == eid))
    assets = [
        {
            "name": a.name,
            "asset_type": str(a.asset_type).split(".")[-1].lower(),
            "capacity_kw": a.capacity_kw,
            "efficiency": a.efficiency,
        }
        for a in result.scalars()
    ]
    csv_str = export_assets_csv(assets)  # type: ignore[arg-type]
    return Response(
        content=csv_str,
        media_type="text/csv",
        headers={
            "Content-Disposition": f"attachment; filename=environment-{eid}-assets.csv"
        },
    )


@router.get("/buildings.csv")
async def export_buildings(
    eid: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    await _require_environment(eid, current_user, db)
    result = await db.execute(select(Building).where(Building.environment_id == eid))
    buildings = [
        {
            "name": b.name,
            "building_type": str(b.building_type).split(".")[-1].lower(),
            "floor_area_m2": b.floor_area_m2,
            "construction_year": b.construction_year,
        }
        for b in result.scalars()
    ]
    csv_str = export_buildings_csv(buildings)  # type: ignore[arg-type]
    return Response(
        content=csv_str,
        media_type="text/csv",
        headers={
            "Content-Disposition": (
                f"attachment; filename=environment-{eid}-buildings.csv"
            )
        },
    )
