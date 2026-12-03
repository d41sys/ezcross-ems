"""Activity feed: GET /activity — the current user's change log, newest first."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.activity import ActivityCategory, ActivityItem
from app.schemas.pagination import PaginatedResponse
from app.services.activity_service import list_activity

router = APIRouter(prefix="/activity", tags=["activity"])


@router.get("", response_model=PaginatedResponse[ActivityItem])
async def list_activity_endpoint(
    category: list[ActivityCategory] | None = Query(default=None),
    environment_id: list[int] | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
    inventory: bool = Query(default=False),
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=30, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PaginatedResponse[ActivityItem]:
    items, total = await list_activity(
        db,
        current_user.id,
        categories=category,
        environment_ids=environment_id,
        search=q,
        inventory=inventory,
        skip=skip,
        limit=limit,
    )
    return PaginatedResponse[ActivityItem](
        items=items,
        total=total,
        skip=skip,
        limit=limit,
        has_more=skip + len(items) < total,
    )
