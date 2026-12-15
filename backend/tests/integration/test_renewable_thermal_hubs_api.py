"""Integration tests for /api/v1/renewable-thermal-hubs/* endpoints."""

from __future__ import annotations

import math
from typing import Any

import pytest
from httpx import AsyncClient


def _solar_ptes_payload(environment_id: int | None = None) -> dict[str, Any]:
    horizon = 48
    poa = [
        round(max(0.0, 760.0 * math.sin(math.pi * ((h % 24) - 6) / 12.0)), 2)
        if 6 <= (h % 24) <= 18
        else 0.0
        for h in range(horizon)
    ]
    demand = [
        round(400.0 + 160.0 * math.cos(2.0 * math.pi * ((h % 24) - 20) / 24.0), 2)
        for h in range(horizon)
    ]
    elec_price = [
        0.05 if (h % 24) in (1, 2, 3, 4, 12, 13, 14) else 0.21 for h in range(horizon)
    ]
    ambient = [
        round(11.0 + 5.0 * math.sin(2.0 * math.pi * ((h % 24) - 8) / 24.0), 2)
        for h in range(horizon)
    ]
    payload: dict[str, Any] = {
        "dt_hours": 1.0,
        "demand_kw": demand,
        "electricity_price_eur_per_kwh": elec_price,
        "fuel_price_eur_per_kwh": 0.085,
        "collector": {
            "collector_area_m2": 6000.0,
            "poa_irradiance_w_m2": poa,
            "ambient_temp_c": ambient,
            "mean_fluid_temp_c": 60.0,
        },
        "ptes": {
            "volume_m3": 25000.0,
            "depth_m": 15.0,
            "sidewall_slope_deg": 30.0,
            "n_layers": 6,
            "ptes_max_charge_kw": 3000.0,
            "ptes_max_discharge_kw": 2000.0,
            "initial_soc_fraction": 0.40,
        },
        "heat_pump": {
            "max_thermal_kw": 600.0,
            "source_temp_c": 45.0,
            "supply_temp_c": 75.0,
        },
        "backup": {"max_power_kw": 1200.0, "efficiency": 0.90},
        "economics": {"project_lifetime_years": 25},
    }
    if environment_id is not None:
        payload["environment_id"] = environment_id
    return payload


def _geothermal_orc_payload(environment_id: int | None = None) -> dict[str, Any]:
    horizon = 24
    demand = [
        round(9.0 + 3.0 * math.sin(2.0 * math.pi * (h - 5) / 24.0), 3)
        for h in range(horizon)
    ]
    prices = [
        18.0 if h in (1, 2, 3, 4) else (130.0 if h in (17, 18, 19, 20) else 66.0)
        for h in range(horizon)
    ]
    ambient = [
        round(6.0 + 4.0 * math.sin(2.0 * math.pi * (h - 9) / 24.0), 2)
        for h in range(horizon)
    ]
    payload: dict[str, Any] = {
        "time_series": {
            "heat_demand_mw_th": demand,
            "electricity_price_eur_per_mwh": prices,
            "ambient_temp_c": ambient,
            "dt_hours": 1.0,
            "dh_supply_temp_c": 82.0,
            "dh_return_temp_c": 48.0,
        },
        "doublet": {
            "production_temp_c": 138.0,
            "min_reinjection_temp_c": 52.0,
            "max_flow_rate_m3_h": 220.0,
        },
        "orc": {"enabled": True, "cogeneration_mode": "parallel"},
        "auxiliary": {"boiler_max_mw_th": 20.0, "aux_hp_max_mw_th": 6.0},
        "tes": {
            "capacity_mwh_th": 70.0,
            "min_soc_mwh_th": 5.0,
            "initial_soc_mwh_th": 30.0,
            "max_charge_mw_th": 12.0,
            "max_discharge_mw_th": 12.0,
        },
        "economics": {"project_lifetime_years": 30},
    }
    if environment_id is not None:
        payload["environment_id"] = environment_id
    return payload


def _wte_chp_payload(environment_id: int | None = None) -> dict[str, Any]:
    horizon = 24
    demand = [
        round(24.0 + 7.5 * math.cos(2.0 * math.pi * (h - 8) / 24.0), 3)
        for h in range(horizon)
    ]
    prices = [
        -12.0 if h in (2, 3, 4) else (122.0 if h in (17, 18, 19) else 60.0)
        for h in range(horizon)
    ]
    payload: dict[str, Any] = {
        "heat_demand_mw": demand,
        "dt_hours": 1.0,
        "elec_price_eur_per_mwh": prices,
        "ets_price_eur_per_tonne": 80.0,
        "dh_return_temp_c": 44.0,
        "dh_supply_temp_c": 84.0,
        "fuel_min_mw": 15.0,
        "fuel_max_mw": 55.0,
        "hp_max_thermal_mw": 10.0,
        "aux_boiler_max_mw": 25.0,
        "tes_capacity_mwh": 100.0,
        "tes_min_soc_mwh": 10.0,
        "tes_initial_soc_mwh": 45.0,
        "tes_max_charge_mw": 20.0,
        "tes_max_discharge_mw": 20.0,
    }
    if environment_id is not None:
        payload["environment_id"] = environment_id
    return payload


