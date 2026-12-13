"""Integration tests for /api/v1/stochastic-stability/* endpoints."""

from __future__ import annotations

import uuid

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app


def _stochastic_payload(*, environment_id: int | None = None) -> dict[str, object]:
    payload: dict[str, object] = {
        "dt_hours": 1.0,
        "da_import_price_eur_per_kwh": [0.08, 0.10, 0.16, 0.26, 0.30, 0.22, 0.14, 0.09],
        "da_export_price_eur_per_kwh": [0.06, 0.08, 0.12, 0.22, 0.25, 0.18, 0.11, 0.07],
        "scenarios": [
            {
                "scenario_id": "base_sunny",
                "probability": 0.50,
                "demand_kw": [40.0, 48.0, 62.0, 75.0, 82.0, 70.0, 56.0, 45.0],
                "pv_kw": [0.0, 12.0, 40.0, 65.0, 58.0, 32.0, 10.0, 0.0],
                "imb_deficit_price_eur_per_kwh": [
                    0.12,
                    0.14,
                    0.22,
                    0.35,
                    0.40,
                    0.30,
                    0.20,
                    0.13,
                ],
                "imb_surplus_price_eur_per_kwh": [
                    0.04,
                    0.05,
                    0.08,
                    0.15,
                    0.18,
                    0.12,
                    0.08,
                    0.05,
                ],
            },
            {
                "scenario_id": "cloudy_wind_lull",
                "probability": 0.30,
                "demand_kw": [55.0, 64.0, 82.0, 105.0, 112.0, 92.0, 74.0, 58.0],
                "pv_kw": [0.0, 4.0, 16.0, 24.0, 20.0, 10.0, 3.0, 0.0],
                "imb_deficit_price_eur_per_kwh": [
                    0.14,
                    0.16,
                    0.26,
                    0.42,
                    0.48,
                    0.34,
                    0.22,
                    0.15,
                ],
                "imb_surplus_price_eur_per_kwh": [
                    0.03,
                    0.04,
                    0.07,
                    0.13,
                    0.15,
                    0.10,
                    0.07,
                    0.04,
                ],
            },
            {
                "scenario_id": "evening_price_spike",
                "probability": 0.20,
                "demand_kw": [70.0, 88.0, 118.0, 155.0, 165.0, 132.0, 98.0, 75.0],
                "pv_kw": [0.0, 2.0, 8.0, 12.0, 10.0, 4.0, 1.0, 0.0],
                "imb_deficit_price_eur_per_kwh": [
                    0.18,
                    0.22,
                    0.36,
                    0.70,
                    0.90,
                    0.58,
                    0.32,
                    0.20,
                ],
                "imb_surplus_price_eur_per_kwh": [
                    0.02,
                    0.03,
                    0.05,
                    0.10,
                    0.12,
                    0.08,
                    0.05,
                    0.03,
                ],
            },
        ],
        "risk_aversion": 0.5,
        "cvar_alpha": 0.8,
        "include_pareto_frontier": True,
        "pareto_lambdas": [0.0, 0.25, 0.5, 0.75, 1.0],
    }
    if environment_id is not None:
        payload["environment_id"] = environment_id
    else:
        payload["grid_import_limit_kw"] = 500.0
        payload["grid_export_limit_kw"] = 500.0
        payload["battery"] = {
            "capacity_kwh": 200.0,
            "max_charge_kw": 100.0,
            "max_discharge_kw": 100.0,
        }
    return payload


