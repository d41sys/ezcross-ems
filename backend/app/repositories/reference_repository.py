import os
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import ReferenceType
from app.models.reference import Reference
from app.schemas.library import ReferenceCreate, ReferenceUpdate

_UPLOAD_DIR = Path(os.getenv("DIGIRES_UPLOAD_DIR", "./uploads"))


async def get_by_id(db: AsyncSession, reference_id: int) -> Reference | None:
    result = await db.execute(select(Reference).where(Reference.id == reference_id))
    return result.scalar_one_or_none()


async def list_for_workspace(
    db: AsyncSession,
    workspace_id: int,
    *,
    ref_type: ReferenceType | None = None,
    search: str | None = None,
    tags: list[str] | None = None,
) -> list[Reference]:
    stmt = select(Reference).where(Reference.workspace_id == workspace_id)

    if ref_type is not None:
        stmt = stmt.where(Reference.ref_type == ref_type)

    if search:
        stmt = stmt.where(Reference.title.ilike(f"%{search}%"))

    if tags:
        stmt = stmt.where(Reference.tags.contains(tags))

    stmt = stmt.order_by(Reference.created_at.desc())
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def create(
    db: AsyncSession,
    workspace_id: int,
    data: ReferenceCreate,
    created_by: int,
    file_path: str | None = None,
) -> Reference:
    reference = Reference(
        workspace_id=workspace_id,
        title=data.title,
        description=data.description,
        ref_type=ReferenceType(data.ref_type),
        url=data.url,
        file_path=file_path,
        authors=data.authors,
        year=data.year,
        doi=data.doi,
        tags=data.tags,
        created_by=created_by,
    )
    db.add(reference)
    await db.commit()
    await db.refresh(reference)
    return reference


async def update(
    db: AsyncSession, reference: Reference, data: ReferenceUpdate
) -> Reference:
    if data.title is not None:
        reference.title = data.title
    if data.description is not None:
        reference.description = data.description
    if data.ref_type is not None:
        reference.ref_type = data.ref_type
    if data.url is not None:
        reference.url = data.url
    if data.authors is not None:
        reference.authors = data.authors
    if data.year is not None:
        reference.year = data.year
    if data.doi is not None:
        reference.doi = data.doi
    if data.tags is not None:
        reference.tags = data.tags
    await db.commit()
    await db.refresh(reference)
    return reference


async def delete(db: AsyncSession, reference: Reference) -> None:
    # Best-effort removal of any attached file
    try:
        if reference.file_path:
            full_path = _UPLOAD_DIR / reference.file_path
            full_path.unlink(missing_ok=True)
    except Exception:
        pass

    await db.delete(reference)
    await db.commit()
