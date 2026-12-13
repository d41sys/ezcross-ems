from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.security import hash_password
from app.models.notification import Notification
from app.repositories import workspace_repository
from app.repositories.user import create_user
from app.services.notification_service import NotificationService
from tests.conftest import TestSession

pytestmark = pytest.mark.db


async def _create_user(email: str) -> int:
    local, domain = email.split("@", 1)
    unique_email = f"{local}-{uuid4().hex}@{domain}"
    async with TestSession() as session:
        user = await create_user(
            session,
            email=unique_email,
            password_hash=hash_password("password123"),
            name="Notification Event User",
        )
        return int(user.id)


async def test_create_experiment_event_notification() -> None:
    user_id = await _create_user("experiment-event@example.com")
    async with TestSession() as session:
        workspace = await workspace_repository.create(
            session,
            name="Event Workspace",
            slug=f"event-workspace-{uuid4().hex}",
            description=None,
            owner_id=user_id,
        )
        workspace_id = int(workspace.id)

    async with TestSession() as session:
        notification = await NotificationService.create_experiment_event(
            session,
            user_id=user_id,
            workspace_id=workspace_id,
            experiment_id=42,
            experiment_name="Tomorrow forecast",
            status="completed",
        )

    assert notification.type == "experiment.completed"
    assert notification.title == "Experiment completed"
    assert notification.metadata_ == {
        "experiment_id": 42,
        "href": "/experiments/42/results",
        "status": "completed",
    }

    async with TestSession() as session:
        result = await session.execute(
            select(Notification).where(Notification.user_id == user_id)
        )
        persisted = result.scalar_one()
        assert persisted.workspace_id == workspace_id
        assert persisted.read is False


async def test_create_schedule_event_notification_with_failure_detail() -> None:
    user_id = await _create_user("schedule-event@example.com")

    async with TestSession() as session:
        notification = await NotificationService.create_schedule_event(
            session,
            user_id=user_id,
            workspace_id=None,
            schedule_id=11,
            schedule_name="Market price crawl",
            status="failed",
            experiment_id=None,
            error="Market API unavailable",
        )

    assert notification.type == "schedule.failed"
    assert notification.title == "Schedule failed"
    assert notification.body == "Market price crawl failed: Market API unavailable"
    assert notification.metadata_ == {
        "schedule_id": 11,
        "status": "failed",
    }
