from __future__ import annotations

import csv
import io
from datetime import datetime

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.building import Building
from app.models.enums import ProfileKind
from app.models.user import User
from app.repositories.building import get_building
from app.repositories.building_timeseries import (
    delete_building_timeseries,
    list_building_timeseries,
    upsert_building_timeseries,
)
from app.repositories.environment import get_environment
from app.schemas.comparison import BuildingProfileResponse, BuildingProfileSummary
from app.services.csv_parser import parse_demand_csv, parse_pv_generation_csv

router = APIRouter(tags=["building-profiles"])

_SUPPORTED_CONTENT_TYPES = {
    "text/csv",
    "application/csv",
    "text/plain",
    "application/vnd.ms-excel",
    "application/octet-stream",
}
_TIMESTAMP_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M",
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",
)


async def _get_building_or_404(
    db: AsyncSession,
    building_id: int,
    user_id: int,
) -> Building:
    building = await get_building(db, building_id)
    if building is None:
        raise HTTPException(status_code=404, detail="Building not found")
    environment = await get_environment(db, building.environment_id)
    if environment is None or environment.user_id != user_id:
        raise HTTPException(status_code=404, detail="Building not found")
    return building


def _infer_year(content: bytes) -> int:
    text = content.decode("utf-8-sig")
    delimiter = ";" if text.count(";") > text.count(",") else ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    for row in reader:
        if not row:
            continue
        for value in row:
            cleaned = value.strip().strip('"').strip("'")
            for fmt in _TIMESTAMP_FORMATS:
                try:
                    return datetime.strptime(cleaned, fmt).year
                except ValueError:
                    continue
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail="Could not infer profile year from CSV timestamps",
    )


def _preview(values: list[float]) -> list[float]:
    return [float(value) for value in values[:24]]


@router.post(
    "/buildings/{building_id}/profiles/demand",
    response_model=BuildingProfileResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_demand_profile(
    building_id: int,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BuildingProfileResponse:
    await _get_building_or_404(db, building_id, current_user.id)
    if file.content_type and file.content_type not in _SUPPORTED_CONTENT_TYPES:
        raise HTTPException(status_code=400, detail="Unsupported file type")
    content = await file.read()
    parsed = parse_demand_csv(content, expected_hours=8760)
    if len(parsed.values) != 8760:
        raise HTTPException(
            status_code=422,
            detail="Demand profile must contain exactly 8760 hourly values",
        )
    year = _infer_year(content)
    series = await upsert_building_timeseries(
        db,
        building_id=building_id,
        kind=ProfileKind.DEMAND,
        year=year,
        values=[float(value) for value in parsed.values],
    )
    return BuildingProfileResponse(
        kind=series.kind,
        year=series.year,
        row_count=series.row_count,
        preview=_preview(series.values),
    )


@router.post(
    "/buildings/{building_id}/profiles/pv",
    response_model=BuildingProfileResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_pv_profile(
    building_id: int,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BuildingProfileResponse:
    await _get_building_or_404(db, building_id, current_user.id)
    if file.content_type and file.content_type not in _SUPPORTED_CONTENT_TYPES:
        raise HTTPException(status_code=400, detail="Unsupported file type")
    content = await file.read()
    parsed = parse_pv_generation_csv(content, expected_hours=8760)
    if len(parsed.values) != 8760:
        raise HTTPException(
            status_code=422, detail="PV profile must contain exactly 8760 hourly values"
        )
    year = _infer_year(content)
    series = await upsert_building_timeseries(
        db,
        building_id=building_id,
        kind=ProfileKind.PV,
        year=year,
        values=[float(value) for value in parsed.values],
    )
    return BuildingProfileResponse(
        kind=series.kind,
        year=series.year,
        row_count=series.row_count,
        preview=_preview(series.values),
    )


@router.get(
    "/buildings/{building_id}/profiles",
    response_model=list[BuildingProfileSummary],
)
async def list_profiles(
    building_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[BuildingProfileSummary]:
    await _get_building_or_404(db, building_id, current_user.id)
    profiles = await list_building_timeseries(db, building_id=building_id)
    return [
        BuildingProfileSummary(
            kind=profile.kind,
            year=profile.year,
            row_count=profile.row_count,
        )
        for profile in profiles
    ]


@router.delete(
    "/buildings/{building_id}/profiles/{kind}/{year}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_profile(
    building_id: int,
    kind: ProfileKind,
    year: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    await _get_building_or_404(db, building_id, current_user.id)
    deleted = await delete_building_timeseries(
        db,
        building_id=building_id,
        kind=kind,
        year=year,
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="Profile not found")
