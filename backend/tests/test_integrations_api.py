"""Async DB integration tests for Personal Access Tokens and Outbound Webhooks."""

from __future__ import annotations

import socket
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import select, update

from app.core.security import PAT_PREFIX, hash_pat_token
from app.models.integration import (
    PersonalAccessToken,
    WebhookDelivery,
    WebhookSubscription,
)
from app.services import integration_service
from tests.conftest import TestSession


async def _register_user(client: AsyncClient, email: str) -> tuple[int, str]:
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "password123",
            "name": "Integrations User",
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    return int(body["id"]), str(body["access_token"])


async def test_pat_lifecycle_authenticates_real_endpoint_and_revokes(
    client: AsyncClient,
) -> None:
    user_id, jwt_token = await _register_user(client, "pat-owner@example.com")
    jwt_headers = {"Authorization": f"Bearer {jwt_token}"}

    # Mint PAT
    create_resp = await client.post(
        "/api/v1/integrations/tokens",
        headers=jwt_headers,
        json={"name": "Lab CLI", "scopes": ["read", "write"], "expires_in_days": 30},
    )
    assert create_resp.status_code == 201, create_resp.text
    created = create_resp.json()
    raw_pat: str = created["token"]
    token_id: int = created["id"]
    assert raw_pat.startswith(PAT_PREFIX)
    assert created["token_prefix"] == raw_pat[:12]
    assert created["scopes"] == ["read", "write"]
    assert created["expires_at"] is not None
    assert created["revoked_at"] is None
    assert "token_hash" not in created

    # Verify raw token is NOT stored in DB, only SHA-256 hash
    async with TestSession() as session:
        row = (
            await session.execute(
                select(PersonalAccessToken).where(PersonalAccessToken.id == token_id)
            )
        ).scalar_one()
        assert row.token_hash == hash_pat_token(raw_pat)
        assert row.token_hash != raw_pat

    # List PATs never exposes raw token or token_hash
    list_resp = await client.get("/api/v1/integrations/tokens", headers=jwt_headers)
    assert list_resp.status_code == 200, list_resp.text
    listed = list_resp.json()
    assert len(listed) == 1
    assert listed[0]["id"] == token_id
    assert "token" not in listed[0]
    assert "token_hash" not in listed[0]

    # Authenticate against a real protected endpoint (/api/v1/auth/me) using the PAT
    me_resp = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {raw_pat}"},
    )
    assert me_resp.status_code == 200, me_resp.text
    assert me_resp.json()["id"] == user_id
    assert me_resp.json()["email"] == "pat-owner@example.com"

    # last_used_at should now be populated
    async with TestSession() as session:
        refreshed = (
            await session.execute(
                select(PersonalAccessToken).where(PersonalAccessToken.id == token_id)
            )
        ).scalar_one()
        assert refreshed.last_used_at is not None

    # Revoke PAT
    revoke_resp = await client.delete(
        f"/api/v1/integrations/tokens/{token_id}", headers=jwt_headers
    )
    assert revoke_resp.status_code == 204, revoke_resp.text

    # Revoked PAT must return 401
    after_revoke = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {raw_pat}"},
    )
    assert after_revoke.status_code == 401