def _gfm_payload(
    *, environment_id: int | None = None, explicit_sizing: bool = True
) -> dict[str, object]:
    payload: dict[str, object] = {
        "prices_eur_per_mwh": [
            40.0,
            34.0,
            29.0,
            27.0,
            35.0,
            52.0,
            82.0,
            118.0,
            132.0,
            96.0,
            68.0,
            52.0,
            44.0,
            41.0,
            55.0,
            88.0,
            136.0,
            160.0,
            142.0,
            112.0,
            84.0,
            62.0,
            48.0,
            42.0,
        ],
        "dt_hours": 1.0,
        "h_vsm_s": 6.0,
        "soc_min": 0.10,
        "soc_max": 0.90,
        "soc_init": 0.50,
        "soc_reserve_lo": 0.10,
        "soc_reserve_hi": 0.10,
        "gfm_tariff_eur_per_mw_h": 15.0,
        "gfm_tariff_eur_per_mvas_h": 1.5,
        "include_timeseries": True,
        "frequency_event": {
            "delta_p_mw": -12.0,
            "s_sys_mva": 80.0,
            "h_sys_s": 2.0,
            "dt_s": 0.02,
            "duration_s": 6.0,
            "include_timeseries": True,
        },
        "weak_grid": {
            "s_sc_mva": 14.0,
            "v_poc_kv": 20.0,
            "x_over_r_ratio": 5.0,
            "colocated_ibrs": [{"p_mw": 5.0, "interaction_factor": 0.6}],
        },
    }
    if explicit_sizing:
        payload["p_rated_mw"] = 10.0
        payload["e_capacity_mwh"] = 20.0
        payload["p_headroom_mw"] = 3.0
    if environment_id is not None:
        payload["environment_id"] = environment_id
    return payload


def _fbmc_payload(*, environment_id: int | None = None) -> dict[str, object]:
    payload: dict[str, object] = {
        "zones": ["DE", "NL", "BE"],
        "cnecs": [
            {
                "cnec_id": "CNEC_DE_NL",
                "ptdf": {"DE": 0.6, "NL": -0.3, "BE": -0.3},
                "f_max_mw": 500.0,
                "f_ref_mw": 260.0,
                "frm_mw": 40.0,
                "fav_mw": 0.0,
            },
            {
                "cnec_id": "CNEC_NL_BE",
                "ptdf": {"DE": 0.2, "NL": 0.4, "BE": -0.6},
                "f_max_mw": 400.0,
                "f_ref_mw": 120.0,
                "frm_mw": 30.0,
                "fav_mw": 0.0,
            },
        ],
        "periods": [
            {
                "period_id": f"H{h:02d}",
                "zonal_bids": {
                    "DE": {
                        "supply": [
                            {"price_eur_mwh": 20.0, "quantity_mw": 650.0 + h * 30.0},
                            {"price_eur_mwh": 55.0, "quantity_mw": 400.0},
                        ],
                        "demand": [{"price_eur_mwh": 180.0, "quantity_mw": 300.0}],
                    },
                    "NL": {
                        "supply": [
                            {"price_eur_mwh": 75.0, "quantity_mw": 250.0},
                            {"price_eur_mwh": 120.0, "quantity_mw": 300.0},
                        ],
                        "demand": [{"price_eur_mwh": 200.0, "quantity_mw": 420.0}],
                    },
                    "BE": {
                        "supply": [
                            {"price_eur_mwh": 90.0, "quantity_mw": 200.0},
                            {"price_eur_mwh": 145.0, "quantity_mw": 350.0},
                        ],
                        "demand": [{"price_eur_mwh": 210.0, "quantity_mw": 380.0}],
                    },
                },
            }
            for h in range(4)
        ],
        "mtu_hours": 1.0,
        "minram_fraction": 0.70,
        "include_period_details": True,
    }
    if environment_id is not None:
        payload["environment_id"] = environment_id
    return payload


@pytest.mark.asyncio
async def test_unauthenticated_requests_return_401(client: AsyncClient) -> None:
    for path, body in (
        ("/api/v1/stochastic-stability/stochastic-cvar", _stochastic_payload()),
        ("/api/v1/stochastic-stability/grid-forming-bess", _gfm_payload()),
        ("/api/v1/stochastic-stability/fbmc-zonal", _fbmc_payload()),
    ):
        resp = await client.post(path, json=body)
        assert resp.status_code == 401, (
            f"{path} returned {resp.status_code}: {resp.text}"
        )


