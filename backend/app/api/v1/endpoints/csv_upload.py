"""CSV upload endpoints for demand profiles and PV generation data."""

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.repositories.building import get_building
from app.repositories.environment import get_environment
from app.services.csv_parser import (
    CSVParseResult,
    parse_demand_csv,
    parse_pv_generation_csv,
)

router = APIRouter(prefix="/csv", tags=["csv-upload"])

_MAX_FILE_SIZE = 50 * 1024 * 1024  # 50 MB


async def _verify_building_ownership(
    db: AsyncSession, building_id: int, user_id: int
) -> None:
    """Verify that the building exists and belongs to the user."""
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


@router.post("/demand-profile", response_model=CSVParseResult)
async def upload_demand_profile(
    file: UploadFile = File(..., description="Demand profile CSV file"),
    building_id: int | None = Query(
        default=None, description="Optional building ID to associate with"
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
    # Validate building ownership if provided
    if building_id is not None:
        await _verify_building_ownership(db, building_id, current_user.id)

    # Validate file type
    if file.content_type and file.content_type not in (
        "text/csv",
        "application/csv",
        "text/plain",
        "application/vnd.ms-excel",
        "application/octet-stream",
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file type: {file.content_type}. Expected CSV.",
        )

    # Read file content
    content = await file.read()

    if len(content) == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty.",
        )

    if len(content) > _MAX_FILE_SIZE:
        max_mb = _MAX_FILE_SIZE // (1024 * 1024)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"File too large. Maximum size is {max_mb} MB.",
        )

    try:
        result = parse_demand_csv(content, expected_hours=expected_hours)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    return result


@router.post("/pv-generation", response_model=CSVParseResult)
async def upload_pv_generation(
    file: UploadFile = File(..., description="PV generation CSV file"),
    building_id: int | None = Query(
        default=None, description="Optional building ID to associate with"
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
    # Validate building ownership if provided
    if building_id is not None:
        await _verify_building_ownership(db, building_id, current_user.id)

    # Validate file type
    if file.content_type and file.content_type not in (
        "text/csv",
        "application/csv",
        "text/plain",
        "application/vnd.ms-excel",
        "application/octet-stream",
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file type: {file.content_type}. Expected CSV.",
        )

    # Read file content
    content = await file.read()

    if len(content) == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty.",
        )

    if len(content) > _MAX_FILE_SIZE:
        max_mb = _MAX_FILE_SIZE // (1024 * 1024)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"File too large. Maximum size is {max_mb} MB.",
        )

    try:
        result = parse_pv_generation_csv(content, expected_hours=expected_hours)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    return result
