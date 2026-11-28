"""Tests for agent WebSocket ticket issue + redeem."""

from __future__ import annotations

import pytest
from httpx import AsyncClient

from app.core.cache import get_redis
from app.core.config import settings


@pytest.fixture
def server_secret(monkeypatch: pytest.MonkeyPatch) -> str:
    secret = "test-ezc-server-secret-value-32chars"
    monkeypatch.setattr(settings, "EZC_SERVER_SECRET", secret)
    return secret


@pytest.mark.asyncio
async def test_issue_ws_ticket_requires_auth(client: AsyncClient) -> None:
    resp = await client.post("/api/v1/agent/ws-ticket")
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_issue_and_redeem_round_trip(
    auth_client: AsyncClient, server_secret: str
) -> None:
    issue = await auth_client.post("/api/v1/agent/ws-ticket")
    assert issue.status_code == 201
    body = issue.json()
    assert "ticket" in body
    assert body["expires_in"] == 60
    ticket = body["ticket"]

    redeem = await auth_client.post(
        f"/api/v1/agent/ws-ticket/{ticket}/redeem",
        headers={"X-EZC-Server-Secret": server_secret},
    )
    assert redeem.status_code == 200
    data = redeem.json()
    assert data["email"]
    assert data["user_id"]
    assert data["access_token"]

    # Single-use: second redeem fails.
    again = await auth_client.post(
        f"/api/v1/agent/ws-ticket/{ticket}/redeem",
        headers={"X-EZC-Server-Secret": server_secret},
    )
    assert again.status_code == 401


@pytest.mark.asyncio
async def test_redeem_rejects_bad_secret(
    auth_client: AsyncClient, server_secret: str
) -> None:
    issue = await auth_client.post("/api/v1/agent/ws-ticket")
    ticket = issue.json()["ticket"]

    resp = await auth_client.post(
        f"/api/v1/agent/ws-ticket/{ticket}/redeem",
        headers={"X-EZC-Server-Secret": "wrong-secret"},
    )
    assert resp.status_code == 401

    # Ticket still redeemable with the correct secret.
    ok = await auth_client.post(
        f"/api/v1/agent/ws-ticket/{ticket}/redeem",
        headers={"X-EZC-Server-Secret": server_secret},
    )
    assert ok.status_code == 200


@pytest.mark.asyncio
async def test_redeem_unknown_ticket(
    auth_client: AsyncClient, server_secret: str
) -> None:
    resp = await auth_client.post(
        "/api/v1/agent/ws-ticket/does-not-exist/redeem",
        headers={"X-EZC-Server-Secret": server_secret},
    )
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_ticket_stored_in_redis(auth_client: AsyncClient) -> None:
    issue = await auth_client.post("/api/v1/agent/ws-ticket")
    ticket = issue.json()["ticket"]
    redis = await get_redis()
    raw = await redis.get(f"agent:ws-ticket:{ticket}")
    assert raw is not None
