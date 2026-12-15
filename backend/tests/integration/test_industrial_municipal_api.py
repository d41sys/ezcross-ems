"""Integration tests for /api/v1/industrial-municipal/* endpoints."""

from __future__ import annotations

import uuid

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app


def _prices_24h_kwh() -> list[float]:
    return [
        0.05,
        0.04,
        0.03,
        0.03,
        0.04,
        0.07,
        0.12,
        0.16,
        0.14,
        0.09,
        0.05,
        0.03,
        0.02,
        0.03,
        0.05,
        0.08,
        0.14,
        0.22,
        0.24,
        0.20,
        0.15,
        0.11,
        0.08,
        0.06,
    ]


def _fuel_switching_payload(environment_id: int | None = None) -> dict[str, object]:
    payload: dict[str, object] = {
        "dt_hours": 1.0,
        "heat_demand_kw_th": [1100.0] * 6 + [1700.0] * 12 + [1200.0] * 6,
        "electricity_price_eur_per_kwh": _prices_24h_kwh(),
        "gas_price_eur_per_kwh": 0.055,
        "eua_price_eur_per_tco2": 85.0,
        "gas_boiler": {"max_th_kw": 2200.0, "eta_gas": 0.90},
        "electric_boiler": {"max_th_kw": 1000.0, "eta_elec_boiler": 0.99},
        "hthp": {"max_th_kw": 700.0, "cop_hthp": 2.9},
        "tes": {
            "capacity_kwh_th": 3000.0,
            "max_charge_kw_th": 800.0,
            "max_discharge_kw_th": 800.0,
        },
        "ets_cbam": {
            "year": 2026,
            "production_tonnes": 20.0,
            "benchmark_tco2_per_tonne": 0.25,
        },
    }
    if environment_id is not None:
        payload["environment_id"] = environment_id
    return payload


def _steam_air_payload(environment_id: int | None = None) -> dict[str, object]:
    payload: dict[str, object] = {
        "dt_hours": 1.0,
        "electricity_prices_eur_per_mwh": [p * 1000.0 for p in _prices_24h_kwh()],
        "compressed_air": {
            "demand_nm3_per_min": [14.0] * 6 + [20.0] * 12 + [14.0] * 6,
            "tank_volume_m3": 25.0,
            "p_min_bar_g": 6.0,
            "p_max_bar_g": 8.0,
            "rated_power_kw": 160.0,
            "rated_flow_nm3_per_min": 30.0,
            "compressor_type": "vsd",
        },
        "steam_header": {
            "steam_demand_kw_th": [1100.0] * 6 + [1800.0] * 12 + [1200.0] * 6,
            "gas_price_eur_per_mwh": 50.0,
            "p_eb_max_kw_th": 1200.0,
            "p_gb_max_kw_th": 2200.0,
            "ets_carbon_price_eur_per_tco2": 85.0,
            "accumulator_volume_m3": 35.0,
            "p_steam_min_bar": 5.0,
            "p_steam_max_bar": 15.0,
        },
    }
    if environment_id is not None:
        payload["environment_id"] = environment_id
    return payload


def _water_pumping_payload(environment_id: int | None = None) -> dict[str, object]:
    payload: dict[str, object] = {
        "step_hours": 1.0,
        "water_demand_m3_per_h": [140.0] * 6 + [250.0] * 12 + [170.0] * 6,
        "electricity_price_eur_per_kwh": _prices_24h_kwh(),
        "demand_charge_eur_per_kw": 5.0,
        "pump": {
            "h_static_m": 40.0,
            "k_friction_h2_per_m5": 0.00015,
            "q_max_m3_per_h": 400.0,
        },
        "reservoir": {
            "capacity_m3": 3200.0,
            "v_min_m3": 400.0,
            "v_fire_reserve_m3": 1000.0,
            "v_init_m3": 1900.0,
        },
        "biogas": {
            "inflow_nm3_per_h": [80.0] * 24,
            "gasometer_capacity_nm3": 1000.0,
            "chp_eta_elec": 0.38,
            "chp_eta_th": 0.44,
            "chp_p_elec_max_kw": 220.0,
        },
    }
    if environment_id is not None:
        payload["environment_id"] = environment_id
    return payload


