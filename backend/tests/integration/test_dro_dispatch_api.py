"""Integration tests for /api/v1/dro-dispatch endpoints on digires_test."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.main import app
from app.models.asset import Asset
from app.models.enums import AssetType
from app.models.lec import LEC


def _api_payload(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "dt_hours": 1.0,
        "da_import_price_eur_per_kwh": [0.10, 0.11, 0.12, 0.14, 0.15, 0.16, 0.13, 0.11],
        "da_export_price_eur_per_kwh": [0.09, 0.10, 0.11, 0.13, 0.14, 0.15, 0.12, 0.10],
        "imb_deficit_price_eur_per_kwh": [
            0.32,
            0.34,
            0.38,
            0.44,
            0.46,
            0.42,
            0.36,
            0.30,
        ],
        "imb_surplus_price_eur_per_kwh": [
            0.03,
            0.03,
            0.04,
            0.05,
            0.05,
            0.04,
            0.03,
            0.03,
        ],
        "wasserstein_radius_kwh": 12.0,
        "support_margin_kw": 12.0,
        "scenarios": [
            {
                "scenario_id": "sunny_low",
                "probability": 0.30,
                "demand_kw": [18.0, 22.0, 26.0, 28.0, 26.0, 24.0, 22.0, 18.0],
                "pv_kw": [0.0, 4.0, 14.0, 24.0, 22.0, 12.0, 2.0, 0.0],
            },
            {
                "scenario_id": "nominal",
                "probability": 0.45,
                "demand_kw": [20.0, 25.0, 30.0, 32.0, 30.0, 28.0, 25.0, 20.0],
                "pv_kw": [0.0, 2.0, 10.0, 16.0, 15.0, 8.0, 1.0, 0.0],
            },
            {
                "scenario_id": "overcast_high",
                "probability": 0.25,
                "demand_kw": [23.0, 29.0, 35.0, 38.0, 36.0, 33.0, 29.0, 23.0],
                "pv_kw": [0.0, 0.5, 4.0, 6.0, 5.0, 2.0, 0.0, 0.0],
            },
        ],
        "out_of_sample_shift": {
            "mean_shift_kw": 3.5,
            "variance_scale": 1.30,
            "tail_spike_kw": 12.0,
            "tail_probability": 0.25,
            "n_test_scenarios": 20,
            "seed": 42,
        },
    }
    data.update(overrides)
    return data


async def test_dro_dispatch_requires_authentication(client: AsyncClient) -> None:
    resp_solve = await client.post("/api/v1/dro-dispatch/solve", json=_api_payload())
    assert resp_solve.status_code == 401

    frontier_payload = _api_payload()
    frontier_payload.pop("wasserstein_radius_kwh")
    resp_frontier = await client.post(
        "/api/v1/dro-dispatch/radius-frontier", json=frontier_payload
    )
    assert resp_frontier.status_code == 401


async def test_dro_dispatch_solve_with_db_environment_hydration_and_zero_radius_parity(
    auth_client: AsyncClient,
    environment_id: int,
    db: AsyncSession,
) -> None:
    db.add(
        Asset(
            name="Site BESS",
            asset_type=AssetType.BATTERY,
            capacity_kw=25.0,
            storage_kwh=60.0,
            efficiency=0.95,
            environment_id=environment_id,
        )
    )
    db.add(
        LEC(
            name="Main Transformer",
            transformer_capacity_kw=120.0,
            environment_id=environment_id,
        )
    )
    await db.commit()

    # 1. Zero radius parity with empirical SAA
    resp_zero = await auth_client.post(
        "/api/v1/dro-dispatch/solve",
        json=_api_payload(environment_id=environment_id, wasserstein_radius_kwh=0.0),
    )
    assert resp_zero.status_code == 200, resp_zero.text
    body_zero = resp_zero.json()
    assert body_zero["data_source"] == "database_environment_with_user_scenarios"
    assert body_zero["baseline_delta"]["da_hedge_shift_kwh"] == pytest.approx(
        0.0, abs=1e-6
    )
    assert body_zero["baseline_delta"]["price_of_robustness_eur"] == pytest.approx(
        0.0, abs=1e-6
    )
    assert body_zero["baseline_delta"]["all_physics_bounds_respected"] is True

    # 2. Positive Wasserstein radius with hydrated environment
    resp_dro = await auth_client.post(
        "/api/v1/dro-dispatch/solve",
        json=_api_payload(environment_id=environment_id, wasserstein_radius_kwh=12.0),
    )
    assert resp_dro.status_code == 200, resp_dro.text
    body_dro = resp_dro.json()
    assert body_dro["data_source"] == "database_environment_with_user_scenarios"
    assert len(body_dro["hydration_notes"]) >= 3
    assert body_dro["baseline_delta"]["da_hedge_shift_kwh"] > 0.5
    assert body_dro["baseline_delta"]["oos_cvar95_vs_p50_delta_eur"] < 0.0
    assert body_dro["baseline_delta"]["all_physics_bounds_respected"] is True


async def test_dro_radius_frontier_and_foreign_environment_404(
    auth_client: AsyncClient,
    environment_id: int,
) -> None:
    frontier_payload = _api_payload(
        environment_id=environment_id,
        radii_kwh=[0.0, 2.5, 6.0, 12.0, 24.0],
    )
    frontier_payload.pop("wasserstein_radius_kwh")

    resp = await auth_client.post(
        "/api/v1/dro-dispatch/radius-frontier",
        json=frontier_payload,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["monotonicity_verified"] is True
    assert len(body["points"]) == 5
    assert body["recommended_radius_kwh"] >= 0.0

    # Non-existent environment_id -> 404
    resp_missing = await auth_client.post(
        "/api/v1/dro-dispatch/solve",
        json=_api_payload(environment_id=999_999),
    )
    assert resp_missing.status_code == 404

    # Foreign user attempting to access auth_client's environment_id -> 404
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as other_client:
        reg = await other_client.post(
            "/api/v1/auth/register",
            json={
                "email": f"foreign-{uuid.uuid4().hex[:8]}@example.com",
                "password": "testpassword123",
                "name": "Foreign User",
            },
        )
        assert reg.status_code == 201
        other_headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
        resp_foreign = await other_client.post(
            "/api/v1/dro-dispatch/solve",
            headers=other_headers,
            json=_api_payload(environment_id=environment_id),
        )
        assert resp_foreign.status_code == 404


async def test_dro_dispatch_strict_schema_validation(auth_client: AsyncClient) -> None:
    # extra="forbid" rejects unknown keys
    resp_extra = await auth_client.post(
        "/api/v1/dro-dispatch/solve",
        json=_api_payload(unexpected_field=123),
    )
    assert resp_extra.status_code == 422

    # < 2 distinct radii rejected
    frontier_payload = _api_payload(radii_kwh=[5.0, 5.0])
    frontier_payload.pop("wasserstein_radius_kwh")
    resp_dup = await auth_client.post(
        "/api/v1/dro-dispatch/radius-frontier",
        json=frontier_payload,
    )
    assert resp_dup.status_code == 422
