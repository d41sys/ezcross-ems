from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sqlalchemy import and_, func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.notification import Notification

MAX_NOTIFICATION_TYPE_LENGTH = 50
MAX_NOTIFICATION_TITLE_LENGTH = 200
MAX_LIST_LIMIT = 100


def _has_control_chars(value: str) -> bool:
    return any(ch in value for ch in ("\r", "\n", "\x00"))


def _validate_positive_id(value: object, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field_name} must be a positive integer")
    return value


def _validate_optional_positive_id(value: object, field_name: str) -> int | None:
    if value is None:
        return None
    return _validate_positive_id(value, field_name)


def _validate_bounded_text(
    value: object,
    field_name: str,
    *,
    max_length: int,
) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a non-empty string")
    if _has_control_chars(value):
        raise ValueError(f"{field_name} must not contain control characters")
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} must be a non-empty string")
    if len(cleaned) > max_length:
        raise ValueError(f"{field_name} must not exceed {max_length} characters")
    return cleaned


def _validate_metadata(metadata: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(metadata, Mapping):
        raise ValueError("metadata must be a mapping")
    copied: dict[str, Any] = {}
    for key, val in metadata.items():
        if not isinstance(key, str) or not key.strip():
            raise ValueError("metadata keys must be non-empty strings")
        copied[key] = val
    href = copied.get("href")
    if href is not None:
        if (
            not isinstance(href, str)
            or not href.startswith("/")
            or href.startswith("//")
            or _has_control_chars(href)
        ):
            raise ValueError(
                "metadata.href must be a relative path starting with a single '/'"
            )
    return copied


def _validate_limit(limit: int) -> int:
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise ValueError(f"limit must be an integer between 1 and {MAX_LIST_LIMIT}")
    if limit < 1 or limit > MAX_LIST_LIMIT:
        raise ValueError(f"limit must be an integer between 1 and {MAX_LIST_LIMIT}")
    return limit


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
        metadata: Mapping[str, Any],
    ) -> Notification:
        validated_user_id = _validate_positive_id(user_id, "user_id")
        validated_workspace_id = _validate_optional_positive_id(
            workspace_id, "workspace_id"
        )
        validated_type = _validate_bounded_text(
            notification_type,
            "notification_type",
            max_length=MAX_NOTIFICATION_TYPE_LENGTH,
        )
        validated_title = _validate_bounded_text(
            title,
            "title",
            max_length=MAX_NOTIFICATION_TITLE_LENGTH,
        )
        if body is not None and not isinstance(body, str):
            raise ValueError("body must be a string or None")
        validated_metadata = _validate_metadata(metadata)

        notification = Notification(
            user_id=validated_user_id,
            workspace_id=validated_workspace_id,
            type=validated_type,
            title=validated_title,
            body=body,
            metadata_=validated_metadata,
            read=False,
        )
        session.add(notification)
        try:
            await session.commit()
            await session.refresh(notification)
        except SQLAlchemyError:
            await session.rollback()
            raise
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
        validated_experiment_id = _validate_positive_id(experiment_id, "experiment_id")
        validated_name = _validate_bounded_text(
            experiment_name,
            "experiment_name",
            max_length=MAX_NOTIFICATION_TITLE_LENGTH,
        )
        normalized_status = _validate_bounded_text(
            status,
            "status",
            max_length=MAX_NOTIFICATION_TYPE_LENGTH - len("experiment."),
        ).lower()
        title = f"Experiment {normalized_status}"
        body = (
            f"{validated_name} {normalized_status}: {error}"
            if error
            else f"{validated_name} {normalized_status}."
        )
        metadata: dict[str, Any] = {
            "experiment_id": validated_experiment_id,
            "href": f"/experiments/{validated_experiment_id}/results",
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
        validated_schedule_id = _validate_positive_id(schedule_id, "schedule_id")
        validated_experiment_id = _validate_optional_positive_id(
            experiment_id, "experiment_id"
        )
        validated_name = _validate_bounded_text(
            schedule_name,
            "schedule_name",
            max_length=MAX_NOTIFICATION_TITLE_LENGTH,
        )
        normalized_status = _validate_bounded_text(
            status,
            "status",
            max_length=MAX_NOTIFICATION_TYPE_LENGTH - len("schedule."),
        ).lower()
        title = f"Schedule {normalized_status}"
        body = (
            f"{validated_name} {normalized_status}: {error}"
            if error
            else f"{validated_name} {normalized_status}."
        )
        metadata: dict[str, Any] = {
            "schedule_id": validated_schedule_id,
            "status": normalized_status,
            **(
                {
                    "experiment_id": validated_experiment_id,
                    "href": f"/experiments/{validated_experiment_id}/results",
                }
                if validated_experiment_id is not None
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
        workspace_id: int | None = None,
    ) -> list[Notification]:
        validated_user_id = _validate_positive_id(user_id, "user_id")
        validated_workspace_id = _validate_optional_positive_id(
            workspace_id, "workspace_id"
        )
        validated_limit = _validate_limit(limit)

        stmt = select(Notification).where(Notification.user_id == validated_user_id)
        if validated_workspace_id is not None:
            stmt = stmt.where(Notification.workspace_id == validated_workspace_id)
        if unread_only:
            stmt = stmt.where(Notification.read.is_(False))
        stmt = stmt.order_by(Notification.created_at.desc()).limit(validated_limit)
        result = await session.execute(stmt)
        return list(result.scalars().all())

    @staticmethod
    async def count_unread(
        session: AsyncSession,
        *,
        user_id: int,
        workspace_id: int | None = None,
    ) -> int:
        validated_user_id = _validate_positive_id(user_id, "user_id")
        validated_workspace_id = _validate_optional_positive_id(
            workspace_id, "workspace_id"
        )

        predicates = [
            Notification.user_id == validated_user_id,
            Notification.read.is_(False),
        ]
        if validated_workspace_id is not None:
            predicates.append(Notification.workspace_id == validated_workspace_id)

        stmt = select(func.count()).select_from(Notification).where(and_(*predicates))
        result = await session.execute(stmt)
        return int(result.scalar_one())

    @staticmethod
    async def get_for_user(
        session: AsyncSession,
        *,
        user_id: int,
        notification_id: int,
        workspace_id: int | None = None,
    ) -> Notification | None:
        validated_user_id = _validate_positive_id(user_id, "user_id")
        validated_notification_id = _validate_positive_id(
            notification_id, "notification_id"
        )
        validated_workspace_id = _validate_optional_positive_id(
            workspace_id, "workspace_id"
        )

        predicates = [
            Notification.id == validated_notification_id,
            Notification.user_id == validated_user_id,
        ]
        if validated_workspace_id is not None:
            predicates.append(Notification.workspace_id == validated_workspace_id)

        stmt = select(Notification).where(and_(*predicates))
        result = await session.execute(stmt)
        return result.scalar_one_or_none()

    @staticmethod
    async def set_read(
        session: AsyncSession,
        *,
        user_id: int,
        notification_id: int,
        read: bool,
        workspace_id: int | None = None,
    ) -> Notification | None:
        validated_user_id = _validate_positive_id(user_id, "user_id")
        validated_notification_id = _validate_positive_id(
            notification_id, "notification_id"
        )
        validated_workspace_id = _validate_optional_positive_id(
            workspace_id, "workspace_id"
        )
        if not isinstance(read, bool):
            raise ValueError("read must be a boolean")

        predicates = [
            Notification.id == validated_notification_id,
            Notification.user_id == validated_user_id,
        ]
        if validated_workspace_id is not None:
            predicates.append(Notification.workspace_id == validated_workspace_id)

        stmt = (
            update(Notification)
            .where(and_(*predicates))
            .values(read=read)
            .returning(Notification.id)
        )
        try:
            result = await session.execute(stmt)
            updated_id = result.scalar_one_or_none()
            if updated_id is None:
                return None
            await session.commit()
        except SQLAlchemyError:
            await session.rollback()
            raise
        return await NotificationService.get_for_user(
            session,
            user_id=validated_user_id,
            notification_id=updated_id,
            workspace_id=validated_workspace_id,
        )

    @staticmethod
    async def mark_all_read(
        session: AsyncSession,
        *,
        user_id: int,
        workspace_id: int | None = None,
    ) -> None:
        validated_user_id = _validate_positive_id(user_id, "user_id")
        validated_workspace_id = _validate_optional_positive_id(
            workspace_id, "workspace_id"
        )

        predicates = [
            Notification.user_id == validated_user_id,
            Notification.read.is_(False),
        ]
        if validated_workspace_id is not None:
            predicates.append(Notification.workspace_id == validated_workspace_id)

        stmt = update(Notification).where(and_(*predicates)).values(read=True)
        try:
            await session.execute(stmt)
            await session.commit()
        except SQLAlchemyError:
            await session.rollback()
            raise
