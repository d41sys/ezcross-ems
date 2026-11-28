from typing import Any

from sqlalchemy import and_, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.notification import Notification


class NotificationService:
    @staticmethod
    async def create(
        session: AsyncSession,
        *,
        user_id: int,
        workspace_id: int | None,
        notification_type: str,
        title: str,
        body: str | None,
        metadata: dict[str, Any],
    ) -> Notification:
        notification = Notification(
            user_id=user_id,
            workspace_id=workspace_id,
            type=notification_type,
            title=title,
            body=body,
            metadata_=dict(metadata),
            read=False,
        )
        session.add(notification)
        await session.commit()
        await session.refresh(notification)
        return notification

    @staticmethod
    async def create_experiment_event(
        session: AsyncSession,
        *,
        user_id: int,
        workspace_id: int | None,
        experiment_id: int,
        experiment_name: str,
        status: str,
        error: str | None = None,
    ) -> Notification:
        normalized_status = status.lower()
        title = f"Experiment {normalized_status}"
        body = (
            f"{experiment_name} {normalized_status}: {error}"
            if error
            else f"{experiment_name} {normalized_status}."
        )
        metadata = {
            "experiment_id": experiment_id,
            "href": f"/experiments/{experiment_id}/results",
            "status": normalized_status,
        }
        return await NotificationService.create(
            session,
            user_id=user_id,
            workspace_id=workspace_id,
            notification_type=f"experiment.{normalized_status}",
            title=title,
            body=body,
            metadata=metadata,
        )

    @staticmethod
    async def create_schedule_event(
        session: AsyncSession,
        *,
        user_id: int,
        workspace_id: int | None,
        schedule_id: int,
        schedule_name: str,
        status: str,
        experiment_id: int | None,
        error: str | None = None,
    ) -> Notification:
        normalized_status = status.lower()
        title = f"Schedule {normalized_status}"
        body = (
            f"{schedule_name} {normalized_status}: {error}"
            if error
            else f"{schedule_name} {normalized_status}."
        )
        metadata = {
            "schedule_id": schedule_id,
            "status": normalized_status,
            **(
                {
                    "experiment_id": experiment_id,
                    "href": f"/experiments/{experiment_id}/results",
                }
                if experiment_id is not None
                else {}
            ),
        }
        return await NotificationService.create(
            session,
            user_id=user_id,
            workspace_id=workspace_id,
            notification_type=f"schedule.{normalized_status}",
            title=title,
            body=body,
            metadata=metadata,
        )

    @staticmethod
    async def list_for_user(
        session: AsyncSession,
        *,
        user_id: int,
        limit: int,
        unread_only: bool,
    ) -> list[Notification]:
        stmt = select(Notification).where(Notification.user_id == user_id)
        if unread_only:
            stmt = stmt.where(Notification.read.is_(False))
        stmt = stmt.order_by(Notification.created_at.desc()).limit(limit)
        result = await session.execute(stmt)
        return list(result.scalars().all())

    @staticmethod
    async def count_unread(session: AsyncSession, *, user_id: int) -> int:
        stmt = select(func.count()).where(
            and_(Notification.user_id == user_id, Notification.read.is_(False))
        )
        result = await session.execute(stmt)
        return int(result.scalar_one())

    @staticmethod
    async def get_for_user(
        session: AsyncSession,
        *,
        user_id: int,
        notification_id: int,
    ) -> Notification | None:
        stmt = select(Notification).where(
            and_(Notification.id == notification_id, Notification.user_id == user_id)
        )
        result = await session.execute(stmt)
        return result.scalar_one_or_none()

    @staticmethod
    async def set_read(
        session: AsyncSession,
        *,
        user_id: int,
        notification_id: int,
        read: bool,
    ) -> Notification | None:
        stmt = (
            update(Notification)
            .where(
                and_(
                    Notification.id == notification_id,
                    Notification.user_id == user_id,
                )
            )
            .values(read=read)
            .returning(Notification.id)
        )
        result = await session.execute(stmt)
        updated_id = result.scalar_one_or_none()
        if updated_id is None:
            return None
        await session.commit()
        return await NotificationService.get_for_user(
            session, user_id=user_id, notification_id=updated_id
        )

    @staticmethod
    async def mark_all_read(session: AsyncSession, *, user_id: int) -> None:
        stmt = (
            update(Notification)
            .where(and_(Notification.user_id == user_id, Notification.read.is_(False)))
            .values(read=True)
        )
        await session.execute(stmt)
        await session.commit()
