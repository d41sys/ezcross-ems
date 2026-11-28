from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from tempfile import gettempdir
from typing import Literal

from fastapi import HTTPException, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.environment import get_environment, update_environment
from app.services.csv_parser import parse_demand_csv, parse_pv_generation_csv

StoredUploadKind = Literal["demand", "production", "building-parameter"]

_MAX_FILE_SIZE = 50 * 1024 * 1024
_STORAGE_ROOT = Path(gettempdir()) / "digires-environment-files"


def _validate_csv_upload(file: UploadFile) -> None:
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


async def store_environment_input_file(
    *,
    environment_id: int,
    category: StoredUploadKind,
    upload: UploadFile,
    db: AsyncSession,
) -> dict[str, str]:
    """Store an uploaded CSV to disk and track it in environment.metadata_.

    Returns dict with keys: fileName, filePath, category, uploadedAt.
    """
    _validate_csv_upload(upload)
    content = await upload.read()

    if len(content) == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty.",
        )

    if len(content) > _MAX_FILE_SIZE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File too large. Maximum size is 50 MB.",
        )

    if category == "demand":
        parse_demand_csv(content)
        filename = f"{environment_id}_demand.csv"
    elif category == "production":
        parse_pv_generation_csv(content)
        filename = f"{environment_id}_production.csv"
    else:
        filename = f"{environment_id}_building_parameters.csv"

    target_dir = _STORAGE_ROOT / str(environment_id)
    target_dir.mkdir(parents=True, exist_ok=True)
    target_path = target_dir / filename
    target_path.write_bytes(content)

    uploaded_at = datetime.now(UTC).isoformat()
    file_metadata = {
        "fileName": upload.filename or filename,
        "filePath": str(target_path),
        "category": category,
        "uploadedAt": uploaded_at,
    }

    # Track in environment.metadata_.uploaded_files
    environment = await get_environment(db, environment_id)
    if environment:
        metadata = environment.metadata_ or {}
        uploaded_files = metadata.get("uploaded_files", [])

        # Remove old file of same category if exists
        uploaded_files = [f for f in uploaded_files if f.get("category") != category]

        # Add new file
        uploaded_files.append(file_metadata)
        metadata["uploaded_files"] = uploaded_files

        await update_environment(db, environment, metadata=metadata)

    return file_metadata
