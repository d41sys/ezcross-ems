"""Integration tests for /api/v1/market-compliance endpoints with real DB hydration."""

from __future__ import annotations

import uuid

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app


@pytest.mark.asyncio
async def test_nc_dr_audit_presets_and_db_environment_hydration(
    auth_client: AsyncClient,
    environment_id: int,
) -> None:
    """POST /nc-dr-audit works for clean & sandbagging presets and hydrates owned DB env."""
    # Add an LEC & PV/BESS asset to prove DB hydration
    lec_resp = await auth_client.post(
        f"/api/v1/environments/{environment_id}/lecs",
        json={"name": "Main Substation LEC", "transformer_capacity_kw": 600.0},
    )
    assert lec_resp.status_code == 201

    bldg_resp = await auth_client.post(
        f"/api/v1/environments/{environment_id}/buildings",
        json={
            "name": "Office Block A",
            "building_type": "OFFICE",
            "floor_area_m2": 2500.0,
        },
    )
    assert bldg_resp.status_code == 201
    bldg_id = bldg_resp.json()["id"]

    pv_resp = await auth_client.post(
        "/api/v1/assets",
        json={
            "name": "Rooftop PV",
            "asset_type": "SOLAR_PV",
            "capacity_kw": 250.0,
            "building_id": bldg_id,
        },
    )
    assert pv_resp.status_code == 201

    bess_resp = await auth_client.post(
        "/api/v1/assets",
        json={
            "name": "Site BESS",
            "asset_type": "BATTERY",
            "capacity_kw": 150.0,
            "storage_kwh": 300.0,
            "efficiency": 0.92,
            "building_id": bldg_id,
        },
    )
    assert bess_resp.status_code == 201

    # 1. Clean weather shift with DB environment hydration
    clean_resp = await auth_client.post(
        "/api/v1/market-compliance/nc-dr-audit",
        json={"preset": "clean_weather_shift_nl", "environment_id": environment_id},
    )
    assert clean_resp.status_code == 200
    clean = clean_resp.json()
    assert clean["data_source"] == "database_environment_with_sample_profile"
    assert clean["environment_context"]["environment_id"] == environment_id
    assert clean["environment_context"]["transformer_capacity_kw"] == pytest.approx(
        600.0
    )
    assert clean["environment_context"]["pv_capacity_kw"] == pytest.approx(250.0)
    assert clean["environment_context"]["bess_storage_kwh"] == pytest.approx(300.0)
    assert clean["benchmark"]["all_settlements_conserved"] is True
    assert clean["gaming_audit"]["risk_tier"] == "low"

    # 2. +30% sandbagging preset triggers high gaming risk & positive unearned payout
    sandbag_resp = await auth_client.post(
        "/api/v1/market-compliance/nc-dr-audit",
        json={"preset": "pre_event_sandbagging_30pct"},
    )
    assert sandbag_resp.status_code == 200
    sandbag = sandbag_resp.json()
    assert sandbag["benchmark"]["all_settlements_conserved"] is True
    assert sandbag["gaming_audit"]["risk_tier"] == "high"
    assert sandbag["gaming_audit"]["unearned_payout_eur"] > 0.0
    for method in sandbag["benchmark"]["methods"]:
        total = method["aggregator_settlement_eur"] + method["brp_transfer_eur"]
        assert abs(total - method["fair_dmd_value_eur"]) <= 1e-6


@pytest.mark.asyncio
async def test_mtu_15min_impact_and_tenant_isolation(
    auth_client: AsyncClient,
    environment_id: int,
) -> None:
    """POST /mtu-15min-impact conserves energy <= 1e-9 and blocks foreign environment_id with 404."""
    ok_resp = await auth_client.post(
        "/api/v1/market-compliance/mtu-15min-impact",
        json={
            "preset": "nl_solar_ramp_negative_prices",
            "environment_id": environment_id,
        },
    )
    assert ok_resp.status_code == 200
    body = ok_resp.json()
    assert body["energy_conserved"] is True
    assert body["energy_conservation_error_kwh"] <= 1e-9
    assert body["peak_15min_kw"] >= body["peak_60min_kw"]
    assert body["environment_context"]["environment_id"] == environment_id

    # Register a second user and verify foreign environment_id -> 404 on BOTH endpoints
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as other_client:
        uid = uuid.uuid4().hex[:8]
        reg = await other_client.post(
            "/api/v1/auth/register",
            json={
                "email": f"other-compliance-{uid}@example.com",
                "password": "testpassword123",
                "name": "Other User",
            },
        )
        assert reg.status_code == 201
        headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

        foreign_dr = await other_client.post(
            "/api/v1/market-compliance/nc-dr-audit",
            json={"preset": "clean_weather_shift_nl", "environment_id": environment_id},
            headers=headers,
        )
        assert foreign_dr.status_code == 404

        foreign_mtu = await other_client.post(
            "/api/v1/market-compliance/mtu-15min-impact",
            json={
                "preset": "be_capacity_peak_15min",
                "environment_id": environment_id,
            },
            headers=headers,
        )
        assert foreign_mtu.status_code == 404


@pytest.mark.asyncio
async def test_market_compliance_rejects_422_and_401(
    auth_client: AsyncClient,
) -> None:
    """Reject non-multiple-of-4 MTU series, NaN/Inf, extra fields (422), and unauth (401)."""
    # Non-multiple-of-4 15-min array -> 422
    bad_len = await auth_client.post(
        "/api/v1/market-compliance/mtu-15min-impact",
        json={
            "load_15min_kw": [100.0] * 6,
            "pv_15min_kw": [10.0] * 6,
            "price_15min_eur_per_mwh": [60.0] * 6,
        },
    )
    assert bad_len.status_code == 422

    # Extra unknown field forbidden -> 422
    extra_field = await auth_client.post(
        "/api/v1/market-compliance/nc-dr-audit",
        json={"preset": "clean_weather_shift_nl", "unexpected_key": 123},
    )
    assert extra_field.status_code == 422

    # Non-finite string tokens ("NaN", "Infinity") -> 422
    for bad_token in ("NaN", "Infinity", "-Infinity"):
        nan_resp = await auth_client.post(
            "/api/v1/market-compliance/mtu-15min-impact",
            json={"capacity_tariff_eur_per_kw": bad_token},
        )
        assert nan_resp.status_code == 422

    # Unauthenticated request -> 401
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as anon:
        unauth = await anon.post(
            "/api/v1/market-compliance/nc-dr-audit",
            json={"preset": "clean_weather_shift_nl"},
        )
        assert unauth.status_code == 401
