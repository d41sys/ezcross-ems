"""Tests for the environment run export endpoint."""

import pytest
from httpx import AsyncClient


async def _setup(client: AsyncClient) -> tuple[dict[str, str], int, int]:
    """Register a user, create an environment, and create a completed run."""
    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "export@example.com",
            "password": "password123",
            "name": "Export User",
        },
    )
    assert reg.status_code == 201, reg.text
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    env = await client.post(
        "/api/v1/environments",
        json={"name": "Export Env", "environment_type": "BUILDING", "country": "NL"},
        headers=headers,
    )
    assert env.status_code == 201, env.text
    env_id = env.json()["id"]

    run = await client.post(
        f"/api/v1/environments/{env_id}/runs",
        json={
            "algorithm": "rule_based",
            "selected_simulation_ids": [],
            "input_metadata_snapshot": {},
            "status": "COMPLETED",
        },
        headers=headers,
    )
    assert run.status_code == 201, run.text
    run_id = run.json()["id"]
    return headers, env_id, run_id


@pytest.mark.asyncio
async def test_export_xlsx_returns_file(client: AsyncClient) -> None:
    """GET export with format=xlsx should return an Excel binary response."""
    headers, env_id, run_id = await _setup(client)

    resp = await client.get(
        f"/api/v1/environments/{env_id}/runs/{run_id}/export?format=xlsx",
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    assert "spreadsheetml" in resp.headers["content-type"]
    assert "attachment" in resp.headers["content-disposition"]
    assert resp.headers["content-disposition"].endswith('.xlsx"')
    # Excel files start with PK (zip)
    assert resp.content[:2] == b"PK"


@pytest.mark.asyncio
async def test_export_run_not_found(client: AsyncClient) -> None:
    """Export endpoint should return 404 for a non-existent run."""
    headers, env_id, _ = await _setup(client)

    resp = await client.get(
        f"/api/v1/environments/{env_id}/runs/99999/export?format=xlsx",
        headers=headers,
    )
    assert resp.status_code == 404
