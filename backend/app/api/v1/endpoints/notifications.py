"""In-app notification endpoints scoped strictly to the authenticated user."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.notification import Notification
from app.models.user import User
from app.schemas.notification import (
    NotificationOut,
    NotificationUpdate,
    UnreadCountOut,
)
from app.services.notification_service import NotificationService

router = APIRouter(prefix="/notifications", tags=["notifications"])

_MAX_LIMIT = 100


def _to_notification_out(notification: Notification) -> NotificationOut:
    metadata = (
        notification.metadata_ if isinstance(notification.metadata_, dict) else {}
    )
    return NotificationOut(
        id=notification.id,
        user_id=notification.user_id,
        workspace_id=notification.workspace_id,
        type=notification.type,
        title=notification.title,
        body=notification.body,
        metadata=dict(metadata),
        read=notification.read,
        created_at=notification.created_at,
    )


@router.get("", response_model=list[NotificationOut])
async def list_notifications(
    limit: int = Query(default=50, ge=1, le=_MAX_LIMIT),
    unread_only: bool = Query(default=False),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> list[NotificationOut]:
    """List the authenticated user's notifications, newest first."""
    rows = await NotificationService.list_for_user(
        session,
        user_id=current_user.id,
        limit=limit,
        unread_only=unread_only,
    )
    return [_to_notification_out(r) for r in rows]


@router.get("/unread-count", response_model=UnreadCountOut)
async def get_unread_count(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> UnreadCountOut:
    """Return the count of unread notifications for the authenticated user."""
    count = await NotificationService.count_unread(session, user_id=current_user.id)
    return UnreadCountOut(count=max(0, int(count)))


@router.patch("/{notification_id}", response_model=NotificationOut)
async def update_notification(
    notification_id: Annotated[int, Path(ge=1)],
    payload: NotificationUpdate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> NotificationOut:
    """Mark an owned notification as read or unread."""
    if payload.read is None:
        notification = await NotificationService.get_for_user(
            session,
            user_id=current_user.id,
            notification_id=notification_id,
        )
    else:
        notification = await NotificationService.set_read(
            session,
            user_id=current_user.id,
            notification_id=notification_id,
            read=payload.read,
        )
    if notification is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Notification not found"
        )
    return _to_notification_out(notification)


@router.post("/mark-all-read", status_code=status.HTTP_204_NO_CONTENT)
async def mark_all_read(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> None:
    """Mark all unread notifications owned by the authenticated user as read."""
    await NotificationService.mark_all_read(session, user_id=current_user.id)
