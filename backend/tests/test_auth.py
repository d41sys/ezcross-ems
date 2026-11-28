from unittest.mock import AsyncMock, patch

from httpx import AsyncClient


async def test_register(client: AsyncClient) -> None:
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "test@example.com",
            "password": "password123",
            "name": "Test User",
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["email"] == "test@example.com"
    assert "access_token" in data


async def test_register_duplicate_email(client: AsyncClient) -> None:
    payload = {"email": "dup@example.com", "password": "password123", "name": "User"}
    await client.post("/api/v1/auth/register", json=payload)
    resp = await client.post("/api/v1/auth/register", json=payload)
    assert resp.status_code == 409


async def test_register_short_password(client: AsyncClient) -> None:
    resp = await client.post(
        "/api/v1/auth/register",
        json={"email": "short@example.com", "password": "abc", "name": "User"},
    )
    assert resp.status_code == 422


async def test_login(client: AsyncClient) -> None:
    await client.post(
        "/api/v1/auth/register",
        json={
            "email": "login@example.com",
            "password": "password123",
            "name": "Login User",
        },
    )
    resp = await client.post(
        "/api/v1/auth/login",
        json={"email": "login@example.com", "password": "password123"},
    )
    assert resp.status_code == 200
    assert "access_token" in resp.json()


async def test_login_wrong_password(client: AsyncClient) -> None:
    await client.post(
        "/api/v1/auth/register",
        json={"email": "wrong@example.com", "password": "password123", "name": "User"},
    )
    resp = await client.post(
        "/api/v1/auth/login",
        json={"email": "wrong@example.com", "password": "wrongpassword"},
    )
    assert resp.status_code == 401


async def test_login_unknown_email(client: AsyncClient) -> None:
    resp = await client.post(
        "/api/v1/auth/login",
        json={"email": "nobody@example.com", "password": "password123"},
    )
    assert resp.status_code == 401


async def test_me(client: AsyncClient) -> None:
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": "me@example.com", "password": "password123", "name": "Me User"},
    )
    token = reg.json()["access_token"]
    resp = await client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["email"] == "me@example.com"
    assert data["name"] == "Me User"


async def test_me_invalid_token(client: AsyncClient) -> None:
    resp = await client.get(
        "/api/v1/auth/me", headers={"Authorization": "Bearer invalidtoken"}
    )
    assert resp.status_code == 401


async def test_me_no_token(client: AsyncClient) -> None:
    resp = await client.get("/api/v1/auth/me")
    assert resp.status_code in (
        401,
        403,
    )  # HTTPBearer returns 403; depends on FastAPI version


async def test_register_succeeds_when_workspace_creation_fails(
    client: AsyncClient,
) -> None:
    """Registration must still return 201 if personal workspace creation fails.

    Regression test for CPI-010: the previous `except Exception: pass` silently
    hid workspace creation failures. The fix must log but not block registration.
    """
    with patch(
        "app.api.v1.endpoints.auth.workspace_service.create_personal_workspace",
        new_callable=AsyncMock,
        side_effect=RuntimeError("DB connection failed"),
    ):
        resp = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "workspace-fail@example.com",
                "password": "password123",
                "name": "Workspace Fail User",
            },
        )

    # Registration must still succeed with a valid token
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["email"] == "workspace-fail@example.com"
    assert "access_token" in data
