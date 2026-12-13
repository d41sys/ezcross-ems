"""Integration API tests for Heavy Industry & Offshore Hybrid Export endpoints."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.database import get_db
from app.main import app
from tests.conftest import TestSession
from tests.services.test_heavy_industry_offshore_service import (
    _sample_kiln_tmp_payload,
    _sample_offshore_payload,
    _sample_smelter_eaf_payload,
)

BASE = "/api/v1/heavy-industry-offshore"


@pytest.mark.asyncio
async def test_all_three_endpoints_return_200_with_non_zero_savings(
    auth_client: AsyncClient,
) -> None:
    r1 = await auth_client.post(
        f"{BASE}/kiln-tmp-portfolio", json=_sample_kiln_tmp_payload()
    )
    assert r1.status_code == 200, r1.text
    b1 = r1.json()
    assert b1["status"] == "optimal"
    assert b1["kpis"]["cost_savings_eur"] > 0.0
    assert b1["kpis"]["moisture_spec_met"] is True
    assert b1["kpis"]["feeder_cap_met"] is True

    r2 = await auth_client.post(
        f"{BASE}/smelter-eaf-interruptible", json=_sample_smelter_eaf_payload()
    )
    assert r2.status_code == 200, r2.text
    b2 = r2.json()
    assert b2["portfolio_kpis"]["net_cost_savings_eur"] > 0.0
    assert b2["portfolio_kpis"]["total_reserve_and_interruptible_revenue_eur"] > 0.0
    assert b2["portfolio_kpis"]["max_dispatch_economics_parity_error_eur"] < 1e-6

    r3 = await auth_client.post(
        f"{BASE}/offshore-hybrid-park", json=_sample_offshore_payload()
    )
    assert r3.status_code == 200, r3.text
    b3 = r3.json()
    assert b3["economics"]["net_revenue_gain_eur"] > 0.0
    assert b3["economics"]["h2_production_tonnes"] > 0.0
    assert b3["economics"]["baseline_dominance_verified"] is True


@pytest.mark.asyncio
async def test_endpoints_require_authentication(client: AsyncClient) -> None:
    for path, payload in (
        ("kiln-tmp-portfolio", _sample_kiln_tmp_payload()),
        ("smelter-eaf-interruptible", _sample_smelter_eaf_payload()),
        ("offshore-hybrid-park", _sample_offshore_payload()),
    ):
        resp = await client.post(f"{BASE}/{path}", json=payload)
        assert resp.status_code == 401


@pytest.mark.asyncio
async def test_raw_non_finite_json_constants_return_422_never_500(
    auth_client: AsyncClient,
) -> None:
    for token in ("NaN", "Infinity", "-Infinity"):
        raw = (
            '{"electricity_prices_eur_per_mwh": [50.0, '
            + token
            + ', 60.0, 70.0], "gas_prices_eur_per_mwh": 40.0, "tmp": {}, "kiln": {}}'
        )
        resp = await auth_client.post(
            f"{BASE}/kiln-tmp-portfolio",
            content=raw,
            headers={"Content-Type": "application/json"},
        )
        assert resp.status_code == 422, (
            f"Expected 422 for {token}, got {resp.status_code}: {resp.text}"
        )
        assert "non-finite" in resp.json()["detail"].lower()


@pytest.mark.asyncio
async def test_extra_fields_and_domain_traps_return_422(
    auth_client: AsyncClient,
) -> None:
    # 1. Extra field forbidden
    extra_payload = _sample_kiln_tmp_payload(unexpected_field=123)
    resp = await auth_client.post(f"{BASE}/kiln-tmp-portfolio", json=extra_payload)
    assert resp.status_code == 422

    # 2. Kiln moisture order violation
    bad_kiln = _sample_kiln_tmp_payload()
    bad_kiln["kiln"]["equilibrium_moisture"] = 0.08
    bad_kiln["kiln"]["target_final_moisture"] = 0.05
    resp = await auth_client.post(f"{BASE}/kiln-tmp-portfolio", json=bad_kiln)
    assert resp.status_code == 422

    # 3. EAF specifying BOTH target_heats and target_tonnes -> 422
    both_targets = _sample_smelter_eaf_payload()
    both_targets["eaf"]["target_tonnes"] = 600.0
    resp = await auth_client.post(
        f"{BASE}/smelter-eaf-interruptible", json=both_targets
    )
    assert resp.status_code == 422

    # 4. Neither smelter nor eaf -> 422
    resp = await auth_client.post(f"{BASE}/smelter-eaf-interruptible", json={})
    assert resp.status_code == 422

    # 5. Offshore electrolyser SEC below H2 LHV thermodynamic floor (33.33 kWh/kg) -> 422
    bad_sec = _sample_offshore_payload()
    bad_sec["electrolyser"]["sec_nominal_kwh_per_kg"] = 25.0
    resp = await auth_client.post(f"{BASE}/offshore-hybrid-park", json=bad_sec)
    assert resp.status_code == 422

    # 6. Offshore HVAC cable missing voltage_kv -> 422
    bad_cable = _sample_offshore_payload()
    bad_cable["cable"].pop("voltage_kv")
    resp = await auth_client.post(f"{BASE}/offshore-hybrid-park", json=bad_cable)
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_live_db_hydration_and_foreign_environment_idor_404(
    auth_client: AsyncClient,
) -> None:
    # Create owned LEC environment with assets
    env_resp = await auth_client.post(
        "/api/v1/environments",
        json={
            "name": "North Sea Industrial Hub",
            "environment_type": "LEC",
            "country": "NL",
        },
    )
    assert env_resp.status_code == 201, env_resp.text
    env_id = int(env_resp.json()["id"])

    lec_resp = await auth_client.post(
        f"/api/v1/environments/{env_id}/lecs",
        json={"name": "HV Substation", "transformer_capacity_kw": 60_000.0},
    )
    assert lec_resp.status_code == 201, lec_resp.text

    bldg_resp = await auth_client.post(
        f"/api/v1/environments/{env_id}/buildings",
        json={
            "name": "Offshore Collector Platform",
            "building_type": "PRODUCTION",
            "floor_area_m2": 2500.0,
            "num_floors": 2,
        },
    )
    assert bldg_resp.status_code == 201, bldg_resp.text
    building_id = int(bldg_resp.json()["id"])

    pv_resp = await auth_client.post(
        f"/api/v1/environments/{env_id}/assets",
        json={
            "name": "Floating PV",
            "asset_type": "SOLAR_PV",
            "capacity_kw": 50_000.0,
            "building_id": building_id,
        },
    )
    assert pv_resp.status_code == 201, pv_resp.text

    # Hydrate kiln+TMP with owned environment (60,000 kW -> 60.0 MW)
    hyd_kiln = await auth_client.post(
        f"{BASE}/kiln-tmp-portfolio",
        json=_sample_kiln_tmp_payload(environment_id=env_id),
    )
    assert hyd_kiln.status_code == 200, hyd_kiln.text
    prov = hyd_kiln.json()["hydrated_from_environment"]
    assert prov["environment_id"] == env_id
    assert prov["kw_to_mw_factor"] == 0.001
    assert prov["applied_fields"]["feeder_cap_mw"] == 60.0

    # Hydrate offshore with owned environment (50,000 kW PV -> 50.0 MW FPV)
    hyd_off = await auth_client.post(
        f"{BASE}/offshore-hybrid-park",
        json=_sample_offshore_payload(environment_id=env_id),
    )
    assert hyd_off.status_code == 200, hyd_off.text
    assert (
        hyd_off.json()["hydrated_from_environment"]["applied_fields"][
            "generation.fpv_dc_capacity_mw"
        ]
        == 50.0
    )

    # Missing environment_id -> 404
    missing = await auth_client.post(
        f"{BASE}/kiln-tmp-portfolio",
        json=_sample_kiln_tmp_payload(environment_id=999_999),
    )
    assert missing.status_code == 404

    # Register a second user and verify IDOR returns 404 on first user's environment
    async def override_get_db() -> Any:
        async with TestSession() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as other_client:
        uid = uuid.uuid4().hex[:8]
        reg = await other_client.post(
            "/api/v1/auth/register",
            json={
                "email": f"other-{uid}@example.com",
                "password": "testpassword123",
                "name": "Other User",
            },
        )
        assert reg.status_code == 201
        token = reg.json()["access_token"]
        idor_resp = await other_client.post(
            f"{BASE}/offshore-hybrid-park",
            json=_sample_offshore_payload(environment_id=env_id),
            headers={"Authorization": f"Bearer {token}"},
        )
        assert idor_resp.status_code == 404