@pytest.mark.asyncio
async def test_happy_paths_and_physics_invariants(auth_client: AsyncClient) -> None:
    # 1. Stochastic CVaR
    r1 = await auth_client.post(
        "/api/v1/stochastic-stability/stochastic-cvar", json=_stochastic_payload()
    )
    assert r1.status_code == 200, r1.text
    d1 = r1.json()
    assert d1["stochastic_value"]["evpi_eur"] >= -1e-9
    assert d1["stochastic_value"]["vss_eur"] >= -1e-9
    assert d1["pareto_frontier"]["is_expected_cost_monotone"] is True
    assert d1["pareto_frontier"]["is_cvar_monotone"] is True

    # 2. Grid-Forming BESS
    r2 = await auth_client.post(
        "/api/v1/stochastic-stability/grid-forming-bess", json=_gfm_payload()
    )
    assert r2.status_code == 200, r2.text
    d2 = r2.json()
    assert d2["min_guaranteed_power_headroom_mw"] >= d2["p_headroom_mw"] - 1e-6
    assert d2["frequency_event_comparison"]["gfm_dominates_rocof"] is True
    assert (
        d2["frequency_event_comparison"]["gfm"]["rocof_500ms_abs_hz_per_s"]
        < d2["frequency_event_comparison"]["gfl"]["rocof_500ms_abs_hz_per_s"]
    )
    assert (
        d2["frequency_event_comparison"]["gfm"]["rocof_500ms_abs_hz_per_s"]
        < d2["frequency_event_comparison"]["no_bess"]["rocof_500ms_abs_hz_per_s"]
    )
    assert d2["weak_grid_screening"]["is_weak_grid"] is True

    # 3. FBMC Zonal Coupling
    r3 = await auth_client.post(
        "/api/v1/stochastic-stability/fbmc-zonal", json=_fbmc_payload()
    )
    assert r3.status_code == 200, r3.text
    d3 = r3.json()
    assert (
        d3["minram70_kpis"]["total_welfare_eur"]
        >= d3["fbmc_kpis"]["total_welfare_eur"]
        >= d3["isolated_kpis"]["total_welfare_eur"]
    )
    assert d3["baseline_deltas"]["minram70_vs_fbmc_welfare_gain_eur"] > 0.0


@pytest.mark.asyncio
async def test_environment_hydration_and_foreign_idor_404(
    auth_client: AsyncClient, environment_id: int
) -> None:
    # Add BATTERY asset (800 kW / 1600 kWh) and LEC (1200 kW) to owned environment
    asset_resp = await auth_client.post(
        f"/api/v1/environments/{environment_id}/assets",
        json={
            "name": "Grid-Forming BESS",
            "asset_type": "BATTERY",
            "capacity_kw": 800.0,
            "storage_kwh": 1600.0,
            "efficiency": 0.94,
        },
    )
    assert asset_resp.status_code == 201, asset_resp.text
    lec_resp = await auth_client.post(
        f"/api/v1/environments/{environment_id}/lecs",
        json={"name": "Substation Feeder", "transformer_capacity_kw": 1200.0},
    )
    assert lec_resp.status_code == 201, lec_resp.text

    # Hydrated stochastic dispatch keeps kW/kWh
    r_stoch = await auth_client.post(
        "/api/v1/stochastic-stability/stochastic-cvar",
        json=_stochastic_payload(environment_id=environment_id),
    )
    assert r_stoch.status_code == 200, r_stoch.text
    meta = r_stoch.json()["hydrated_from_environment"]
    assert meta["environment_id"] == environment_id
    assert meta["total_battery_power_kw"] == pytest.approx(800.0)
    assert meta["total_battery_energy_kwh"] == pytest.approx(1600.0)
    assert meta["transformer_capacity_kw"] == pytest.approx(1200.0)

    # Hydrated GFM BESS converts kW/kWh -> MW/MWh (/ 1000.0)
    r_gfm = await auth_client.post(
        "/api/v1/stochastic-stability/grid-forming-bess",
        json=_gfm_payload(environment_id=environment_id, explicit_sizing=False),
    )
    assert r_gfm.status_code == 200, r_gfm.text
    gfm_data = r_gfm.json()
    assert gfm_data["p_rated_mw"] == pytest.approx(0.8)
    assert gfm_data["e_capacity_mwh"] == pytest.approx(1.6)
    assert (
        gfm_data["min_guaranteed_power_headroom_mw"] >= gfm_data["p_headroom_mw"] - 1e-6
    )

    # Missing environment_id -> 404
    r_missing = await auth_client.post(
        "/api/v1/stochastic-stability/fbmc-zonal",
        json=_fbmc_payload(environment_id=999999),
    )
    assert r_missing.status_code == 404

    # Register a second distinct user and verify foreign environment_id -> 404 across all 3 routes
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as second_client:
        reg = await second_client.post(
            "/api/v1/auth/register",
            json={
                "email": f"intruder-{uuid.uuid4().hex[:8]}@example.com",
                "password": "testpassword123",
                "name": "Second User",
            },
        )
        assert reg.status_code == 201, reg.text
        second_headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

        for path, body in (
            (
                "/api/v1/stochastic-stability/stochastic-cvar",
                _stochastic_payload(environment_id=environment_id),
            ),
            (
                "/api/v1/stochastic-stability/grid-forming-bess",
                _gfm_payload(environment_id=environment_id),
            ),
            (
                "/api/v1/stochastic-stability/fbmc-zonal",
                _fbmc_payload(environment_id=environment_id),
            ),
        ):
            r_foreign = await second_client.post(
                path, json=body, headers=second_headers
            )
            assert r_foreign.status_code == 404, (
                f"Expected 404 for foreign env on {path}, got {r_foreign.status_code}"
            )


