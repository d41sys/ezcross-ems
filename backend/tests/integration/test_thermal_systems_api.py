"""Integration tests for /api/v1/thermal-systems/* against PostgreSQL digires_test."""

from __future__ import annotations

import uuid

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.database import get_db
from app.main import app
from tests.conftest import TestSession


def _chp_body(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "heat_demand_kw": [6000.0, 7500.0, 8800.0, 8200.0, 7000.0, 6200.0],
        "elec_demand_kw": [2800.0, 3600.0, 4400.0, 4100.0, 3400.0, 2900.0],
        "elec_price_eur_per_kwh": [0.06, 0.12, 0.20, 0.18, 0.11, 0.07],
        "fuel_price_eur_per_kwh": 0.045,
        "carbon_price_eur_per_ton": 65.0,
        "p_rated_kw": 4500.0,
        "eta_e_rated": 0.36,
        "eta_th_rated": 0.52,
        "compare_modes": True,
    }
    body.update(overrides)
    return body


def _hybrid_hp_body(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "outdoor_temp_c": [-4.0, -2.0, 1.0, 3.0, 0.0, -3.0],
        "heat_demand_kw": [7.5, 6.8, 5.6, 4.8, 6.2, 7.2],
        "hp_rated_thermal_kw": 6.0,
        "boiler_rated_thermal_kw": 24.0,
        "elec_import_price_eur_per_kwh": [0.18, 0.22, 0.16, 0.15, 0.34, 0.24],
        "gas_price_eur_per_kwh": 0.11,
        "step_hours": 1.0,
    }
    body.update(overrides)
    return body


def _tes_body(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "q_discharge_kw": [0.8, 1.4, 2.8, 2.0, 1.0, 0.6] * 8,
        "num_nodes": 8,
        "volume_l": 500.0,
        "p_hp_elec_max_kw": 4.0,
        "pasteurization_enabled": True,
        "pasteurization_interval_hours": 24.0,
        "pasteurization_temp_c": 62.0,
        "pasteurization_hold_hours": 1.0,
    }
    body.update(overrides)
    return body


def _ates_body(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "heating_demand_kw": [
            420.0,
            380.0,
            290.0,
            170.0,
            65.0,
            15.0,
            5.0,
            5.0,
            45.0,
            165.0,
            295.0,
            400.0,
        ],
        "cooling_demand_kw": [
            10.0,
            10.0,
            25.0,
            55.0,
            120.0,
            210.0,
            260.0,
            245.0,
            130.0,
            45.0,
            15.0,
            10.0,
        ],
        "ambient_temp_c": [
            2.5,
            3.2,
            6.2,
            9.8,
            14.0,
            18.5,
            20.2,
            19.8,
            15.4,
            11.0,
            6.5,
            3.5,
        ],
        "step_hours": 730.0,
        "electricity_import_price_eur_per_kwh": 0.22,
        "electricity_export_price_eur_per_kwh": 0.07,
        "max_imbalance_ratio": 0.15,
        "regeneration_enabled": True,
        "regen_max_th_kw": 350.0,
    }
    body.update(overrides)
    return body


@pytest.mark.asyncio
async def test_thermal_systems_endpoints_require_auth(client: AsyncClient) -> None:
    for path, body in (
        ("/api/v1/thermal-systems/chp-system", _chp_body()),
        ("/api/v1/thermal-systems/bivalent-hybrid-hp", _hybrid_hp_body()),
        ("/api/v1/thermal-systems/stratified-tes", _tes_body()),
        ("/api/v1/thermal-systems/ates-seasonal", _ates_body()),
    ):
        resp = await client.post(path, json=body)
        assert resp.status_code == 401


@pytest.mark.asyncio
async def test_all_four_thermal_systems_endpoints_succeed(
    auth_client: AsyncClient,
) -> None:
    chp_resp = await auth_client.post(
        "/api/v1/thermal-systems/chp-system", json=_chp_body()
    )
    assert chp_resp.status_code == 200, chp_resp.text
    chp_data = chp_resp.json()
    assert chp_data["energy_reconciled"] is True
    assert chp_data["cost_reconciled"] is True
    assert chp_data["high_efficiency_chp"] is True
    assert set(chp_data["mode_comparison"].keys()) == {
        "heat_led",
        "power_led",
        "spark_spread",
    }

    hp_resp = await auth_client.post(
        "/api/v1/thermal-systems/bivalent-hybrid-hp", json=_hybrid_hp_body()
    )
    assert hp_resp.status_code == 200, hp_resp.text
    hp_data = hp_resp.json()
    assert hp_data["comparison"]["price_optimal_dominates_all"] is True
    assert "kpis" in hp_data["strategies"]["price_optimal_hybrid"]

    tes_resp = await auth_client.post(
        "/api/v1/thermal-systems/stratified-tes", json=_tes_body()
    )
    assert tes_resp.status_code == 200, tes_resp.text
    tes_data = tes_resp.json()
    assert tes_data["num_nodes"] == 8
    assert tes_data["energy_reconciled"] is True
    assert tes_data["cop_uplift_pct"] > 0.0
    assert tes_data["pasteurization_compliant"] is True

    ates_resp = await auth_client.post(
        "/api/v1/thermal-systems/ates-seasonal", json=_ates_body()
    )
    assert ates_resp.status_code == 200, ates_resp.text
    ates_data = ates_resp.json()
    assert ates_data["conservation"]["all_conserved"] is True
    assert ates_data["config"]["step_hours"] == pytest.approx(730.0)
    assert ates_data["kpis"]["compliant_before_regen"] is False
    assert ates_data["kpis"]["compliant_after_regen"] is True


