"""Integration tests for /api/v1/p2x-hydrogen/* endpoints against digires_test."""

from __future__ import annotations

import pytest
from httpx import AsyncClient


async def _register_and_auth_headers(
    client: AsyncClient, email: str, password: str = "securepass123"
) -> dict[str, str]:
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "name": "P2X Researcher"},
    )
    assert reg.status_code == 201
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert login.status_code == 200
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _value_chain_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "available_power_kw": [
            500.0,
            600.0,
            800.0,
            1100.0,
            1400.0,
            1750.0,
            1950.0,
            2000.0,
            1850.0,
            1600.0,
            1300.0,
            950.0,
            700.0,
            600.0,
            550.0,
            750.0,
            1050.0,
            1350.0,
            1650.0,
            1800.0,
            1500.0,
            1200.0,
            900.0,
            650.0,
        ],
        "rated_capacity_kw": 2000.0,
        "technology": "PEM",
        "timestep_hours": 1.0,
        "storage_capacity_kg": 1000.0,
        "initial_storage_kg": 250.0,
        "storage_pressure_bar": 350.0,
        "temporal_correlation": "hourly",
        "electricity_price_eur_per_kwh": 0.045,
        "h2_demand_kg": [18.0] * 24,
    }
    payload.update(overrides)
    return payload


def _gas_blending_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "elec_price_eur_per_kwh": [
            -0.015,
            -0.01,
            0.005,
            0.015,
            0.04,
            0.08,
            0.11,
            0.12,
            0.09,
            0.05,
            0.02,
            0.005,
            -0.02,
            -0.01,
            0.01,
            0.03,
            0.08,
            0.13,
            0.14,
            0.11,
            0.07,
            0.04,
            0.015,
            0.005,
        ],
        "gas_demand_kw_th": [1500.0] * 24,
        "gas_price_eur_per_kwh_th": 0.055,
        "curtailed_res_kw": [
            900.0,
            850.0,
            600.0,
            300.0,
            0.0,
            0.0,
            0.0,
            0.0,
            100.0,
            400.0,
            800.0,
            1100.0,
            1300.0,
            1200.0,
            900.0,
            500.0,
            0.0,
            0.0,
            0.0,
            0.0,
            100.0,
            300.0,
            600.0,
            750.0,
        ],
    }
    payload.update(overrides)
    return payload


def _hrs_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "h35_demand_kg": [
            15.0,
            10.0,
            10.0,
            15.0,
            25.0,
            35.0,
            45.0,
            50.0,
            40.0,
            30.0,
            25.0,
            30.0,
            35.0,
            30.0,
            25.0,
            35.0,
            45.0,
            50.0,
            40.0,
            30.0,
            20.0,
            15.0,
            15.0,
            10.0,
        ],
        "h70_demand_kg": [
            10.0,
            5.0,
            5.0,
            10.0,
            15.0,
            25.0,
            35.0,
            40.0,
            30.0,
            25.0,
            20.0,
            25.0,
            30.0,
            25.0,
            20.0,
            30.0,
            40.0,
            45.0,
            35.0,
            25.0,
            15.0,
            10.0,
            10.0,
            10.0,
        ],
        "electricity_price_eur_per_kwh": [
            0.02,
            0.015,
            0.015,
            0.02,
            0.04,
            0.08,
            0.12,
            0.14,
            0.11,
            0.07,
            0.04,
            0.025,
            0.015,
            0.02,
            0.035,
            0.07,
            0.13,
            0.15,
            0.14,
            0.10,
            0.06,
            0.04,
            0.025,
            0.02,
        ],
        "pv_generation_kw": [
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
            50.0,
            250.0,
            600.0,
            950.0,
            1250.0,
            1450.0,
            1550.0,
            1500.0,
            1350.0,
            1100.0,
            750.0,
            350.0,
            100.0,
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
        ],
        "electrolyser_max_power_kw": 3000.0,
        "storage_terminal_min_kg": 620.0,
    }
    payload.update(overrides)
    return payload


@pytest.mark.asyncio
async def test_p2x_endpoints_require_authentication(client: AsyncClient) -> None:
    r1 = await client.post(
        "/api/v1/p2x-hydrogen/value-chain", json=_value_chain_payload()
    )
    r2 = await client.post(
        "/api/v1/p2x-hydrogen/gas-blending", json=_gas_blending_payload()
    )
    r3 = await client.post(
        "/api/v1/p2x-hydrogen/refueling-station", json=_hrs_payload()
    )
    assert r1.status_code == 401
    assert r2.status_code == 401
    assert r3.status_code == 401