def _urban_public_payload(environment_id: int | None = None) -> dict[str, object]:
    payload: dict[str, object] = {
        "dt_hours": 1.0,
        "import_price_eur_kwh": _prices_24h_kwh(),
        "street_lighting": {
            "num_luminaires": 350,
            "rated_power_w": 90.0,
            "nominal_class": "M3",
            "min_safety_class": "M5",
            "traffic_index": [0.15] * 6 + [0.85] * 12 + [0.30] * 6,
            "day_of_year": 15,
            "dr_price_threshold_eur_kwh": 0.14,
        },
        "swap_cabinet": {
            "num_bays": 24,
            "pack_capacity_kwh": 1.5,
            "slot_charge_rate_kw": 0.75,
            "swap_demand_packs": [1.0] * 6 + [6.0] * 12 + [2.0] * 6,
            "min_reserve_packs": 4.0,
            "initial_ready_packs": 16.0,
        },
        "feeder": {
            "import_cap_kw": 55.0,
            "pv_generation_kw": [0.0] * 6 + [12.0] * 10 + [0.0] * 8,
            "export_price_eur_kwh": 0.015,
        },
    }
    if environment_id is not None:
        payload["environment_id"] = environment_id
    return payload


@pytest.mark.asyncio
async def test_all_four_endpoints_succeed_and_satisfy_physics(
    auth_client: AsyncClient,
) -> None:
    r1 = await auth_client.post(
        "/api/v1/industrial-municipal/fuel-switching-ets",
        json=_fuel_switching_payload(),
    )
    assert r1.status_code == 200, r1.text
    d1 = r1.json()
    assert d1["comparison"]["dominance_satisfied"] is True
    assert d1["conservation"]["all_balanced"] is True
    assert d1["hybrid"]["total_cost_eur"] <= d1["baseline"]["total_cost_eur"] + 1e-6

    r2 = await auth_client.post(
        "/api/v1/industrial-municipal/steam-air-flex",
        json=_steam_air_payload(),
    )
    assert r2.status_code == 200, r2.text
    d2 = r2.json()
    assert d2["mode"] == "coupled"
    assert d2["plant_summary"]["cost_savings_eur"] >= -1e-6
    assert (
        d2["compressed_air"]["conservation"]["flexible_air_volume_balance_error_nm3"]
        < 1e-6
    )
    assert (
        d2["steam_header"]["conservation"][
            "flexible_header_energy_balance_error_kwh_th"
        ]
        < 1e-6
    )

    r3 = await auth_client.post(
        "/api/v1/industrial-municipal/water-pumping",
        json=_water_pumping_payload(),
    )
    assert r3.status_code == 200, r3.text
    d3 = r3.json()
    assert d3["kpis"]["fire_reserve_respected"] is True
    assert d3["kpis"]["cost_dominant"] is True
    assert d3["kpis"]["cost_savings_eur"] >= -1e-6

    r4 = await auth_client.post(
        "/api/v1/industrial-municipal/urban-public-flex",
        json=_urban_public_payload(),
    )
    assert r4.status_code == 200, r4.text
    d4 = r4.json()
    assert d4["kpis"]["en13201_safety_compliance_rate"] == 1.0
    assert d4["kpis"]["feeder_import_cap_compliance_rate"] == 1.0
    assert d4["kpis"]["cost_savings_eur"] >= -1e-6