@pytest.mark.asyncio
async def test_environment_hydration_real_db_and_foreign_404(
    auth_client: AsyncClient,
) -> None:
    env_resp = await auth_client.post(
        "/api/v1/environments",
        json={
            "name": "Chalmers Thermal Hub",
            "environment_type": "LEC",
            "country": "SE",
        },
    )
    assert env_resp.status_code == 201, env_resp.text
    env_id = int(env_resp.json()["id"])

    for asset_payload in (
        {"name": "Campus CHP", "asset_type": "CHP", "capacity_kw": 4200.0},
        {"name": "Campus HP", "asset_type": "HEAT_PUMP", "capacity_kw": 12.0},
        {"name": "Peak Boiler", "asset_type": "BOILER", "capacity_kw": 30.0},
        {"name": "Roof PV", "asset_type": "SOLAR_PV", "capacity_kw": 150.0},
    ):
        a_resp = await auth_client.post(
            f"/api/v1/environments/{env_id}/assets", json=asset_payload
        )
        assert a_resp.status_code == 201, a_resp.text

    chp_resp = await auth_client.post(
        "/api/v1/thermal-systems/chp-system",
        json=_chp_body(environment_id=env_id, p_rated_kw=None),
    )
    assert chp_resp.status_code == 200, chp_resp.text
    chp_data = chp_resp.json()
    assert chp_data["rated_operating_point"]["p_rated_kw"] == pytest.approx(4200.0)
    hydrated = chp_data["hydrated_from_environment"]
    assert hydrated["environment_id"] == env_id
    assert hydrated["country"] == "SE"
    assert hydrated["asset_capacities_kw"]["CHP"] == pytest.approx(4200.0)
    assert hydrated["applied_defaults"]["grid_ef_kg_per_kwh"] == pytest.approx(0.04)

    hp_resp = await auth_client.post(
        "/api/v1/thermal-systems/bivalent-hybrid-hp",
        json=_hybrid_hp_body(
            environment_id=env_id,
            hp_rated_thermal_kw=None,
            boiler_rated_thermal_kw=None,
        ),
    )
    assert hp_resp.status_code == 200, hp_resp.text
    hp_hydrated = hp_resp.json()["hydrated_from_environment"]
    assert hp_hydrated["applied_defaults"]["hp_rated_thermal_kw"] == pytest.approx(12.0)
    assert hp_hydrated["applied_defaults"]["boiler_rated_thermal_kw"] == pytest.approx(
        30.0
    )

    # Nonexistent environment -> 404
    missing_resp = await auth_client.post(
        "/api/v1/thermal-systems/ates-seasonal",
        json=_ates_body(environment_id=999999),
    )
    assert missing_resp.status_code == 404

    # Foreign user accessing env_id -> 404
    async def override_get_db():  # type: ignore[no-untyped-def]
        async with TestSession() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as other_client:
            reg = await other_client.post(
                "/api/v1/auth/register",
                json={
                    "email": f"other-{uuid.uuid4().hex[:8]}@example.com",
                    "password": "testpassword123",
                    "name": "Other User",
                },
            )
            assert reg.status_code == 201
            other_headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
            foreign_resp = await other_client.post(
                "/api/v1/thermal-systems/chp-system",
                json=_chp_body(environment_id=env_id),
                headers=other_headers,
            )
            assert foreign_resp.status_code == 404
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_thermal_systems_validation_rejects_bad_inputs_422(
    auth_client: AsyncClient,
) -> None:
    # Extra unknown field (e.g. legacy trap key n_nodes / dt_hours) -> 422
    r1 = await auth_client.post(
        "/api/v1/thermal-systems/stratified-tes",
        json=_tes_body(n_nodes=8),
    )
    assert r1.status_code == 422

    r2 = await auth_client.post(
        "/api/v1/thermal-systems/ates-seasonal",
        json=_ates_body(dt_hours=1.0),
    )
    assert r2.status_code == 422

    # Oversized array (> 720) -> 422
    r3 = await auth_client.post(
        "/api/v1/thermal-systems/chp-system",
        json=_chp_body(
            heat_demand_kw=[100.0] * 721,
            elec_demand_kw=[100.0] * 721,
            elec_price_eur_per_kwh=0.1,
        ),
    )
    assert r3.status_code == 422

    # Length mismatch -> 422
    r4 = await auth_client.post(
        "/api/v1/thermal-systems/bivalent-hybrid-hp",
        json=_hybrid_hp_body(heat_demand_kw=[5.0, 6.0, 7.0, 8.0]),
    )
    assert r4.status_code == 422