@pytest.mark.asyncio
async def test_p2x_all_three_endpoints_happy_path_and_baseline_deltas(
    client: AsyncClient,
) -> None:
    headers = await _register_and_auth_headers(client, "p2x-happy@example.com")

    vc = await client.post(
        "/api/v1/p2x-hydrogen/value-chain",
        headers=headers,
        json=_value_chain_payload(),
    )
    assert vc.status_code == 200
    vc_body = vc.json()
    assert vc_body["all_reconciled"] is True
    assert vc_body["summary"]["rfnbo_compliant"] is True
    assert vc_body["baseline_delta"]["baseline_label"] == (
        "Unconstrained grid-powered electrolysis"
    )
    assert vc_body["baseline_delta"]["ghg_intensity_delta_kg_co2e_per_kg_h2"] < 0.0
    assert vc_body["hydrated_from_environment"] is None

    gb = await client.post(
        "/api/v1/p2x-hydrogen/gas-blending",
        headers=headers,
        json=_gas_blending_payload(),
    )
    assert gb.status_code == 200
    gb_body = gb.json()
    assert gb_body["metadata"]["grid_spec"] == "L_gas"
    assert gb_body["kpis"]["all_constraints_compliant"] is True
    assert gb_body["kpis"]["total_p2g_gas_kwh_th"] > 0.0
    assert gb_body["kpis"]["net_savings_eur"] > 0.0

    hrs = await client.post(
        "/api/v1/p2x-hydrogen/refueling-station",
        headers=headers,
        json=_hrs_payload(),
    )
    assert hrs.status_code == 200
    hrs_body = hrs.json()
    assert hrs_body["dispatch"]["summary"]["total_h2_produced_kg"] > 0.0
    assert hrs_body["baseline_delta"]["cost_savings_eur"] > 0.0
    assert hrs_body["compliance"]["afir_compliant"] is True


@pytest.mark.asyncio
async def test_p2x_environment_hydration_and_owner_isolation(
    client: AsyncClient,
) -> None:
    owner_headers = await _register_and_auth_headers(client, "p2x-owner@example.com")
    other_headers = await _register_and_auth_headers(client, "p2x-other@example.com")

    # Create a Belgian environment with a Solar PV asset
    env_resp = await client.post(
        "/api/v1/environments",
        headers=owner_headers,
        json={
            "name": "Antwerp P2X Terminal",
            "environment_type": "LEC",
            "country": "BE",
        },
    )
    assert env_resp.status_code == 201
    env_id = env_resp.json()["id"]

    asset_resp = await client.post(
        f"/api/v1/environments/{env_id}/assets",
        headers=owner_headers,
        json={
            "name": "Port Rooftop PV",
            "asset_type": "SOLAR_PV",
            "capacity_kw": 850.0,
        },
    )
    assert asset_resp.status_code == 201

    # Owner hydrates BE defaults: H_gas for gas blending, 0.16 kgCO2e/kWh for value chain & HRS
    gb_resp = await client.post(
        "/api/v1/p2x-hydrogen/gas-blending",
        headers=owner_headers,
        json=_gas_blending_payload(environment_id=env_id),
    )
    assert gb_resp.status_code == 200
    gb_data = gb_resp.json()
    assert gb_data["metadata"]["grid_spec"] == "H_gas"
    assert gb_data["hydrated_from_environment"]["environment_id"] == env_id
    assert gb_data["hydrated_from_environment"]["country"] == "BE"
    assert gb_data["hydrated_from_environment"]["solar_pv_capacity_kw"] == 850.0
    assert "grid_spec" in gb_data["hydrated_from_environment"]["applied_defaults"]

    vc_resp = await client.post(
        "/api/v1/p2x-hydrogen/value-chain",
        headers=owner_headers,
        json=_value_chain_payload(environment_id=env_id),
    )
    assert vc_resp.status_code == 200
    assert (
        "grid_ef_kg_co2e_per_kwh"
        in vc_resp.json()["hydrated_from_environment"]["applied_defaults"]
    )

    # Other user cannot hydrate owner's environment -> 404
    forbidden_resp = await client.post(
        "/api/v1/p2x-hydrogen/value-chain",
        headers=other_headers,
        json=_value_chain_payload(environment_id=env_id),
    )
    assert forbidden_resp.status_code == 404

    # Nonexistent environment -> 404
    missing_resp = await client.post(
        "/api/v1/p2x-hydrogen/refueling-station",
        headers=owner_headers,
        json=_hrs_payload(environment_id=999999),
    )
    assert missing_resp.status_code == 404


@pytest.mark.asyncio
async def test_p2x_domain_value_errors_map_to_422(client: AsyncClient) -> None:
    headers = await _register_and_auth_headers(client, "p2x-422@example.com")

    # 1. All steps below electrolyser min load -> zero H2 produced -> engine ValueError -> 422
    low_power = await client.post(
        "/api/v1/p2x-hydrogen/value-chain",
        headers=headers,
        json=_value_chain_payload(
            available_power_kw=[5.0] * 24,
            rated_capacity_kw=2000.0,
        ),
    )
    assert low_power.status_code == 422

    # 2. Storage pressure below PEM outlet pressure (30 bar) -> engine ValueError -> 422
    low_pressure = await client.post(
        "/api/v1/p2x-hydrogen/value-chain",
        headers=headers,
        json=_value_chain_payload(storage_pressure_bar=10.0),
    )
    assert low_pressure.status_code == 422

    # 3. Invalid grid_spec -> Pydantic 422
    bad_spec = await client.post(
        "/api/v1/p2x-hydrogen/gas-blending",
        headers=headers,
        json=_gas_blending_payload(grid_spec="nl_g_gas"),
    )
    assert bad_spec.status_code == 422

    # 4. Extra unknown field -> Pydantic 422
    extra_field = await client.post(
        "/api/v1/p2x-hydrogen/refueling-station",
        headers=headers,
        json=_hrs_payload(extra_bogus_field=True),
    )
    assert extra_field.status_code == 422
