from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.dataset import Dataset
from app.models.enums import DatasetCategory, FileType
from app.models.workspace import WorkspaceMember
from app.schemas.library import DatasetCreate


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

    stmt = stmt.order_by(Dataset.created_at.desc(), Dataset.id.desc())
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def list_for_user(
    db: AsyncSession,
    uploaded_by: int,
) -> list[Dataset]:
    active_workspace_ids = select(WorkspaceMember.workspace_id).where(
        WorkspaceMember.user_id == uploaded_by
    )
    result = await db.execute(
        select(Dataset)
        .where(
            Dataset.uploaded_by == uploaded_by,
            or_(
                Dataset.workspace_id.is_(None),
                Dataset.workspace_id.in_(active_workspace_ids),
            ),
        )
        .order_by(Dataset.created_at.desc(), Dataset.id.desc())
    )
    return list(result.scalars().all())


async def find_by_content_hash(
    db: AsyncSession,
    *,
    content_hash: str,
    workspace_id: int | None,
    uploaded_by: int | None = None,
) -> Dataset | None:
    """Return the earliest dataset matching *content_hash* in the same tenant scope."""
    stmt = select(Dataset).where(
        Dataset.metadata_["content_hash"].astext == content_hash
    )
    if workspace_id is not None:
        stmt = stmt.where(Dataset.workspace_id == workspace_id)
    else:
        stmt = stmt.where(Dataset.workspace_id.is_(None))
        if uploaded_by is not None:
            stmt = stmt.where(Dataset.uploaded_by == uploaded_by)

    stmt = stmt.order_by(Dataset.id.asc()).limit(1)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def list_versions_by_name(
    db: AsyncSession,
    *,
    name: str,
    workspace_id: int | None,
    uploaded_by: int | None = None,
) -> list[Dataset]:
    """Return all dataset records in the same scope sharing *name*, oldest first."""
    stmt = select(Dataset).where(Dataset.name == name)
    if workspace_id is not None:
        stmt = stmt.where(Dataset.workspace_id == workspace_id)
    else:
        stmt = stmt.where(Dataset.workspace_id.is_(None))
        if uploaded_by is not None:
            stmt = stmt.where(Dataset.uploaded_by == uploaded_by)

    stmt = stmt.order_by(Dataset.created_at.asc(), Dataset.id.asc())
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def count_by_file_path(
    db: AsyncSession,
    file_path: str,
    *,
    exclude_id: int | None = None,
) -> int:
    """Count dataset rows referencing *file_path* (optionally excluding one row)."""
    stmt = select(func.count(Dataset.id)).where(Dataset.file_path == file_path)
    if exclude_id is not None:
        stmt = stmt.where(Dataset.id != exclude_id)
    result = await db.execute(stmt)
    return int(result.scalar_one() or 0)


async def create(
    db: AsyncSession,
    workspace_id: int | None,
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


async def delete_record(db: AsyncSession, dataset: Dataset) -> None:
    """Delete only the DB record; caller owns reference-counted blob cleanup."""
    await db.delete(dataset)
    await db.commit()


async def delete(db: AsyncSession, dataset: Dataset) -> None:
    """Delete DB record and unlink backing file only when no siblings remain."""
    remaining_refs = await count_by_file_path(
        db, dataset.file_path, exclude_id=dataset.id
    )
    file_path = dataset.file_path
    await delete_record(db, dataset)

    if remaining_refs == 0:
        from app.services import library_service

        try:
            full_path = library_service.UPLOAD_DIR / file_path
            full_path.unlink(missing_ok=True)
        except Exception:
            pass