@pytest.mark.asyncio
async def test_raw_non_finite_json_and_extra_fields_return_422(
    auth_client: AsyncClient,
) -> None:
    headers = {"Content-Type": "application/json"}

    # Raw unquoted NaN / Infinity / -Infinity must return 422 (NEVER 500)
    raw_cases = [
        (
            "/api/v1/stochastic-stability/stochastic-cvar",
            '{"dt_hours": NaN, "scenarios": []}',
        ),
        (
            "/api/v1/stochastic-stability/grid-forming-bess",
            '{"prices_eur_per_mwh": [10.0, Infinity, 20.0, 30.0]}',
        ),
        (
            "/api/v1/stochastic-stability/fbmc-zonal",
            '{"zones": ["DE", "NL"], "mtu_hours": -Infinity, "periods": []}',
        ),
    ]
    for path, raw_body in raw_cases:
        resp = await auth_client.post(path, content=raw_body, headers=headers)
        assert resp.status_code == 422, (
            f"Expected 422 for non-finite JSON on {path}, got {resp.status_code}: {resp.text}"
        )

    # Extra unknown field -> 422 across all 3 routes
    for path, payload in (
        ("/api/v1/stochastic-stability/stochastic-cvar", _stochastic_payload()),
        ("/api/v1/stochastic-stability/grid-forming-bess", _gfm_payload()),
        ("/api/v1/stochastic-stability/fbmc-zonal", _fbmc_payload()),
    ):
        extra_payload = {**payload, "unexpected_field": 123}
        resp = await auth_client.post(path, json=extra_payload)
        assert resp.status_code == 422, (
            f"Expected 422 for extra field on {path}, got {resp.status_code}"
        )


@pytest.mark.asyncio
async def test_gate_b_physics_traps_rejected_with_422(auth_client: AsyncClient) -> None:
    # Trap #1: da_export > da_import -> 422
    bad_da = _stochastic_payload()
    bad_da["da_export_price_eur_per_kwh"] = [0.99] * 8
    r_da = await auth_client.post(
        "/api/v1/stochastic-stability/stochastic-cvar", json=bad_da
    )
    assert r_da.status_code == 422

    # Trap #1b: imb_surplus > imb_deficit -> 422
    bad_imb = _stochastic_payload()
    scenarios = bad_imb["scenarios"]
    assert isinstance(scenarios, list)
    scenarios[0]["imb_surplus_price_eur_per_kwh"] = [2.0] * 8
    r_imb = await auth_client.post(
        "/api/v1/stochastic-stability/stochastic-cvar", json=bad_imb
    )
    assert r_imb.status_code == 422

    # Trap #2: soc_init outside GFM reserved band [0.20, 0.80] -> 422
    bad_gfm = _gfm_payload()
    bad_gfm["soc_init"] = 0.12
    r_gfm = await auth_client.post(
        "/api/v1/stochastic-stability/grid-forming-bess", json=bad_gfm
    )
    assert r_gfm.status_code == 422

    # Trap #3: explicit mismatched ram_mw with f_max_mw -> 422
    bad_fbmc = _fbmc_payload()
    cnecs = bad_fbmc["cnecs"]
    assert isinstance(cnecs, list)
    cnecs[0]["ram_mw"] = 450.0  # F_max - F_ref - FRM + FAV = 200.0
    r_fbmc = await auth_client.post(
        "/api/v1/stochastic-stability/fbmc-zonal", json=bad_fbmc
    )
    assert r_fbmc.status_code == 422
