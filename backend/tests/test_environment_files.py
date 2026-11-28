"""Tests for environment file upload endpoints."""

from __future__ import annotations

import io

import pytest
from httpx import ASGITransport, AsyncClient


def make_csv_bytes(rows: int = 10) -> bytes:
    lines = ["Timestamp,value"] + [
        f"01/01/2021 {i:02d}:00,{i * 0.5}" for i in range(rows)
    ]
    return "\n".join(lines).encode()


@pytest.mark.asyncio
async def test_upload_demand_csv(auth_client: AsyncClient, environment_id: int) -> None:
    """POST /environments/{id}/files/demand uploads a demand CSV."""
    resp = await auth_client.post(
        f"/api/v1/environments/{environment_id}/files/demand",
        files={"file": ("demand.csv", io.BytesIO(make_csv_bytes()), "text/csv")},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["fileName"] == "demand.csv"
    assert "filePath" in data
    assert data["filePath"].endswith(".csv")
    assert "uploadedAt" in data


@pytest.mark.asyncio
async def test_upload_pv_csv(auth_client: AsyncClient, environment_id: int) -> None:
    """POST /environments/{id}/files/pv uploads a PV CSV."""
    resp = await auth_client.post(
        f"/api/v1/environments/{environment_id}/files/pv",
        files={"file": ("pv.csv", io.BytesIO(make_csv_bytes()), "text/csv")},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["fileName"] == "pv.csv"
    assert "filePath" in data
    assert data["filePath"].endswith(".csv")
    assert "uploadedAt" in data


@pytest.mark.asyncio
async def test_upload_building_parameter_csv(
    auth_client: AsyncClient, environment_id: int
) -> None:
    """POST /environments/{id}/files/building-parameters — uploads building params."""
    params_csv = b"key,value\nREXT,5.25\nRINT,3.5\n"
    resp = await auth_client.post(
        f"/api/v1/environments/{environment_id}/files/building-parameters",
        files={"file": ("params.csv", io.BytesIO(params_csv), "text/csv")},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["fileName"] == "params.csv"
    assert "filePath" in data
    assert data["filePath"].endswith(".csv")
    assert "uploadedAt" in data


@pytest.mark.asyncio
async def test_upload_requires_auth(client: AsyncClient, environment_id: int) -> None:
    """Unauthenticated upload returns 401.

    Note: ``environment_id`` was created by auth_client so it exists in the DB,
    but ``client`` carries no Authorization header.
    """
    resp = await client.post(
        f"/api/v1/environments/{environment_id}/files/demand",
        files={"file": ("demand.csv", io.BytesIO(b"a,b"), "text/csv")},
    )
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_upload_wrong_owner_returns_404(
    auth_client: AsyncClient, environment_id: int
) -> None:
    """Authenticated user cannot upload to an environment they don't own."""
    from app.main import app as _app  # noqa: PLC0415

    async with AsyncClient(
        transport=ASGITransport(app=_app), base_url="http://test"
    ) as other:
        reg = await other.post(
            "/api/v1/auth/register",
            json={
                "email": "other-owner@example.com",
                "password": "password999",
                "name": "Other Owner",
            },
        )
        assert reg.status_code == 201, reg.text
        other.headers.update({"Authorization": f"Bearer {reg.json()['access_token']}"})
        resp = await other.post(
            f"/api/v1/environments/{environment_id}/files/demand",
            files={"file": ("x.csv", io.BytesIO(b"a,b"), "text/csv")},
        )
    assert resp.status_code == 404
