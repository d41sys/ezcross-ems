"""User-scoped dataset endpoints.

Provides upload, list, inspect, versions, preview, download, and safe delete for
datasets scoped by the authenticated user (uploaded_by). No workspace required.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.dataset import Dataset
from app.models.enums import DatasetCategory
from app.models.user import User
from app.repositories import dataset_repository
from app.schemas.datasets import (
    DatasetInspectRead,
    DatasetPreviewResponse,
    DatasetResponse,
    DatasetVersionRead,
)
from app.services.library_service import LibraryService

router = APIRouter(prefix="/datasets", tags=["datasets"])


async def _get_owned(
    dataset_id: int,
    db: AsyncSession,
    user: User,
) -> Dataset:
    ds = await dataset_repository.get_by_id(db, dataset_id)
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
    ds = await LibraryService.upload_dataset(
        db,
        content=content,
        filename=file.filename,
        name=name,
        description=description,
        file_type=LibraryService.infer_file_type(file.filename),
        category=category,
        tags=LibraryService.parse_tags(tags),
        uploaded_by=current_user.id,
        workspace_id=None,
        validate_csv=True,
    )
    return DatasetResponse.model_validate(ds)


@router.get("", response_model=list[DatasetResponse])
async def list_datasets(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[DatasetResponse]:
    datasets = await dataset_repository.list_for_user(db, current_user.id)
    return [DatasetResponse.model_validate(ds) for ds in datasets]


@router.get("/{dataset_id}", response_model=DatasetResponse)
async def get_dataset(
    dataset_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DatasetResponse:
    ds = await _get_owned(dataset_id, db, current_user)
    return DatasetResponse.model_validate(ds)


@router.get("/{dataset_id}/versions", response_model=list[DatasetVersionRead])
async def list_dataset_versions(
    dataset_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[DatasetVersionRead]:
    ds = await _get_owned(dataset_id, db, current_user)
    return await LibraryService.list_dataset_versions(db, ds)


@router.get("/{dataset_id}/inspect", response_model=DatasetInspectRead)
async def inspect_dataset(
    dataset_id: int,
    rows: int = Query(default=20, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DatasetInspectRead:
    ds = await _get_owned(dataset_id, db, current_user)
    return await LibraryService.inspect_dataset(db, ds, sample_rows=rows)


@router.get("/{dataset_id}/preview", response_model=DatasetPreviewResponse)
async def preview_dataset(
    dataset_id: int,
    rows: int = 100,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DatasetPreviewResponse:
    ds = await _get_owned(dataset_id, db, current_user)
    file_path = LibraryService.resolve_upload_path(ds.file_path)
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
    file_path = LibraryService.resolve_upload_path(ds.file_path)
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
    force: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    ds = await _get_owned(dataset_id, db, current_user)
    await LibraryService.delete_dataset(db, ds, force=force)
