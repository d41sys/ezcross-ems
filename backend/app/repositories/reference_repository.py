"""Repository for workspace-scoped library references."""

from __future__ import annotations

import logging
import os
from collections.abc import Sequence
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import ReferenceType
from app.models.reference import Reference
from app.schemas.library import ReferenceCreate, ReferenceUpdate

logger = logging.getLogger(__name__)

_UPLOAD_DIR = Path(os.getenv("DIGIRES_UPLOAD_DIR", "./uploads"))

DEFAULT_LIMIT = 500
MAX_LIMIT = 1000


def _clamp_pagination(skip: int, limit: int) -> tuple[int, int]:
    """Clamp pagination inputs to safe non-negative bounded values."""
    safe_skip = max(0, skip)
    safe_limit = min(max(limit, 0), MAX_LIMIT)
    return safe_skip, safe_limit


def _escape_like(term: str) -> str:
    """Escape SQL LIKE wildcard characters so user search strings match literally."""
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _normalize_tags(tags: Sequence[str]) -> list[str]:
    """Strip whitespace and drop blank tags while preserving order."""
    return [cleaned for tag in tags if (cleaned := tag.strip())]


def _validate_relative_file_path(file_path: str | None) -> str | None:
    """Validate that an optional uploaded file path stays relative to the upload root."""
    if file_path is None:
        return None
    cleaned = file_path.strip()
    if not cleaned:
        return None
    candidate = Path(cleaned)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise ValueError("file_path must be a relative path within the upload root")
    return cleaned


def _resolve_safe_upload_path(file_path: str) -> Path | None:
    """Resolve ``file_path`` under ``_UPLOAD_DIR``, returning None if traversal is detected."""
    candidate = Path(file_path)
    if candidate.is_absolute() or ".." in candidate.parts:
        return None
    upload_root = _UPLOAD_DIR.resolve()
    resolved = (upload_root / candidate).resolve()
    if resolved == upload_root or not resolved.is_relative_to(upload_root):
        return None
    return resolved


async def get_by_id(
    db: AsyncSession,
    reference_id: int,
    *,
    workspace_id: int | None = None,
) -> Reference | None:
    """Fetch a reference by ID, optionally scoped to ``workspace_id``."""
    if reference_id <= 0:
        return None
    if workspace_id is not None and workspace_id <= 0:
        return None

    stmt = select(Reference).where(Reference.id == reference_id)
    if workspace_id is not None:
        stmt = stmt.where(Reference.workspace_id == workspace_id)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def list_by_ids(
    db: AsyncSession,
    reference_ids: Sequence[int],
    *,
    workspace_id: int | None = None,
) -> list[Reference]:
    """Fetch references by ID with empty-list guard and optional workspace scoping."""
    valid_ids = list(dict.fromkeys(rid for rid in reference_ids if rid > 0))
    if not valid_ids:
        return []
    if workspace_id is not None and workspace_id <= 0:
        return []

    stmt = select(Reference).where(Reference.id.in_(valid_ids))
    if workspace_id is not None:
        stmt = stmt.where(Reference.workspace_id == workspace_id)
    stmt = stmt.order_by(Reference.created_at.desc(), Reference.id.desc())
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def list_for_workspace(
    db: AsyncSession,
    workspace_id: int,
    *,
    ref_type: ReferenceType | None = None,
    search: str | None = None,
    tags: list[str] | None = None,
    skip: int = 0,
    limit: int = DEFAULT_LIMIT,
) -> list[Reference]:
    """List references belonging to ``workspace_id`` with safe filters and pagination."""
    if workspace_id <= 0:
        return []
    safe_skip, safe_limit = _clamp_pagination(skip, limit)
    if safe_limit == 0:
        return []

    stmt = select(Reference).where(Reference.workspace_id == workspace_id)

    if ref_type is not None:
        stmt = stmt.where(Reference.ref_type == ref_type)

    cleaned_search = search.strip() if search is not None else ""
    if cleaned_search:
        escaped_search = _escape_like(cleaned_search)
        stmt = stmt.where(Reference.title.ilike(f"%{escaped_search}%", escape="\\"))

    if tags:
        cleaned_tags = _normalize_tags(tags)
        if cleaned_tags:
            stmt = stmt.where(Reference.tags.contains(cleaned_tags))

    stmt = (
        stmt.order_by(Reference.created_at.desc(), Reference.id.desc())
        .offset(safe_skip)
        .limit(safe_limit)
    )
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def create(
    db: AsyncSession,
    workspace_id: int,
    data: ReferenceCreate,
    created_by: int,
    file_path: str | None = None,
) -> Reference:
    """Create a workspace-scoped reference record."""
    if workspace_id <= 0:
        raise ValueError("workspace_id must be positive")
    if created_by <= 0:
        raise ValueError("created_by must be positive")
    normalized_title = data.title.strip()
    if not normalized_title:
        raise ValueError("title must not be empty")
    safe_file_path = _validate_relative_file_path(file_path)

    reference = Reference(
        workspace_id=workspace_id,
        title=normalized_title,
        description=data.description,
        ref_type=ReferenceType(data.ref_type),
        url=data.url,
        file_path=safe_file_path,
        authors=data.authors,
        year=data.year,
        doi=data.doi,
        tags=_normalize_tags(data.tags),
        created_by=created_by,
    )
    db.add(reference)
    await db.commit()
    await db.refresh(reference)
    return reference


async def update(
    db: AsyncSession, reference: Reference, data: ReferenceUpdate
) -> Reference:
    """Apply validated partial updates to a reference record."""
    if data.title is not None:
        normalized_title = data.title.strip()
        if not normalized_title:
            raise ValueError("title must not be empty")
        reference.title = normalized_title
    if data.description is not None:
        reference.description = data.description
    if data.ref_type is not None:
        reference.ref_type = ReferenceType(data.ref_type)
    if data.url is not None:
        reference.url = data.url
    if data.authors is not None:
        reference.authors = data.authors
    if data.year is not None:
        reference.year = data.year
    if data.doi is not None:
        reference.doi = data.doi
    if data.tags is not None:
        reference.tags = _normalize_tags(data.tags)
    await db.commit()
    await db.refresh(reference)
    return reference


async def delete(db: AsyncSession, reference: Reference) -> None:
    """Delete a reference and best-effort unlink its attachment inside the upload root."""
    if reference.file_path:
        safe_path = _resolve_safe_upload_path(reference.file_path)
        if safe_path is None:
            logger.warning(
                "Skipping unlink for reference %s with unsafe file_path: %r",
                reference.id,
                reference.file_path,
            )
        else:
            try:
                safe_path.unlink(missing_ok=True)
            except OSError as exc:
                logger.warning(
                    "Failed to remove attachment %s for reference %s: %s",
                    safe_path,
                    reference.id,
                    exc,
                )

    await db.delete(reference)
    await db.commit()
