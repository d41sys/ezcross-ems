import os
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.dataset import Dataset
from app.models.enums import DatasetCategory, FileType
from app.schemas.library import DatasetCreate

_UPLOAD_DIR = Path(os.getenv("DIGIRES_UPLOAD_DIR", "./uploads"))


async def get_by_id(db: AsyncSession, dataset_id: int) -> Dataset | None:
    result = await db.execute(select(Dataset).where(Dataset.id == dataset_id))
    return result.scalar_one_or_none()


async def list_for_workspace(
    db: AsyncSession,
    workspace_id: int,
    *,
    category: DatasetCategory | None = None,
    search: str | None = None,
    tags: list[str] | None = None,
) -> list[Dataset]:
    stmt = select(Dataset).where(Dataset.workspace_id == workspace_id)

    if category is not None:
        stmt = stmt.where(Dataset.category == category)

    if search:
        stmt = stmt.where(Dataset.name.ilike(f"%{search}%"))

    if tags:
        # JSONB @> operator: column contains all given tags
        stmt = stmt.where(Dataset.tags.contains(tags))

    stmt = stmt.order_by(Dataset.created_at.desc())
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def create(
    db: AsyncSession,
    workspace_id: int,
    data: DatasetCreate,
    uploaded_by: int,
    file_path: str,
    file_size_bytes: int,
    row_count: int | None = None,
    metadata_: dict[str, Any] | None = None,
) -> Dataset:
    dataset = Dataset(
        workspace_id=workspace_id,
        name=data.name,
        description=data.description,
        file_type=FileType(data.file_type),
        category=DatasetCategory(data.category),
        file_path=file_path,
        file_size_bytes=file_size_bytes,
        row_count=row_count,
        metadata_=metadata_,
        tags=data.tags,
        uploaded_by=uploaded_by,
    )
    db.add(dataset)
    await db.commit()
    await db.refresh(dataset)
    return dataset


async def delete(db: AsyncSession, dataset: Dataset) -> None:
    # Best-effort file removal — wrapped so a missing file never blocks the DB delete
    try:
        full_path = _UPLOAD_DIR / dataset.file_path
        full_path.unlink(missing_ok=True)
    except Exception:
        pass

    await db.delete(dataset)
    await db.commit()
