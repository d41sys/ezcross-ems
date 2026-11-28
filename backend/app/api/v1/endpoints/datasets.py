"""User-scoped dataset endpoints.

Provides upload, list, preview, download, and delete for CSV datasets,
scoped by the authenticated user (uploaded_by). No workspace required.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.dataset import Dataset
from app.models.enums import DatasetCategory, FileType
from app.models.user import User
from app.schemas.datasets import DatasetPreviewResponse, DatasetResponse
from app.services.dataset_validation import (
    DatasetValidationError,
    validate_dataset_frame,
)
from app.services.library_service import MAX_FILE_SIZE, UPLOAD_DIR, LibraryService

router = APIRouter(prefix="/datasets", tags=["datasets"])
logger = logging.getLogger(__name__)


def _dataset_upload_dir(user_id: int) -> Path:
    path = UPLOAD_DIR / "users" / str(user_id) / "datasets"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _resolve_file_path(relative: str) -> Path:
    return UPLOAD_DIR / relative


async def _get_owned(
    dataset_id: int,
    db: AsyncSession,
    user: User,
) -> Dataset:
    result = await db.execute(select(Dataset).where(Dataset.id == dataset_id))
    ds = result.scalar_one_or_none()
    if ds is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Dataset not found"
        )
    if ds.uploaded_by != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Not your dataset"
        )
    return ds


@router.post("", response_model=DatasetResponse, status_code=status.HTTP_201_CREATED)
async def upload_dataset(
    file: UploadFile,
    name: str = Form(..., min_length=1, max_length=255),
    description: str | None = Form(default=None),
    category: DatasetCategory = Form(default=DatasetCategory.OTHER),
    tags: str = Form(default="[]"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DatasetResponse:
    content = await file.read()
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="File exceeds the 50 MB upload limit",
        )

    filename = file.filename or "upload"
    ext = Path(filename).suffix.upper().lstrip(".")
    try:
        file_type = FileType(ext if ext in ("CSV", "EXCEL", "JSON") else "CSV")
    except ValueError:
        file_type = FileType.CSV

    try:
        parsed_tags: list[str] = json.loads(tags) if tags.strip() else []
        if not isinstance(parsed_tags, list):
            parsed_tags = []
    except (json.JSONDecodeError, ValueError):
        parsed_tags = []

    dest_dir = _dataset_upload_dir(current_user.id)
    import uuid as _uuid

    safe_name = f"{_uuid.uuid4().hex}_{Path(filename).name}"
    dest_path = dest_dir / safe_name
    dest_path.write_bytes(content)
    relative_path = str(dest_path.relative_to(UPLOAD_DIR))
    file_size_bytes = len(content)

    row_count = (
        LibraryService.count_csv_rows(dest_path) if file_type == FileType.CSV else None
    )
    meta = (
        LibraryService.extract_csv_metadata(dest_path)
        if file_type == FileType.CSV
        else None
    )

    if file_type == FileType.CSV:
        try:
            validation = validate_dataset_frame(dest_path)
        except DatasetValidationError as exc:
            dest_path.unlink(missing_ok=True)
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        meta = {**(meta or {}), "validation": validation}

    ds = Dataset(
        workspace_id=None,
        name=name,
        description=description,
        file_type=file_type,
        category=category,
        file_path=relative_path,
        file_size_bytes=file_size_bytes,
        row_count=row_count,
        metadata_=meta,
        tags=parsed_tags,
        uploaded_by=current_user.id,
    )
    db.add(ds)
    await db.commit()
    await db.refresh(ds)
    return DatasetResponse.model_validate(ds)


@router.get("", response_model=list[DatasetResponse])
async def list_datasets(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[DatasetResponse]:
    result = await db.execute(
        select(Dataset)
        .where(Dataset.uploaded_by == current_user.id)
        .order_by(Dataset.created_at.desc())
    )
    return [DatasetResponse.model_validate(ds) for ds in result.scalars().all()]


@router.get("/{dataset_id}", response_model=DatasetResponse)
async def get_dataset(
    dataset_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DatasetResponse:
    ds = await _get_owned(dataset_id, db, current_user)
    return DatasetResponse.model_validate(ds)


@router.get("/{dataset_id}/preview", response_model=DatasetPreviewResponse)
async def preview_dataset(
    dataset_id: int,
    rows: int = 100,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DatasetPreviewResponse:
    ds = await _get_owned(dataset_id, db, current_user)
    file_path = _resolve_file_path(ds.file_path)
    if not file_path.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File not found on disk",
        )
    columns, preview_rows = LibraryService.read_csv_preview(
        file_path, max_rows=min(rows, 500)
    )
    return DatasetPreviewResponse(
        id=ds.id,
        name=ds.name,
        columns=columns,
        rows=preview_rows,
        total_rows=ds.row_count,
    )


@router.get("/{dataset_id}/download")
async def download_dataset(
    dataset_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> FileResponse:
    ds = await _get_owned(dataset_id, db, current_user)
    file_path = _resolve_file_path(ds.file_path)
    if not file_path.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File not found on disk",
        )
    return FileResponse(
        path=str(file_path),
        media_type="text/csv",
        filename=ds.name,
    )


@router.delete("/{dataset_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_dataset(
    dataset_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    ds = await _get_owned(dataset_id, db, current_user)
    file_path = _resolve_file_path(ds.file_path)
    try:
        file_path.unlink(missing_ok=True)
    except Exception:
        logger.exception("Failed to delete dataset file %s", file_path)
    await db.delete(ds)
    await db.commit()
