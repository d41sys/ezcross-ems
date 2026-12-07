"""Activity feed: GET /activity — the current user's change log, newest first."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.activity import ActivityCategory, ActivityItem
from app.schemas.pagination import PaginatedResponse
from app.services.activity_service import list_activity

router = APIRouter(prefix="/activity", tags=["activity"])

_MAX_SKIP = 10_000
_MAX_LIMIT = 100
_MAX_FILTER_ITEMS = 50


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _normalize_categories(
    categories: list[ActivityCategory] | None,
) -> list[ActivityCategory] | None:
    if not categories:
        return None
    if len(categories) > _MAX_FILTER_ITEMS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"At most {_MAX_FILTER_ITEMS} category filters are allowed.",
        )
    return list(dict.fromkeys(categories))


def _normalize_environment_ids(
    environment_ids: list[int] | None,
) -> list[int] | None:
    if not environment_ids:
        return None
    if len(environment_ids) > _MAX_FILTER_ITEMS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"At most {_MAX_FILTER_ITEMS} environment_id filters are allowed.",
        )
    if any(env_id < 1 for env_id in environment_ids):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="environment_id values must be positive integers.",
        )
    return list(dict.fromkeys(environment_ids))


def _normalize_search(search: str | None) -> str | None:
    if search is None:
        return None
    if _has_control_chars(search):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Search query cannot contain control characters.",
        )
    cleaned = search.strip()
    return cleaned or None


@router.get("", response_model=PaginatedResponse[ActivityItem])
async def list_activity_endpoint(
    category: list[ActivityCategory] | None = Query(default=None),
    environment_id: list[int] | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
    inventory: bool = Query(default=False),
    skip: int = Query(default=0, ge=0, le=_MAX_SKIP),
    limit: int = Query(default=30, ge=1, le=_MAX_LIMIT),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PaginatedResponse[ActivityItem]:
    """Return a bounded, newest-first page of the current user's activity."""
    categories = _normalize_categories(category)
    environment_ids = _normalize_environment_ids(environment_id)
    search = _normalize_search(q)

    items, total = await list_activity(
        db,
        current_user.id,
        categories=categories,
        environment_ids=environment_ids,
        search=search,
        inventory=inventory,
        skip=skip,
        limit=limit,
    )
    safe_total = max(0, int(total))
    return PaginatedResponse[ActivityItem](
        items=items,
        total=safe_total,
        skip=skip,
        limit=limit,
        has_more=skip + len(items) < safe_total,
    )