async def test_pat_scope_limits_methods_and_account_routes(
    client: AsyncClient,
) -> None:
    _, jwt_token = await _register_user(client, "pat-scope@example.com")
    session = {"Authorization": f"Bearer {jwt_token}"}

    async def mint(scopes: list[str]) -> tuple[int, dict[str, str]]:
        resp = await client.post(
            "/api/v1/integrations/tokens",
            headers=session,
            json={"name": "-".join(scopes), "scopes": scopes},
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        return int(body["id"]), {"Authorization": f"Bearer {body['token']}"}

    read_id, read_only = await mint(["read"])
    _, read_write = await mint(["read", "write"])
    environments = "/api/v1/environments"
    created = await client.post(environments, headers=session, json={"name": "Site"})
    assert created.status_code == 201, created.text
    site = f"{environments}/{created.json()['id']}"

    # A read token reads, and changes nothing with any method.
    assert (await client.get(environments, headers=read_only)).status_code == 200
    for method, path in (
        ("POST", environments),
        ("PATCH", site),
        ("DELETE", site),
        ("PATCH", "/api/v1/auth/me"),
    ):
        resp = await client.request(
            method, path, headers=read_only, json={"name": "Renamed"}
        )
        assert resp.status_code == 403, (method, path, resp.text)
        assert "write" in resp.json()["detail"]
    assert (await client.get(site, headers=session)).json()["name"] == "Site"

    # Tokens, the password and new sessions stay with the signed-in user.
    for headers in (read_only, read_write):
        for method, path, body in (
            ("GET", "/api/v1/integrations/tokens", None),
            ("POST", "/api/v1/integrations/tokens", {"name": "x", "scopes": ["read"]}),
            ("DELETE", f"/api/v1/integrations/tokens/{read_id}", None),
            (
                "POST",
                "/api/v1/auth/change-password",
                {"current_password": "password123", "new_password": "password456"},
            ),
            ("POST", "/api/v1/agent/ws-ticket", None),
        ):
            resp = await client.request(method, path, headers=headers, json=body)
            assert resp.status_code == 403, (method, path, resp.text)
    listed = await client.get("/api/v1/integrations/tokens", headers=session)
    assert [(t["name"], t["revoked_at"]) for t in listed.json()] == [
        ("read-write", None),
        ("read", None),
    ]

    # A write token still changes resources.
    assert (await client.delete(site, headers=read_write)).status_code == 204


async def test_expired_pat_returns_401(client: AsyncClient) -> None:
    _, jwt_token = await _register_user(client, "pat-expired@example.com")
    create_resp = await client.post(
        "/api/v1/integrations/tokens",
        headers={"Authorization": f"Bearer {jwt_token}"},
        json={"name": "Short Lived", "scopes": ["read"], "expires_in_days": 1},
    )
    assert create_resp.status_code == 201, create_resp.text
    raw_pat: str = create_resp.json()["token"]
    token_id: int = create_resp.json()["id"]

    # Force expiry into the past directly in DB
    async with TestSession() as session:
        await session.execute(
            update(PersonalAccessToken)
            .where(PersonalAccessToken.id == token_id)
            .values(expires_at=datetime.now(UTC) - timedelta(minutes=5))
        )
        await session.commit()

    resp = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {raw_pat}"},
    )
    assert resp.status_code == 401


async def test_cross_user_idor_isolation_for_pats_and_webhooks(
    client: AsyncClient,
) -> None:
    _, owner_jwt = await _register_user(client, "idor-owner@example.com")
    _, other_jwt = await _register_user(client, "idor-other@example.com")
    owner_headers = {"Authorization": f"Bearer {owner_jwt}"}
    other_headers = {"Authorization": f"Bearer {other_jwt}"}

    pat_resp = await client.post(
        "/api/v1/integrations/tokens",
        headers=owner_headers,
        json={"name": "Owner Token", "scopes": ["read"]},
    )
    assert pat_resp.status_code == 201
    pat_id = pat_resp.json()["id"]

    wh_resp = await client.post(
        "/api/v1/integrations/webhooks",
        headers=owner_headers,
        json={
            "name": "Owner Hook",
            "target_url": "https://hooks.example.com/owner",
            "events": ["experiment.completed"],
        },
    )
    assert wh_resp.status_code == 201
    wh_id = wh_resp.json()["id"]

    # Other user cannot see or mutate owner's PAT or webhook (404)
    assert (
        await client.delete(
            f"/api/v1/integrations/tokens/{pat_id}", headers=other_headers
        )
    ).status_code == 404
    assert (
        await client.patch(
            f"/api/v1/integrations/webhooks/{wh_id}",
            headers=other_headers,
            json={"is_enabled": False},
        )
    ).status_code == 404
    assert (
        await client.delete(
            f"/api/v1/integrations/webhooks/{wh_id}", headers=other_headers
        )
    ).status_code == 404
    assert (
        await client.post(
            f"/api/v1/integrations/webhooks/{wh_id}/test", headers=other_headers
        )
    ).status_code == 404
    assert (
        await client.get(
            f"/api/v1/integrations/webhooks/{wh_id}/deliveries", headers=other_headers
        )
    ).status_code == 404


