"""CSV upload endpoints for demand profiles and PV generation data."""

from __future__ import annotations

import csv
import math
from collections.abc import Callable
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.repositories import workspace_repository
from app.repositories.building import get_building
from app.repositories.environment import get_environment
from app.services.csv_parser import (
    CSVParseResult,
    parse_demand_csv,
    parse_pv_generation_csv,
)

router = APIRouter(prefix="/csv", tags=["csv-upload"])

_MAX_FILE_SIZE = 50 * 1024 * 1024  # 50 MB
_READ_CHUNK_SIZE = 1024 * 1024  # 1 MB
_ALLOWED_CONTENT_TYPES = frozenset(
    {
        "text/csv",
        "application/csv",
        "text/plain",
        "application/vnd.ms-excel",
        "application/octet-stream",
    }
)
_ALLOWED_EXTENSIONS = frozenset({"", ".csv", ".txt", ".tsv"})
_FORMULA_PREFIXES = ("=", "@", "\t", "\r")
_SIGNED_PREFIXES = ("+", "-")


async def _verify_building_ownership(
    db: AsyncSession, building_id: int, user_id: int
) -> None:
    """Verify that the building exists and belongs to the user's tenant scope."""
    building = await get_building(db, building_id)
    if building is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Building not found"
        )
    project = await get_environment(db, building.environment_id)
    if project is None or project.user_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Building not found"
        )
    if project.workspace_id is not None:
        member = await workspace_repository.get_member(
            db, project.workspace_id, user_id
        )
        if member is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Building not found"
            )


def _has_disallowed_control_chars(text: str) -> bool:
    return any(
        (ord(ch) < 32 and ch not in ("\t", "\n", "\r")) or ord(ch) == 127 for ch in text
    )


def _is_plain_finite_number(text: str) -> bool:
    try:
        return math.isfinite(float(text.replace(",", ".")))
    except ValueError:
        return False


def _sanitize_csv_text(text: str) -> str:
    cleaned = "".join(
        ch for ch in text if not ((ord(ch) < 32 and ch != "\t") or ord(ch) == 127)
    )
    if not cleaned:
        return cleaned
    probe = cleaned.lstrip(" ")
    if probe.startswith(_FORMULA_PREFIXES):
        return f"'{cleaned}"
    if probe.startswith(_SIGNED_PREFIXES) and not _is_plain_finite_number(probe):
        return f"'{cleaned}"
    return cleaned


def _sanitize_preview(
    preview: list[dict[str, object]],
) -> list[dict[str, object]]:
    sanitized: list[dict[str, object]] = []
    for row in preview:
        clean_row: dict[str, object] = {}
        for key, value in row.items():
            clean_key = _sanitize_csv_text(key)
            clean_val: object = (
                _sanitize_csv_text(value) if isinstance(value, str) else value
            )
            clean_row[clean_key] = clean_val
        sanitized.append(clean_row)
    return sanitized


def _validate_upload_metadata(file: UploadFile) -> None:
    if file.filename is not None:
        if "\x00" in file.filename or any(
            ord(ch) < 32 or ord(ch) == 127 for ch in file.filename
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid filename.",
            )
        ext = Path(file.filename).suffix.lower()
        if ext not in _ALLOWED_EXTENSIONS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported file extension: '{ext}'. Expected CSV.",
            )

    if file.content_type:
        media_type = file.content_type.split(";", 1)[0].strip().lower()
        if media_type and media_type not in _ALLOWED_CONTENT_TYPES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported file type: {file.content_type}. Expected CSV.",
            )


async def _read_bounded_csv_bytes(file: UploadFile) -> bytes:
    """Stream-read an uploaded CSV up to _MAX_FILE_SIZE bytes and validate text hygiene."""
    _validate_upload_metadata(file)

    chunks: list[bytes] = []
    total = 0
    try:
        while True:
            chunk = await file.read(_READ_CHUNK_SIZE)
            if not chunk:
                break
            total += len(chunk)
            if total > _MAX_FILE_SIZE:
                max_mb = _MAX_FILE_SIZE // (1024 * 1024)
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail=f"File too large. Maximum size is {max_mb} MB.",
                )
            chunks.append(chunk)
    finally:
        await file.close()

    content = b"".join(chunks)
    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty.",
        )

    if b"\x00" in content:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="CSV file contains NUL bytes.",
        )

    try:
        decoded = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="CSV file must be valid UTF-8 encoded text.",
        ) from exc

    if _has_disallowed_control_chars(decoded):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="CSV file contains disallowed control characters.",
        )

    return content


async def _parse_and_validate_csv(
    content: bytes,
    *,
    parser: Callable[..., CSVParseResult],
    expected_hours: int,
) -> CSVParseResult:
    try:
        result = await run_in_threadpool(parser, content, expected_hours=expected_hours)
    except (ValueError, csv.Error) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc) or "Malformed CSV content.",
        ) from exc

    if any(not math.isfinite(val) or val < 0 for val in result.values):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="CSV contains non-finite or negative numeric values.",
        )

    return result.model_copy(update={"preview": _sanitize_preview(result.preview)})


@router.post("/demand-profile", response_model=CSVParseResult)
async def upload_demand_profile(
    file: UploadFile = File(..., description="Demand profile CSV file"),
    building_id: int | None = Query(
        default=None, ge=1, description="Optional building ID to associate with"
    ),
    expected_hours: int = Query(
        default=8760, ge=24, le=8784, description="Expected number of hourly values"
    ),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> CSVParseResult:
    """Parse a demand profile CSV (TROEF format).

    Accepts CSV files with hourly or 15-minute resolution.
    Auto-detects delimiter (comma or semicolon), timestamp column, and value column.
    15-minute data is resampled to hourly by averaging groups of 4.

    Returns parsed values, detected resolution, row count, and a 24-row preview.
    """
    if building_id is not None:
        await _verify_building_ownership(db, building_id, current_user.id)

    content = await _read_bounded_csv_bytes(file)
    return await _parse_and_validate_csv(
        content,
        parser=parse_demand_csv,
        expected_hours=expected_hours,
    )


@router.post("/pv-generation", response_model=CSVParseResult)
async def upload_pv_generation(
    file: UploadFile = File(..., description="PV generation CSV file"),
    building_id: int | None = Query(
        default=None, ge=1, description="Optional building ID to associate with"
    ),
    expected_hours: int = Query(
        default=8760, ge=24, le=8784, description="Expected number of hourly values"
    ),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> CSVParseResult:
    """Parse a PV generation CSV file.

    Accepts CSV files with hourly or 15-minute resolution.
    Auto-detects delimiter (comma or semicolon), timestamp column, and value column.
    15-minute data is resampled to hourly by averaging groups of 4.

    Returns parsed values, detected resolution, row count, and a 24-row preview.
    """
    if building_id is not None:
        await _verify_building_ownership(db, building_id, current_user.id)

    content = await _read_bounded_csv_bytes(file)
    return await _parse_and_validate_csv(
        content,
        parser=parse_pv_generation_csv,
        expected_hours=expected_hours,
    )
