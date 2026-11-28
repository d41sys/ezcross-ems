from httpx import AsyncClient
from sqlalchemy import select

from app.models.notification import Notification
from tests.conftest import TestSession


async def _register_user(client: AsyncClient, email: str) -> tuple[int, str]:
    response = await client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "password123",
            "name": "Notification User",
        },
    )
    assert response.status_code == 201, response.text
    data = response.json()
    return int(data["id"]), str(data["access_token"])


async def _create_notification(
    *,
    user_id: int,
    title: str,
    read: bool = False,
) -> int:
    async with TestSession() as session:
        notification = Notification(
            user_id=user_id,
            type="experiment",
            title=title,
            body=f"{title} body",
            metadata_={"href": "/experiments/1/results"},
            read=read,
        )
        session.add(notification)
        await session.commit()
        await session.refresh(notification)
        return int(notification.id)


async def test_list_notifications_returns_only_current_user_notifications(
    client: AsyncClient,
) -> None:
    user_id, token = await _register_user(client, "notify-owner@example.com")
    other_user_id, _ = await _register_user(client, "notify-other@example.com")
    await _create_notification(user_id=user_id, title="Forecast complete")
    await _create_notification(user_id=other_user_id, title="Hidden notification")

    response = await client.get(
        "/api/v1/notifications",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200, response.text
    data = response.json()
    assert [row["title"] for row in data] == ["Forecast complete"]
    assert data[0]["metadata"] == {"href": "/experiments/1/results"}


async def test_unread_count_counts_only_unread_current_user_notifications(
    client: AsyncClient,
) -> None:
    user_id, token = await _register_user(client, "notify-count@example.com")
    other_user_id, _ = await _register_user(client, "notify-count-other@example.com")
    await _create_notification(user_id=user_id, title="Unread")
    await _create_notification(user_id=user_id, title="Read", read=True)
    await _create_notification(user_id=other_user_id, title="Other unread")

    response = await client.get(
        "/api/v1/notifications/unread-count",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200, response.text
    assert response.json() == {"count": 1}


async def test_mark_notification_read_updates_only_owned_notification(
    client: AsyncClient,
) -> None:
    user_id, token = await _register_user(client, "notify-read@example.com")
    notification_id = await _create_notification(user_id=user_id, title="Mark me")

    response = await client.patch(
        f"/api/v1/notifications/{notification_id}",
        headers={"Authorization": f"Bearer {token}"},
        json={"read": True},
    )

    assert response.status_code == 200, response.text
    assert response.json()["read"] is True

    async with TestSession() as session:
        result = await session.execute(
            select(Notification.read).where(Notification.id == notification_id)
        )
        assert result.scalar_one() is True


async def test_mark_notification_read_returns_404_for_other_user_notification(
    client: AsyncClient,
) -> None:
    user_id, _ = await _register_user(client, "notify-denied-owner@example.com")
    _, token = await _register_user(client, "notify-denied-other@example.com")
    notification_id = await _create_notification(user_id=user_id, title="Not yours")

    response = await client.patch(
        f"/api/v1/notifications/{notification_id}",
        headers={"Authorization": f"Bearer {token}"},
        json={"read": True},
    )

    assert response.status_code == 404


async def test_mark_all_read_updates_all_owned_unread_notifications(
    client: AsyncClient,
) -> None:
    user_id, token = await _register_user(client, "notify-all@example.com")
    other_user_id, _ = await _register_user(client, "notify-all-other@example.com")
    owned_unread_id = await _create_notification(user_id=user_id, title="Unread")
    owned_read_id = await _create_notification(user_id=user_id, title="Read", read=True)
    other_unread_id = await _create_notification(
        user_id=other_user_id, title="Other unread"
    )

    response = await client.post(
        "/api/v1/notifications/mark-all-read",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 204, response.text
    async with TestSession() as session:
        result = await session.execute(
            select(Notification.id, Notification.read).where(
                Notification.id.in_([owned_unread_id, owned_read_id, other_unread_id])
            )
        )
        states = {int(row.id): bool(row.read) for row in result}
    assert states == {
        owned_unread_id: True,
        owned_read_id: True,
        other_unread_id: False,
    }


async def test_notifications_require_authentication(client: AsyncClient) -> None:
    response = await client.get("/api/v1/notifications")

    assert response.status_code in (401, 403)