def _greenhouse_payload(environment_id: int | None = None) -> dict[str, Any]:
    horizon = 48
    outdoor = [
        round(4.5 + 3.5 * math.sin(2.0 * math.pi * ((h % 24) - 9) / 24.0), 2)
        for h in range(horizon)
    ]
    solar = [
        round(max(0.0, 420.0 * math.sin(math.pi * ((h % 24) - 7) / 10.0)), 2)
        if 7 <= (h % 24) <= 17
        else 0.0
        for h in range(horizon)
    ]
    elec_import = [
        0.05
        if (h % 24) in (1, 2, 3, 4, 13, 14)
        else (0.28 if (h % 24) in (17, 18, 19, 20) else 0.14)
        for h in range(horizon)
    ]
    elec_export = [round(p * 0.90, 4) for p in elec_import]
    payload: dict[str, Any] = {
        "step_hours": 1.0,
        "outdoor_temp_c": outdoor,
        "solar_irradiance_w_m2": solar,
        "elec_price_eur_per_kwh": elec_import,
        "elec_export_price_eur_per_kwh": elec_export,
        "gas_price_eur_per_kwh": 0.055,
        "indoor_temp_setpoint_c": 20.0,
        "greenhouse": {"floor_area_m2": 10000.0},
        "lighting": {"led_max_kw": 800.0, "dli_target_mol_m2_day": 16.0},
        "chp": {"p_elec_max_kw": 900.0, "eta_elec": 0.42, "eta_th": 0.46},
        "thermal_buffer": {"capacity_kwh_th": 5000.0, "soc_init": 0.40},
        "heat_pump": {"max_th_kw": 350.0},
        "aux_boiler": {"max_th_kw": 2500.0},
        "co2": {"pure_co2_eur_per_kg": 0.28},
    }
    if environment_id is not None:
        payload["environment_id"] = environment_id
    return payload


