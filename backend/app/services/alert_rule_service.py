"""Alert rule management and notification evaluation service (P1)."""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.alert_rule import AlertRule
from app.models.environment import Environment
from app.models.notification import Notification
from app.repositories import workspace_repository
from app.schemas.alerts import (
    AlertEvaluateResult,
    AlertRuleCreate,
    AlertRuleUpdate,
    AlertSummaryRead,
)
from app.schemas.notification import NotificationOut
from app.services import workspace_service
from app.services.notification_service import (
    MAX_NOTIFICATION_TITLE_LENGTH,
    NotificationService,
)

logger = logging.getLogger(__name__)

_RECENT_TRIGGERED_LIMIT = 10


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _sanitize_title(raw: str) -> str:
    cleaned = " ".join(raw.replace("\x00", " ").splitlines()).strip()
    if not cleaned:
        cleaned = "Alert triggered"
    if len(cleaned) > MAX_NOTIFICATION_TITLE_LENGTH:
        return cleaned[: MAX_NOTIFICATION_TITLE_LENGTH - 3].rstrip() + "..."
    return cleaned


def _sanitize_metadata(raw: Mapping[str, Any] | None) -> dict[str, Any]:
    result: dict[str, Any] = {}
    if raw:
        for key, val in raw.items():
            if not isinstance(key, str) or not key.strip():
                continue
            if isinstance(val, float) and not math.isfinite(val):
                continue
            result[key] = val
    href = result.get("href")
    if (
        not isinstance(href, str)
        or not href.startswith("/")
        or href.startswith("//")
        or any(ch in href for ch in ("\r", "\n", "\x00"))
    ):
        result["href"] = "/dashboard/alerts"
    return result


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