@pytest.mark.asyncio
async def test_requires_authentication(client: AsyncClient) -> None:
    resp = await client.post(
        "/api/v1/industrial-municipal/fuel-switching-ets",
        json=_fuel_switching_payload(),
    )
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_environment_hydration_and_anti_idor_404(
    auth_client: AsyncClient,
    environment_id: int,
) -> None:
    # Owned environment hydrates cleanly
    r_own = await auth_client.post(
        "/api/v1/industrial-municipal/fuel-switching-ets",
        json=_fuel_switching_payload(environment_id=environment_id),
    )
    assert r_own.status_code == 200, r_own.text
    hydrated = r_own.json()["hydrated_from_environment"]
    assert hydrated is not None
    assert hydrated["environment_id"] == environment_id
    assert hydrated["applied_overrides"]["grid_co2_kg_per_kwh"] == 0.389

    # Missing environment_id -> HTTP 404
    r_missing = await auth_client.post(
        "/api/v1/industrial-municipal/water-pumping",
        json=_water_pumping_payload(environment_id=999999),
    )
    assert r_missing.status_code == 404

    # Foreign user's environment_id -> HTTP 404 (anti-IDOR)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as other_client:
        uid = uuid.uuid4().hex[:8]
        reg = await other_client.post(
            "/api/v1/auth/register",
            json={
                "email": f"idor-check-{uid}@example.com",
                "password": "testpassword123",
                "name": "Other Tenant",
            },
        )
        assert reg.status_code == 201
        other_headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

        for path, body in (
            (
                "/api/v1/industrial-municipal/fuel-switching-ets",
                _fuel_switching_payload(environment_id),
            ),
            (
                "/api/v1/industrial-municipal/steam-air-flex",
                _steam_air_payload(environment_id),
            ),
            (
                "/api/v1/industrial-municipal/water-pumping",
                _water_pumping_payload(environment_id),
            ),
            (
                "/api/v1/industrial-municipal/urban-public-flex",
                _urban_public_payload(environment_id),
            ),
        ):
            r_idor = await other_client.post(path, json=body, headers=other_headers)
            assert r_idor.status_code == 404, (
                f"{path} leaked foreign env: {r_idor.status_code}"
            )


@pytest.mark.asyncio
async def test_strict_json_nan_infinity_and_validation_return_422(
    auth_client: AsyncClient,
) -> None:
    # 1. Raw unquoted JSON NaN / Infinity / -Infinity -> HTTP 422 (NEVER 500)
    for token in ("NaN", "Infinity", "-Infinity"):
        raw = (
            '{"dt_hours": ' + token + ", "
            '"heat_demand_kw_th": [100, 100, 100, 100], '
            '"electricity_price_eur_per_kwh": [0.1, 0.1, 0.1, 0.1], '
            '"gas_price_eur_per_kwh": 0.05, '
            '"gas_boiler": {"max_th_kw": 500}}'
        )
        resp = await auth_client.post(
            "/api/v1/industrial-municipal/fuel-switching-ets",
            content=raw.encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        assert resp.status_code == 422, (
            f"Expected 422 for {token}, got {resp.status_code}: {resp.text}"
        )

    # 2. Extra unknown field (extra="forbid") -> HTTP 422
    bad_extra = _fuel_switching_payload()
    bad_extra["unknown_field"] = 42
    r_extra = await auth_client.post(
        "/api/v1/industrial-municipal/fuel-switching-ets",
        json=bad_extra,
    )
    assert r_extra.status_code == 422

    # 3. Invalid steam pressure (0.2 bar < 0.5 bar_abs minimum) -> HTTP 422
    bad_steam = _steam_air_payload()
    steam_hdr = dict(bad_steam["steam_header"])  # type: ignore[arg-type]
    steam_hdr["p_steam_min_bar"] = 0.2
    bad_steam["steam_header"] = steam_hdr
    r_steam = await auth_client.post(
        "/api/v1/industrial-municipal/steam-air-flex",
        json=bad_steam,
    )
    assert r_steam.status_code == 422

    # 4. Biogas CHP efficiency sum > 1.0 -> HTTP 422
    bad_water = _water_pumping_payload()
    biogas = dict(bad_water["biogas"])  # type: ignore[arg-type]
    biogas["chp_eta_elec"] = 0.60
    biogas["chp_eta_th"] = 0.55
    bad_water["biogas"] = biogas
    r_water = await auth_client.post(
        "/api/v1/industrial-municipal/water-pumping",
        json=bad_water,
    )
    assert r_water.status_code == 422

    # 5. EN 13201 class family mismatch -> HTTP 422
    bad_urban = _urban_public_payload()
    lighting = dict(bad_urban["street_lighting"])  # type: ignore[arg-type]
    lighting["nominal_class"] = "M3"
    lighting["min_safety_class"] = "P4"
    bad_urban["street_lighting"] = lighting
    r_urban = await auth_client.post(
        "/api/v1/industrial-municipal/urban-public-flex",
        json=bad_urban,
    )
    assert r_urban.status_code == 422