async def test_solar_ptes_endpoint_physics_invariants(
    auth_client: AsyncClient,
) -> None:
    resp = await auth_client.post(
        "/api/v1/renewable-thermal-hubs/solar-ptes",
        json=_solar_ptes_payload(),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["kpis"]["opex_savings_eur"] >= -1e-6
    assert body["kpis"]["max_bus_balance_error_kwh"] < 1e-6
    assert body["kpis"]["storage_balance_error_kwh"] < 1e-6
    assert body["dispatch"]["total_ptes_charged_kwh"] > 0.0
    assert body["hydrated_from_environment"] is None


async def test_geothermal_orc_endpoint_physics_and_hydration(
    auth_client: AsyncClient,
    environment_id: int,
) -> None:
    bldg_resp = await auth_client.post(
        f"/api/v1/environments/{environment_id}/buildings",
        json={
            "name": "District Plant",
            "building_type": "MIXED",
            "floor_area_m2": 2000.0,
        },
    )
    assert bldg_resp.status_code == 201, bldg_resp.text
    building_id = bldg_resp.json()["id"]

    boiler_resp = await auth_client.post(
        "/api/v1/assets",
        json={
            "name": "District Peak Boiler",
            "asset_type": "BOILER",
            "capacity_kw": 16000.0,
            "building_id": building_id,
        },
    )
    assert boiler_resp.status_code == 201, boiler_resp.text

    resp = await auth_client.post(
        "/api/v1/renewable-thermal-hubs/geothermal-orc",
        json=_geothermal_orc_payload(environment_id=environment_id),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["kpis"]["net_savings_eur"] >= -1e-6
    assert body["kpis"]["dispatch_economics_parity_error_eur"] < 1e-6
    assert body["hydrated_from_environment"]["environment_id"] == environment_id
    assert body["hydrated_from_environment"]["applied_overrides"][
        "auxiliary.boiler_max_mw_th"
    ]["value"] == pytest.approx(16.0)


async def test_wte_biomass_chp_endpoint_physics_and_polygon_guard(
    auth_client: AsyncClient,
) -> None:
    resp = await auth_client.post(
        "/api/v1/renewable-thermal-hubs/wte-biomass-chp",
        json=_wte_chp_payload(),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["solver_diagnostics"]["dp_vs_economics_gap_eur"] < 1e-5
    assert body["solver_diagnostics"]["max_heat_balance_error_mw"] < 1e-6
    assert (
        body["economics"]["net_operating_cost_eur"]
        <= body["baseline_economics"]["net_operating_cost_eur"] + 1e-5
    )

    bad_polygon = _wte_chp_payload()
    bad_polygon["boiler_efficiency"] = 0.70
    bad_polygon["condensing_electric_efficiency"] = 0.45
    bad_polygon["back_pressure_cm"] = 0.30
    bad_polygon["power_loss_cv"] = 0.15
    bad_resp = await auth_client.post(
        "/api/v1/renewable-thermal-hubs/wte-biomass-chp",
        json=bad_polygon,
    )
    assert bad_resp.status_code == 422


async def test_greenhouse_hub_endpoint_physics_and_step_hours_guard(
    auth_client: AsyncClient,
) -> None:
    resp = await auth_client.post(
        "/api/v1/renewable-thermal-hubs/greenhouse-hub",
        json=_greenhouse_payload(),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["conservation"]["all_balanced"] is True
    assert body["deltas"]["net_cost_savings_eur"] >= -1e-6

    # Non-divisor step_hours (24 / 5.0 = 4.8, 24 / 0.7 = 34.285...) must fail with 422
    for invalid_step in (5.0, 0.7):
        bad_step = _greenhouse_payload()
        bad_step["step_hours"] = invalid_step
        resp_step = await auth_client.post(
            "/api/v1/renewable-thermal-hubs/greenhouse-hub",
            json=bad_step,
        )
        assert resp_step.status_code == 422

    # Export price exceeding import price must fail with 422
    bad_export = _greenhouse_payload()
    bad_export["elec_export_price_eur_per_kwh"] = 0.99
    resp_export = await auth_client.post(
        "/api/v1/renewable-thermal-hubs/greenhouse-hub",
        json=bad_export,
    )
    assert resp_export.status_code == 422

    # CHP eta_elec + eta_th > 1.0 must fail with 422
    bad_chp = _greenhouse_payload()
    bad_chp["chp"]["eta_elec"] = 0.60
    bad_chp["chp"]["eta_th"] = 0.50
    resp_chp = await auth_client.post(
        "/api/v1/renewable-thermal-hubs/greenhouse-hub",
        json=bad_chp,
    )
    assert resp_chp.status_code == 422


async def test_security_guards_nan_extra_fields_auth_and_idor(
    auth_client: AsyncClient,
    client: AsyncClient,
    environment_id: int,
) -> None:
    # 1. Unauthenticated request rejected with 401
    unauth = await client.post(
        "/api/v1/renewable-thermal-hubs/solar-ptes",
        json=_solar_ptes_payload(),
    )
    assert unauth.status_code == 401

    # 2. Raw unquoted JSON NaN / Infinity / -Infinity rejected with 422 (NOT 500)
    for bad_token in ("NaN", "Infinity", "-Infinity"):
        raw_body = (
            f'{{"dt_hours": {bad_token}, "demand_kw": [100, 100, 100, 100], '
            f'"electricity_price_eur_per_kwh": 0.1}}'
        )
        nan_resp = await auth_client.post(
            "/api/v1/renewable-thermal-hubs/solar-ptes",
            content=raw_body.encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        assert nan_resp.status_code == 422, (
            f"Expected 422 for {bad_token}, got {nan_resp.status_code}: {nan_resp.text}"
        )

    # 3. Unknown extra field rejected with 422
    extra_payload = _geothermal_orc_payload()
    extra_payload["unexpected_extra_field"] = 42
    extra_resp = await auth_client.post(
        "/api/v1/renewable-thermal-hubs/geothermal-orc",
        json=extra_payload,
    )
    assert extra_resp.status_code == 422

    # 4. dh_supply_temp_c <= dh_return_temp_c rejected with 422
    bad_dh = _geothermal_orc_payload()
    bad_dh["time_series"]["dh_supply_temp_c"] = 45.0
    bad_dh["time_series"]["dh_return_temp_c"] = 50.0
    bad_dh_resp = await auth_client.post(
        "/api/v1/renewable-thermal-hubs/geothermal-orc",
        json=bad_dh,
    )
    assert bad_dh_resp.status_code == 422

    # 5. Non-existent environment_id rejected with 404
    missing_resp = await auth_client.post(
        "/api/v1/renewable-thermal-hubs/wte-biomass-chp",
        json=_wte_chp_payload(environment_id=987654),
    )
    assert missing_resp.status_code == 404

    # 6. Foreign user's environment_id rejected with 404 (anti-IDOR)
    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "attacker-thermal@example.com",
            "password": "testpassword123",
            "name": "Other User",
        },
    )
    assert reg.status_code == 201, reg.text
    other_headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    idor_resp = await client.post(
        "/api/v1/renewable-thermal-hubs/greenhouse-hub",
        json=_greenhouse_payload(environment_id=environment_id),
        headers=other_headers,
    )
    assert idor_resp.status_code == 404
