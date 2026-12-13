"""Application service for building demand and PV profile endpoints."""

from __future__ import annotations

import csv
import io
import math
import re
from collections.abc import Awaitable, Callable
from datetime import datetime

from fastapi import UploadFile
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
MAX_PROFILE_UPLOAD_BYTES = 20 * 1024 * 1024
UPLOAD_CHUNK_SIZE = 65_536
MIN_PROFILE_YEAR = 1900
MAX_PROFILE_YEAR = 2200
_DISALLOWED_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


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


class ProfileFileTooLargeError(BuildingProfileServiceError):
    """Raised when an uploaded profile exceeds the maximum allowed size."""

    status_code = 413


class InvalidProfileDataError(BuildingProfileServiceError):
    """Raised when CSV parsing, timestamp inference, or length validation fails."""

    status_code = 422


def _format_size_limit(max_bytes: int) -> str:
    mib = 1024 * 1024
    if max_bytes >= mib and max_bytes % mib == 0:
        return f"{max_bytes // mib} MiB"
    return f"{max_bytes} bytes"


async def read_bounded_profile_upload(
    file: UploadFile,
    *,
    max_bytes: int = MAX_PROFILE_UPLOAD_BYTES,
    chunk_size: int = UPLOAD_CHUNK_SIZE,
) -> bytes:
    """Read an uploaded CSV file in bounded chunks to prevent OOM DoS."""
    if max_bytes <= 0:
        raise ValueError("max_bytes must be > 0")
    if chunk_size <= 0:
        raise ValueError("chunk_size must be > 0")

    buf = bytearray()
    try:
        while True:
            chunk = await file.read(chunk_size)
            if not chunk:
                break
            buf.extend(chunk)
            if len(buf) > max_bytes:
                raise ProfileFileTooLargeError(
                    "Uploaded profile CSV exceeds maximum allowed size of "
                    f"{_format_size_limit(max_bytes)}"
                )
    finally:
        await file.close()
    return bytes(buf)


def _decode_and_validate_csv_text(content: bytes) -> str:
    if not content or not content.strip():
        raise InvalidProfileDataError("Uploaded CSV file is empty")
    if b"\x00" in content:
        raise InvalidProfileDataError("CSV file contains NUL bytes")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InvalidProfileDataError("Could not decode CSV file as UTF-8") from exc
    if not text.strip():
        raise InvalidProfileDataError("Uploaded CSV file is empty")
    if _DISALLOWED_CONTROL_CHAR_RE.search(text) is not None:
        raise InvalidProfileDataError("CSV file contains disallowed control characters")
    return text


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
    text = _decode_and_validate_csv_text(content)

    delimiter = ";" if text.count(";") > text.count(",") else ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    for row in reader:
        if not row:
            continue
        for value in row:
            cleaned = value.strip().strip('"').strip("'")
            for fmt in TIMESTAMP_FORMATS:
                try:
                    year = datetime.strptime(cleaned, fmt).year
                except ValueError:
                    continue
                if not (MIN_PROFILE_YEAR <= year <= MAX_PROFILE_YEAR):
                    raise InvalidProfileDataError(
                        f"Inferred profile year {year} must be between "
                        f"{MIN_PROFILE_YEAR} and {MAX_PROFILE_YEAR}"
                    )
                return year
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

    if len(content) > MAX_PROFILE_UPLOAD_BYTES:
        raise ProfileFileTooLargeError(
            "Uploaded profile CSV exceeds maximum allowed size of "
            f"{_format_size_limit(MAX_PROFILE_UPLOAD_BYTES)}"
        )
    _decode_and_validate_csv_text(content)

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

    validated_values: list[float] = []
    for raw_value in parsed.values:
        numeric = float(raw_value)
        if not math.isfinite(numeric):
            raise InvalidProfileDataError(
                "Profile values must all be finite numbers (NaN/Inf not allowed)"
            )
        if numeric < 0.0:
            raise InvalidProfileDataError("Profile values must be non-negative")
        validated_values.append(numeric)

    year = infer_profile_year(content)
    series = await upsert_building_timeseries(
        db,
        building_id=building_id,
        kind=kind,
        year=year,
        values=validated_values,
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
