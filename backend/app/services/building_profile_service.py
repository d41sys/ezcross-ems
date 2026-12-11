"""Application service for building demand and PV profile endpoints."""

from __future__ import annotations

import csv
import io
from collections.abc import Awaitable, Callable
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.building import Building
from app.models.enums import ProfileKind
from app.repositories.building_timeseries import (
    delete_building_timeseries,
    list_building_timeseries,
    upsert_building_timeseries,
)
from app.schemas.comparison import BuildingProfileResponse, BuildingProfileSummary
from app.services import building_endpoint_service
from app.services.csv_parser import parse_demand_csv, parse_pv_generation_csv

SUPPORTED_CONTENT_TYPES = frozenset(
    {
        "text/csv",
        "application/csv",
        "text/plain",
        "application/vnd.ms-excel",
        "application/octet-stream",
    }
)
TIMESTAMP_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M",
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",
)
EXPECTED_HOURLY_VALUES = 8760
PREVIEW_LENGTH = 24


class BuildingProfileServiceError(Exception):
    """Base domain error raised by building profile operations."""

    status_code: int = 500

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class BuildingProfileNotFoundError(BuildingProfileServiceError):
    """Raised when a building or profile does not exist or is unauthorized."""

    status_code = 404


class UnsupportedProfileFileTypeError(BuildingProfileServiceError):
    """Raised when an uploaded profile has an unsupported MIME content type."""

    status_code = 400


class InvalidProfileDataError(BuildingProfileServiceError):
    """Raised when CSV parsing, timestamp inference, or length validation fails."""

    status_code = 422


async def get_owned_building(
    db: AsyncSession,
    *,
    building_id: int,
    user_id: int,
) -> Building:
    try:
        return await building_endpoint_service.get_owned_building(
            db, building_id=building_id, user_id=user_id
        )
    except building_endpoint_service.BuildingNotFoundError as exc:
        raise BuildingProfileNotFoundError(exc.detail) from exc


def validate_content_type(content_type: str | None) -> None:
    if content_type and content_type not in SUPPORTED_CONTENT_TYPES:
        raise UnsupportedProfileFileTypeError("Unsupported file type")


def infer_profile_year(content: bytes) -> int:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InvalidProfileDataError("Could not decode CSV file as UTF-8") from exc

    delimiter = ";" if text.count(";") > text.count(",") else ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    for row in reader:
        if not row:
            continue
        for value in row:
            cleaned = value.strip().strip('"').strip("'")
            for fmt in TIMESTAMP_FORMATS:
                try:
                    return datetime.strptime(cleaned, fmt).year
                except ValueError:
                    continue
    raise InvalidProfileDataError("Could not infer profile year from CSV timestamps")


def build_preview(values: list[float]) -> list[float]:
    return [float(value) for value in values[:PREVIEW_LENGTH]]


async def upload_profile(
    db: AsyncSession,
    *,
    building_id: int,
    user_id: int,
    kind: ProfileKind,
    content_type: str | None,
    read_content: Callable[[], Awaitable[bytes]],
) -> BuildingProfileResponse:
    await get_owned_building(db, building_id=building_id, user_id=user_id)
    validate_content_type(content_type)
    content = await read_content()

    try:
        if kind == ProfileKind.DEMAND:
            parsed = parse_demand_csv(content, expected_hours=EXPECTED_HOURLY_VALUES)
            length_detail = "Demand profile must contain exactly 8760 hourly values"
        else:
            parsed = parse_pv_generation_csv(
                content, expected_hours=EXPECTED_HOURLY_VALUES
            )
            length_detail = "PV profile must contain exactly 8760 hourly values"
    except ValueError as exc:
        raise InvalidProfileDataError(str(exc)) from exc

    if len(parsed.values) != EXPECTED_HOURLY_VALUES:
        raise InvalidProfileDataError(length_detail)

    year = infer_profile_year(content)
    series = await upsert_building_timeseries(
        db,
        building_id=building_id,
        kind=kind,
        year=year,
        values=[float(value) for value in parsed.values],
    )
    return BuildingProfileResponse(
        kind=series.kind,
        year=series.year,
        row_count=series.row_count,
        preview=build_preview(series.values),
    )


async def list_profiles(
    db: AsyncSession,
    *,
    building_id: int,
    user_id: int,
) -> list[BuildingProfileSummary]:
    await get_owned_building(db, building_id=building_id, user_id=user_id)
    profiles = await list_building_timeseries(db, building_id=building_id)
    return [
        BuildingProfileSummary(
            kind=profile.kind,
            year=profile.year,
            row_count=profile.row_count,
        )
        for profile in profiles
    ]


async def delete_profile(
    db: AsyncSession,
    *,
    building_id: int,
    user_id: int,
    kind: ProfileKind,
    year: int,
) -> None:
    await get_owned_building(db, building_id=building_id, user_id=user_id)
    deleted = await delete_building_timeseries(
        db,
        building_id=building_id,
        kind=kind,
        year=year,
    )
    if not deleted:
        raise BuildingProfileNotFoundError("Profile not found")