class AlertRuleService:
    """CRUD and evaluation engine for user-scoped AlertRules wired to Notifications."""

    @staticmethod
    def evaluate_condition(value: float, operator: str, threshold: float) -> bool:
        """Evaluate ``value <operator> threshold`` for supported comparison operators."""
        if not (math.isfinite(value) and math.isfinite(threshold)):
            return False
        if operator == "gt":
            return value > threshold
        if operator == "gte":
            return value >= threshold
        if operator == "lt":
            return value < threshold
        if operator == "lte":
            return value <= threshold
        raise ValueError(f"Unsupported alert operator: {operator!r}")

    @staticmethod
    async def _verify_scope_access(
        db: AsyncSession,
        *,
        user_id: int,
        workspace_id: int | None,
        environment_id: int | None,
    ) -> None:
        if workspace_id is not None:
            await workspace_service.get_workspace_or_404(db, workspace_id, user_id)

        if environment_id is not None:
            stmt = select(Environment).where(Environment.id == environment_id)
            env = (await db.execute(stmt)).scalar_one_or_none()
            if env is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Environment not found",
                )
            if env.user_id != user_id:
                if env.workspace_id is None:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="You do not have access to this environment",
                    )
                member = await workspace_repository.get_member(
                    db, env.workspace_id, user_id
                )
                if member is None:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="You do not have access to this environment",
                    )

    @staticmethod
    async def list_rules(
        db: AsyncSession,
        *,
        user_id: int,
        workspace_id: int | None = None,
        environment_id: int | None = None,
        rule_type: str | None = None,
    ) -> list[AlertRule]:
        predicates = [AlertRule.user_id == user_id]
        if workspace_id is not None:
            predicates.append(AlertRule.workspace_id == workspace_id)
        if environment_id is not None:
            predicates.append(AlertRule.environment_id == environment_id)
        if rule_type is not None:
            predicates.append(AlertRule.rule_type == rule_type)

        stmt = (
            select(AlertRule)
            .where(and_(*predicates))
            .order_by(AlertRule.created_at.desc(), AlertRule.id.desc())
        )
        result = await db.execute(stmt)
        return list(result.scalars().all())

    @staticmethod
    async def get_rule(
        db: AsyncSession,
        *,
        rule_id: int,
        user_id: int,
    ) -> AlertRule:
        stmt = select(AlertRule).where(
            and_(AlertRule.id == rule_id, AlertRule.user_id == user_id)
        )
        rule = (await db.execute(stmt)).scalar_one_or_none()
        if rule is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Alert rule not found",
            )
        return rule

    @staticmethod
    async def create_rule(
        db: AsyncSession,
        *,
        user_id: int,
        data: AlertRuleCreate,
    ) -> AlertRule:
        await AlertRuleService._verify_scope_access(
            db,
            user_id=user_id,
            workspace_id=data.workspace_id,
            environment_id=data.environment_id,
        )
        rule = AlertRule(
            user_id=user_id,
            workspace_id=data.workspace_id,
            environment_id=data.environment_id,
            name=data.name,
            rule_type=data.rule_type,
            metric=data.metric,
            operator=data.operator,
            threshold=data.threshold,
            cooldown_minutes=data.cooldown_minutes,
            is_enabled=data.is_enabled,
        )
        db.add(rule)
        try:
            await db.commit()
            await db.refresh(rule)
        except SQLAlchemyError:
            await db.rollback()
            raise
        return rule

    @staticmethod
    async def update_rule(
        db: AsyncSession,
        *,
        rule_id: int,
        user_id: int,
        data: AlertRuleUpdate,
    ) -> AlertRule:
        rule = await AlertRuleService.get_rule(db, rule_id=rule_id, user_id=user_id)
        updates = data.model_dump(exclude_unset=True)

        if "workspace_id" in updates or "environment_id" in updates:
            await AlertRuleService._verify_scope_access(
                db,
                user_id=user_id,
                workspace_id=updates.get("workspace_id", rule.workspace_id),
                environment_id=updates.get("environment_id", rule.environment_id),
            )

        for field, value in updates.items():
            setattr(rule, field, value)

        try:
            await db.commit()
            await db.refresh(rule)
        except SQLAlchemyError:
            await db.rollback()
            raise
        return rule

    @staticmethod
    async def delete_rule(
        db: AsyncSession,
        *,
        rule_id: int,
        user_id: int,
    ) -> None:
        rule = await AlertRuleService.get_rule(db, rule_id=rule_id, user_id=user_id)
        try:
            await db.delete(rule)
            await db.commit()
        except SQLAlchemyError:
            await db.rollback()
            raise

    @staticmethod
    async def evaluate_and_notify_detailed(
        db: AsyncSession,
        *,
        user_id: int,
        rule_type: str,
        metric: str,
        value: float,
        title: str,
        body: str | None = None,
        workspace_id: int | None = None,
        environment_id: int | None = None,
        metadata: Mapping[str, Any] | None = None,
        auto_notify_if_no_rule: bool = False,
    ) -> tuple[list[Notification], list[int], list[int]]:
        """Evaluate matching enabled rules and create notifications.

        Returns ``(created_notifications, triggered_rule_ids, skipped_cooldown_rule_ids)``.
        """
        if not math.isfinite(value):
            return [], [], []

        predicates = [
            AlertRule.user_id == user_id,
            AlertRule.is_enabled.is_(True),
            AlertRule.rule_type == rule_type,
            AlertRule.metric == metric,
        ]
        if workspace_id is not None:
            predicates.append(
                or_(
                    AlertRule.workspace_id.is_(None),
                    AlertRule.workspace_id == workspace_id,
                )
            )
        else:
            predicates.append(AlertRule.workspace_id.is_(None))

        if environment_id is not None:
            predicates.append(
                or_(
                    AlertRule.environment_id.is_(None),
                    AlertRule.environment_id == environment_id,
                )
            )
        else:
            predicates.append(AlertRule.environment_id.is_(None))

        stmt = select(AlertRule).where(and_(*predicates)).order_by(AlertRule.id.asc())
        rules = list((await db.execute(stmt)).scalars().all())

        now = datetime.now(UTC)
        clean_title = _sanitize_title(title)
        base_metadata = _sanitize_metadata(metadata)
        notification_type = f"alert.{rule_type}"[:50]

        created_notifications: list[Notification] = []
        triggered_rule_ids: list[int] = []
        skipped_cooldown_rule_ids: list[int] = []

        if not rules:
            if auto_notify_if_no_rule:
                notif_meta = {
                    **base_metadata,
                    "rule_type": rule_type,
                    "metric": metric,
                    "value": value,
                    "auto_notified": True,
                }
                notification = await NotificationService.create(
                    db,
                    user_id=user_id,
                    workspace_id=workspace_id,
                    notification_type=notification_type,
                    title=clean_title,
                    body=body,
                    metadata=notif_meta,
                )
                created_notifications.append(notification)
            return created_notifications, triggered_rule_ids, skipped_cooldown_rule_ids

        for rule in rules:
            if not AlertRuleService.evaluate_condition(
                value, rule.operator, rule.threshold
            ):
                continue

            if rule.last_triggered_at is not None and rule.cooldown_minutes > 0:
                elapsed = now - _as_utc(rule.last_triggered_at)
                if elapsed < timedelta(minutes=rule.cooldown_minutes):
                    skipped_cooldown_rule_ids.append(rule.id)
                    continue

            rule.last_triggered_at = now
            rule_meta = {
                **base_metadata,
                "rule_id": rule.id,
                "rule_name": rule.name,
                "rule_type": rule.rule_type,
                "metric": rule.metric,
                "operator": rule.operator,
                "threshold": rule.threshold,
                "value": value,
            }
            notif_body = (
                body
                if body is not None
                else (
                    f"Rule '{rule.name}' triggered: {rule.metric} = {value:g} "
                    f"({rule.operator} {rule.threshold:g})."
                )
            )
            notification = await NotificationService.create(
                db,
                user_id=user_id,
                workspace_id=workspace_id
                if workspace_id is not None
                else rule.workspace_id,
                notification_type=notification_type,
                title=clean_title,
                body=notif_body,
                metadata=rule_meta,
            )
            created_notifications.append(notification)
            triggered_rule_ids.append(rule.id)

        return created_notifications, triggered_rule_ids, skipped_cooldown_rule_ids

    @staticmethod
    async def evaluate_and_notify(
        db: AsyncSession,
        *,
        user_id: int,
        rule_type: str,
        metric: str,
        value: float,
        title: str,
        body: str | None = None,
        workspace_id: int | None = None,
        environment_id: int | None = None,
        metadata: Mapping[str, Any] | None = None,
        auto_notify_if_no_rule: bool = False,
    ) -> list[Notification]:
        """Evaluate matching enabled rules and return created Notification rows."""
        notifications, _, _ = await AlertRuleService.evaluate_and_notify_detailed(
            db,
            user_id=user_id,
            rule_type=rule_type,
            metric=metric,
            value=value,
            title=title,
            body=body,
            workspace_id=workspace_id,
            environment_id=environment_id,
            metadata=metadata,
            auto_notify_if_no_rule=auto_notify_if_no_rule,
        )
        return notifications

    @staticmethod
    async def evaluate_request(
        db: AsyncSession,
        *,
        user_id: int,
        rule_type: str,
        metric: str,
        value: float,
        title: str | None = None,
        body: str | None = None,
        workspace_id: int | None = None,
        environment_id: int | None = None,
        metadata: Mapping[str, Any] | None = None,
        auto_notify_if_no_rule: bool = False,
    ) -> AlertEvaluateResult:
        """Evaluate rules for an API evaluation request and return structured summary."""
        await AlertRuleService._verify_scope_access(
            db,
            user_id=user_id,
            workspace_id=workspace_id,
            environment_id=environment_id,
        )
        resolved_title = (
            title
            if title is not None
            else f"{rule_type.replace('_', ' ').title()}: {metric} = {value:g}"
        )
        (
            notifications,
            triggered_ids,
            skipped_ids,
        ) = await AlertRuleService.evaluate_and_notify_detailed(
            db,
            user_id=user_id,
            rule_type=rule_type,
            metric=metric,
            value=value,
            title=resolved_title,
            body=body,
            workspace_id=workspace_id,
            environment_id=environment_id,
            metadata=metadata,
            auto_notify_if_no_rule=auto_notify_if_no_rule,
        )
        return AlertEvaluateResult(
            triggered_rule_ids=triggered_ids,
            skipped_cooldown_rule_ids=skipped_ids,
            notifications_created=len(notifications),
            notification_ids=[n.id for n in notifications],
        )

    @staticmethod
    async def get_alert_summary(
        db: AsyncSession,
        *,
        user_id: int,
    ) -> AlertSummaryRead:
        total_stmt = (
            select(func.count())
            .select_from(AlertRule)
            .where(AlertRule.user_id == user_id)
        )
        enabled_stmt = (
            select(func.count())
            .select_from(AlertRule)
            .where(and_(AlertRule.user_id == user_id, AlertRule.is_enabled.is_(True)))
        )
        unread_alerts_stmt = (
            select(func.count())
            .select_from(Notification)
            .where(
                and_(
                    Notification.user_id == user_id,
                    Notification.read.is_(False),
                    Notification.type.like("alert.%"),
                )
            )
        )
        recent_stmt = (
            select(Notification)
            .where(
                and_(
                    Notification.user_id == user_id,
                    Notification.type.like("alert.%"),
                )
            )
            .order_by(Notification.created_at.desc(), Notification.id.desc())
            .limit(_RECENT_TRIGGERED_LIMIT)
        )

        total_rules = int((await db.execute(total_stmt)).scalar_one())
        enabled_rules = int((await db.execute(enabled_stmt)).scalar_one())
        unread_alerts_count = int((await db.execute(unread_alerts_stmt)).scalar_one())
        recent_rows = list((await db.execute(recent_stmt)).scalars().all())

        return AlertSummaryRead(
            total_rules=total_rules,
            enabled_rules=enabled_rules,
            unread_alerts_count=unread_alerts_count,
            recent_triggered=[_to_notification_out(row) for row in recent_rows],
        )