async def test_webhook_crud_masked_secret_and_ssrf_rejection(
    client: AsyncClient,
) -> None:
    _, jwt_token = await _register_user(client, "wh-crud@example.com")
    headers = {"Authorization": f"Bearer {jwt_token}"}

    # SSRF metadata URL must be rejected
    bad_resp = await client.post(
        "/api/v1/integrations/webhooks",
        headers=headers,
        json={
            "name": "SSRF Hook",
            "target_url": "http://169.254.169.254/latest/meta-data/",
            "events": ["experiment.completed"],
        },
    )
    assert bad_resp.status_code == 422

    # Create valid webhook -> full signing secret returned once
    create_resp = await client.post(
        "/api/v1/integrations/webhooks",
        headers=headers,
        json={
            "name": "CI Notifier",
            "target_url": "https://hooks.example.com/digires",
            "events": ["experiment.completed", "simulation.failed"],
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    created = create_resp.json()
    webhook_id: int = created["id"]
    signing_secret: str = created["signing_secret"]
    assert len(signing_secret) == 64
    assert created["signing_secret_preview"].endswith(signing_secret[-4:])
    assert created["signing_secret_preview"] != signing_secret

    # List returns masked secret ONLY (no full signing_secret field)
    list_resp = await client.get("/api/v1/integrations/webhooks", headers=headers)
    assert list_resp.status_code == 200
    rows = list_resp.json()
    assert len(rows) == 1
    assert "signing_secret" not in rows[0]
    assert rows[0]["signing_secret_preview"] == created["signing_secret_preview"]

    # Patch enable/disable & events
    patch_resp = await client.patch(
        f"/api/v1/integrations/webhooks/{webhook_id}",
        headers=headers,
        json={"is_enabled": False, "events": ["forecast.degraded"]},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["is_enabled"] is False
    assert patch_resp.json()["events"] == ["forecast.degraded"]
    assert "signing_secret" not in patch_resp.json()

    # Delete webhook
    del_resp = await client.delete(
        f"/api/v1/integrations/webhooks/{webhook_id}", headers=headers
    )
    assert del_resp.status_code == 204


async def test_signed_webhook_delivery_records_audit_row_and_valid_hmac(
    client: AsyncClient,
) -> None:
    user_id, jwt_token = await _register_user(client, "wh-deliver@example.com")
    headers = {"Authorization": f"Bearer {jwt_token}"}

    create_resp = await client.post(
        "/api/v1/integrations/webhooks",
        headers=headers,
        json={
            "name": "Signed Receiver",
            "target_url": "https://hooks.example.com/receive",
            "events": ["experiment.completed"],
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    webhook_id: int = create_resp.json()["id"]
    signing_secret: str = create_resp.json()["signing_secret"]

    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(202, json={"ok": True})

    mock_transport = httpx.MockTransport(handler)

    async with TestSession() as session:
        deliveries = await integration_service.dispatch_event(
            session,
            user_id=user_id,
            event_type="experiment.completed",
            payload={"experiment_id": 99, "status": "completed"},
            transport=mock_transport,
        )

    assert len(deliveries) == 1
    delivery = deliveries[0]
    assert delivery.subscription_id == webhook_id
    assert delivery.event_type == "experiment.completed"
    assert delivery.status_code == 202
    assert delivery.delivered is True
    assert delivery.error_message is None
    assert delivery.attempt_count == 1

    # Verify outgoing request carried valid HMAC-SHA256 signature headers
    assert len(captured) == 1
    req = captured[0]
    assert req.headers["X-DigiRES-Event"] == "experiment.completed"
    ts = req.headers["X-DigiRES-Timestamp"]
    sig = req.headers["X-DigiRES-Signature"]
    assert sig.startswith("sha256=")
    assert integration_service.verify_webhook_signature(
        signing_secret, ts, req.content, sig
    )

    # Delivery audit row is readable via GET /integrations/webhooks/{id}/deliveries
    hist_resp = await client.get(
        f"/api/v1/integrations/webhooks/{webhook_id}/deliveries",
        headers=headers,
    )
    assert hist_resp.status_code == 200, hist_resp.text
    hist = hist_resp.json()
    assert len(hist) == 1
    assert hist[0]["id"] == delivery.id
    assert hist[0]["status_code"] == 202
    assert hist[0]["delivered"] is True

    # Confirm delivery row exists in DB and cascades cleanly if subscription deleted
    async with TestSession() as session:
        sub = (
            await session.execute(
                select(WebhookSubscription).where(WebhookSubscription.id == webhook_id)
            )
        ).scalar_one()
        assert sub.id == webhook_id
        db_deliveries = (
            (
                await session.execute(
                    select(WebhookDelivery).where(
                        WebhookDelivery.subscription_id == webhook_id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(db_deliveries) == 1


async def test_webhook_to_a_name_that_resolves_to_a_private_address_is_not_sent(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, jwt_token = await _register_user(client, "wh-private@example.com")
    headers = {"Authorization": f"Bearer {jwt_token}"}
    create_resp = await client.post(
        "/api/v1/integrations/webhooks",
        headers=headers,
        json={
            "name": "Receiver",
            "target_url": "https://hooks.example.com/receive",
            "events": ["experiment.completed"],
        },
    )
    assert create_resp.status_code == 201, create_resp.text

    real_getaddrinfo = socket.getaddrinfo

    def fake_getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
        if host == "hooks.example.com":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]
        return real_getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    test_resp = await client.post(
        f"/api/v1/integrations/webhooks/{create_resp.json()['id']}/test",
        headers=headers,
    )

    assert test_resp.status_code == 200, test_resp.text
    delivery = test_resp.json()["delivery"]
    assert delivery["delivered"] is False
    assert "public" in delivery["error_message"]
