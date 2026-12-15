"""DB-backed HTTP integration tests for /api/v1/clean-energy-compliance/* endpoints."""

from __future__ import annotations

import uuid

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app


async def _register_second_user_headers() -> tuple[dict[str, str], int]:
    """Create a second user and return their auth headers plus a foreign environment ID."""
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as other_client:
        uid = uuid.uuid4().hex[:8]
        reg = await other_client.post(
            "/api/v1/auth/register",
            json={
                "email": f"foreign-{uid}@example.com",
                "password": "testpassword123",
                "name": "Foreign User",
            },
        )
        assert reg.status_code == 201, reg.text
        headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
        env_resp = await other_client.post(
            "/api/v1/environments",
            headers=headers,
            json={
                "name": "Foreign Private Campus",
                "environment_type": "LEC",
                "country": "BE",
            },
        )
        assert env_resp.status_code == 201, env_resp.text
        return headers, int(env_resp.json()["id"])


async def _seed_owned_campus_environment(auth_client: AsyncClient) -> int:
    """Create an owned NL environment with a building, PV, BESS, and EV charger."""
    env_resp = await auth_client.post(
        "/api/v1/environments",
        json={
            "name": "Eindhoven Lab Campus",
            "environment_type": "LEC",
            "country": "NL",
        },
    )
    assert env_resp.status_code == 201, env_resp.text
    env_id = int(env_resp.json()["id"])

    b_resp = await auth_client.post(
        f"/api/v1/environments/{env_id}/buildings",
        json={
            "name": "Main Research Hall",
            "building_type": "OFFICE",
            "floor_area_m2": 5000.0,
        },
    )
    assert b_resp.status_code == 201, b_resp.text
    building_id = int(b_resp.json()["id"])

    for asset_payload in (
        {
            "name": "Campus Rooftop PV",
            "asset_type": "SOLAR_PV",
            "capacity_kw": 2500.0,
            "building_id": building_id,
        },
        {
            "name": "Campus BESS",
            "asset_type": "BATTERY",
            "capacity_kw": 1500.0,
            "storage_kwh": 6000.0,
            "efficiency": 0.95,
            "building_id": building_id,
        },
        {
            "name": "EV Fast Hub",
            "asset_type": "EV_CHARGER",
            "capacity_kw": 150.0,
            "building_id": building_id,
        },
    ):
        a_resp = await auth_client.post("/api/v1/assets", json=asset_payload)
        assert a_resp.status_code == 201, a_resp.text

    return env_id


@pytest.mark.asyncio
async def test_clean_energy_compliance_requires_authentication(
    client: AsyncClient,
) -> None:
    resp = await client.get("/api/v1/clean-energy-compliance/sri-catalogue")
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_sri_catalogue_endpoint(auth_client: AsyncClient) -> None:
    resp_a = await auth_client.get(
        "/api/v1/clean-energy-compliance/sri-catalogue", params={"method": "A"}
    )
    assert resp_a.status_code == 200, resp_a.text
    body_a = resp_a.json()
    assert body_a["method"] == "A"
    assert body_a["service_count"] == 27
    assert "MC-30" in body_a["services"]

    resp_b = await auth_client.get(
        "/api/v1/clean-energy-compliance/sri-catalogue", params={"method": "B"}
    )
    assert resp_b.status_code == 200, resp_b.text
    assert resp_b.json()["service_count"] == 54


