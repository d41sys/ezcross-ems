"""Activity feed: GET /api/v1/activity."""

from datetime import timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import update

from app.models.environment import Environment


async def _create_environment(client: AsyncClient, name: str) -> int:
    resp = await client.post(
        "/api/v1/environments",
        json={"name": name, "environment_type": "LEC", "country": "NL"},
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


@pytest.mark.asyncio
async def test_activity_is_a_filterable_newest_first_change_log(
    auth_client: AsyncClient, db
) -> None:
    env_id = await _create_environment(auth_client, "Delft Harbour")
    other_env_id = await _create_environment(auth_client, "Utrecht Campus")
    task = await auth_client.post(
        "/api/v1/forecast-tasks",
        json={"name": "Harbour load", "forecast_type": "electric_demand"},
    )
    assert task.status_code == 201, task.text

    # An edit an hour after creation is a change; a creation stamp alone is not.
    await db.execute(
        update(Environment)
        .where(Environment.id == env_id)
        .values(updated_at=Environment.created_at + timedelta(hours=1))
    )
    await db.commit()

    resp = await auth_client.get("/api/v1/activity")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    kinds = [(i["category"], i["action"], i["object_name"]) for i in body["items"]]
    assert body["total"] == 4
    assert kinds[0] == ("environment", "updated", "Delft Harbour")
    assert set(kinds[1:]) == {
        ("forecast", "created", "Harbour load"),
        ("environment", "created", "Utrecht Campus"),
        ("environment", "created", "Delft Harbour"),
    }
    assert body["items"][0]["actor_name"] == "Upload Test User"
    assert body["items"][0]["status"] == "draft"

    by_category = (
        await auth_client.get("/api/v1/activity", params={"category": "forecast"})
    ).json()
    assert [i["object_name"] for i in by_category["items"]] == ["Harbour load"]

    by_env = (
        await auth_client.get(
            "/api/v1/activity", params={"environment_id": other_env_id}
        )
    ).json()
    assert [(i["action"], i["object_id"]) for i in by_env["items"]] == [
        ("created", other_env_id)
    ]

    by_search = (
        await auth_client.get("/api/v1/activity", params={"q": "harbour"})
    ).json()
    assert by_search["total"] == 3

    page = (
        await auth_client.get("/api/v1/activity", params={"limit": 3, "skip": 3})
    ).json()
    assert len(page["items"]) == 1
    assert page["has_more"] is False
    first = (await auth_client.get("/api/v1/activity", params={"limit": 3})).json()
    assert first["has_more"] is True


@pytest.mark.asyncio
async def test_activity_hides_other_users_changes(auth_client: AsyncClient) -> None:
    await _create_environment(auth_client, "Mine")
    other = await auth_client.post(
        "/api/v1/auth/register",
        json={
            "email": "activity-other@example.com",
            "password": "testpassword123",
            "name": "Other User",
        },
    )
    assert other.status_code == 201, other.text
    headers = {"Authorization": f"Bearer {other.json()['access_token']}"}

    resp = await auth_client.get("/api/v1/activity", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["total"] == 0
