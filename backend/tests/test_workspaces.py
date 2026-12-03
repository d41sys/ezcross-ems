import os

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.models.enums import WorkspaceRole
from app.repositories import workspace_repository

TEST_DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql+asyncpg://digires:digires_dev@localhost:5432/digires",
)


async def _register_user(client: AsyncClient, email: str, name: str) -> dict:
    response = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "testpassword123", "name": name},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _first_workspace_id(client: AsyncClient) -> int:
    response = await client.get("/api/v1/workspaces")
    assert response.status_code == 200, response.text
    return int(response.json()[0]["id"])


async def test_nonmember_cannot_read_workspace(auth_client: AsyncClient) -> None:
    workspace_id = await _first_workspace_id(auth_client)
    url = f"/api/v1/workspaces/{workspace_id}"
    assert (await auth_client.get(url)).status_code == 200

    email = "workspace-outsider@example.com"
    await _register_user(auth_client, email, "Workspace Outsider")
    login = await auth_client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "testpassword123"},
    )
    assert login.status_code == 200, login.text
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    listed = await auth_client.get("/api/v1/workspaces", headers=headers)
    assert listed.status_code == 200
    assert workspace_id not in {workspace["id"] for workspace in listed.json()}
    assert (await auth_client.get(url, headers=headers)).status_code == 403


async def test_owner_can_demote_another_owner_when_one_owner_remains(
    auth_client: AsyncClient,
) -> None:
    second_user = await _register_user(
        auth_client, "workspace-owner-2@example.com", "Workspace Owner Two"
    )
    workspace_id = await _first_workspace_id(auth_client)
    test_engine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    test_session = async_sessionmaker(test_engine, expire_on_commit=False)
    async with test_session() as session:
        await workspace_repository.add_member(
            session, workspace_id, int(second_user["id"]), WorkspaceRole.OWNER
        )
    await test_engine.dispose()

    response = await auth_client.patch(
        f"/api/v1/workspaces/{workspace_id}/members/{second_user['id']}",
        json={"role": "ADMIN"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["role"] == "ADMIN"


async def test_owner_cannot_demote_the_last_workspace_owner(
    auth_client: AsyncClient,
) -> None:
    current_user = await auth_client.get("/api/v1/auth/me")
    assert current_user.status_code == 200, current_user.text
    workspace_id = await _first_workspace_id(auth_client)

    response = await auth_client.patch(
        f"/api/v1/workspaces/{workspace_id}/members/{current_user.json()['id']}",
        json={"role": "ADMIN"},
    )

    assert response.status_code == 403, response.text
    assert "last OWNER" in response.json()["detail"]


async def test_owner_can_remove_another_owner_when_one_owner_remains(
    auth_client: AsyncClient,
) -> None:
    second_user = await _register_user(
        auth_client, "workspace-remove-owner@example.com", "Removable Owner"
    )
    workspace_id = await _first_workspace_id(auth_client)
    test_engine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    test_session = async_sessionmaker(test_engine, expire_on_commit=False)
    async with test_session() as session:
        await workspace_repository.add_member(
            session, workspace_id, int(second_user["id"]), WorkspaceRole.OWNER
        )
    await test_engine.dispose()

    response = await auth_client.delete(
        f"/api/v1/workspaces/{workspace_id}/members/{second_user['id']}",
    )

    assert response.status_code == 204, response.text


async def test_owner_cannot_remove_the_last_workspace_owner(
    auth_client: AsyncClient,
) -> None:
    current_user = await auth_client.get("/api/v1/auth/me")
    assert current_user.status_code == 200, current_user.text
    workspace_id = await _first_workspace_id(auth_client)

    response = await auth_client.delete(
        f"/api/v1/workspaces/{workspace_id}/members/{current_user.json()['id']}",
    )

    assert response.status_code == 403, response.text
    assert "last OWNER" in response.json()["detail"]