@pytest.mark.asyncio
async def test_epbd_sri_endpoint_preset_hydration_and_ownership(
    auth_client: AsyncClient,
) -> None:
    # 1. Preset run
    resp = await auth_client.post(
        "/api/v1/clean-energy-compliance/epbd-sri",
        json={"preset": "nl_campus", "budget_eur_override": 85000.0},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["is_sample"] is True
    assert data["summary"]["post_retrofit_sri_pct"] > data["summary"]["sri_pct"]
    assert data["epbd_compliance"]["country"] == "NL"

    # 2. Owned DB environment hydration
    env_id = await _seed_owned_campus_environment(auth_client)
    hyd_resp = await auth_client.post(
        "/api/v1/clean-energy-compliance/epbd-sri",
        json={"environment_id": env_id},
    )
    assert hyd_resp.status_code == 200, hyd_resp.text
    hyd_data = hyd_resp.json()
    assert hyd_data["hydration"]["environment_id"] == env_id
    assert hyd_data["hydration"]["total_floor_area_m2"] == pytest.approx(5000.0)
    assert hyd_data["hydration"]["solar_pv_kw"] == pytest.approx(2500.0)
    assert hyd_data["epbd_compliance"]["solar"]["installed_solar_kwp"] == pytest.approx(
        2500.0
    )

    # 3. Foreign environment must return 404
    _, foreign_env_id = await _register_second_user_headers()
    foreign_resp = await auth_client.post(
        "/api/v1/clean-energy-compliance/epbd-sri",
        json={"environment_id": foreign_env_id},
    )
    assert foreign_resp.status_code == 404


@pytest.mark.asyncio
async def test_hourly_goo_endpoint_db_mw_conversion_and_ownership(
    auth_client: AsyncClient,
) -> None:
    env_id = await _seed_owned_campus_environment(auth_client)
    resp = await auth_client.post(
        "/api/v1/clean-energy-compliance/hourly-goo",
        json={"environment_id": env_id, "horizon_hours": 72},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["hydration"]["solar_pv_mw"] == pytest.approx(2.5)
    assert data["hydration"]["battery_power_mw"] == pytest.approx(1.5)
    assert data["hydration"]["battery_energy_mwh"] == pytest.approx(6.0)
    assert (
        data["accounting"]["optimized_hourly_cfe_score"]
        >= data["accounting"]["baseline_hourly_cfe_score"]
    )
    assert data["storage_dispatch"]["enabled"] is True
    assert data["storage_dispatch"]["initial_soc_mwh"] == pytest.approx(1.5)

    # Foreign environment -> 404
    _, foreign_env_id = await _register_second_user_headers()
    foreign_resp = await auth_client.post(
        "/api/v1/clean-energy-compliance/hourly-goo",
        json={"environment_id": foreign_env_id},
    )
    assert foreign_resp.status_code == 404


@pytest.mark.asyncio
async def test_ppa_hedge_endpoint_validation_and_reconciliation(
    auth_client: AsyncClient,
) -> None:
    # 1. Valid Two-Way CfD collar preset
    resp = await auth_client.post(
        "/api/v1/clean-energy-compliance/ppa-hedge",
        json={"preset": "two_way_cfd_collar", "horizon_hours": 168},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["cashflow_reconciled"] is True
    assert data["hedged_variance_bucket_eur2"] < data["merchant_variance_bucket_eur2"]
    assert data["variance_reduction_pct"] > 0.0
    assert data["capture_metrics"]["total_generation_mwh"] > 0.0

    # 2. Reject NaN via raw JSON body -> 422
    nan_resp = await auth_client.post(
        "/api/v1/clean-energy-compliance/ppa-hedge",
        content='{"preset": "pap_ppa", "strike_eur_per_mwh": NaN}',
        headers={"Content-Type": "application/json"},
    )
    assert nan_resp.status_code == 422

    # 3. Reject multi-contract curtail_on_negative -> 422
    bad_overlay = await auth_client.post(
        "/api/v1/clean-energy-compliance/ppa-hedge",
        json={
            "preset": "pap_ppa",
            "contracts": [
                {
                    "hedge_type": "ppa",
                    "contract_type": "pay_as_produced",
                    "strike_eur_per_mwh": 68.0,
                    "hedge_ratio": 0.5,
                    "negative_price_rule": "curtail_on_negative",
                },
                {
                    "hedge_type": "two_way_cfd",
                    "strike_eur_per_mwh": 70.0,
                    "collar_low_eur_per_mwh": 60.0,
                    "collar_high_eur_per_mwh": 80.0,
                },
            ],
        },
    )
    assert bad_overlay.status_code == 422

    # 4. Reject both generation_mw and generation_kw -> 422
    both_gen = await auth_client.post(
        "/api/v1/clean-energy-compliance/ppa-hedge",
        json={
            "generation_mw": [1.0] * 24,
            "generation_kw": [1000.0] * 24,
            "spot_price_eur_per_mwh": [50.0] * 24,
            "hedge_type": "ppa",
            "contract_type": "pay_as_produced",
            "strike_eur_per_mwh": 60.0,
        },
    )
    assert both_gen.status_code == 422

    # 5. Foreign environment -> 404
    _, foreign_env_id = await _register_second_user_headers()
    foreign_resp = await auth_client.post(
        "/api/v1/clean-energy-compliance/ppa-hedge",
        json={"preset": "pap_ppa", "environment_id": foreign_env_id},
    )
    assert foreign_resp.status_code == 404
