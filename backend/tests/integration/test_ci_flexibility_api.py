"""Integration tests for /api/v1/ci-flexibility/* endpoints (physics, IDOR, strict JSON)."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from httpx import AsyncClient


def _industrial_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "dt_hours": 1.0,
        "electricity_price_eur_per_mwh": [
            40.0,
            36.0,
            35.0,
            34.0,
            38.0,
            50.0,
            85.0,
            130.0,
            150.0,
            135.0,
            90.0,
            68.0,
            60.0,
            65.0,
            82.0,
            120.0,
            175.0,
            195.0,
            180.0,
            140.0,
            95.0,
            72.0,
            55.0,
            44.0,
        ],
        "base_load_kw": [35.0] * 24,
        "p_site_max_kw": 240.0,
        "grid_ef_kg_per_kwh": 0.389,
        "carbon_price_eur_per_tco2": 80.0,
        "peak_tariff_eur_per_kw": 10.0,
        "jobs": [
            {
                "job_id": "preheat",
                "duration_steps": 2,
                "power_kw": 50.0,
                "release_step": 0,
                "deadline_step": 10,
            },
            {
                "job_id": "press_line",
                "duration_steps": 3,
                "power_kw": 80.0,
                "release_step": 2,
                "deadline_step": 20,
                "predecessors": ["preheat"],
            },
            {
                "job_id": "finish_pack",
                "duration_steps": 2,
                "power_kw": 35.0,
                "release_step": 5,
                "deadline_step": 24,
                "predecessors": ["press_line"],
                "interruptible": True,
                "shed_compensation_eur_per_mwh": 260.0,
            },
        ],
        "dr_events": [
            {
                "event_id": "congestion_window",
                "start_step": 16,
                "end_step": 20,
                "incentive_eur_per_mwh": 190.0,
                "target_shed_kw": 90.0,
            }
        ],
    }
    payload.update(overrides)
    return payload


def _cold_chain_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "step_hours": 1.0,
        "t_ambient_c": [
            14.0,
            13.5,
            13.0,
            12.8,
            13.4,
            15.0,
            17.5,
            20.0,
            22.5,
            24.5,
            26.5,
            28.0,
            29.0,
            29.5,
            29.0,
            28.0,
            26.0,
            24.0,
            21.5,
            19.5,
            18.0,
            16.5,
            15.5,
            14.5,
        ],
        "import_price_eur_per_kwh": [
            0.07,
            0.06,
            0.05,
            0.05,
            0.06,
            0.09,
            0.14,
            0.22,
            0.28,
            0.24,
            0.16,
            0.12,
            0.11,
            0.13,
            0.18,
            0.26,
            0.35,
            0.39,
            0.34,
            0.26,
            0.18,
            0.13,
            0.10,
            0.08,
        ],
        "c_air_kwh_per_k": 32.0,
        "c_product_kwh_per_k": 400.0,
        "ua_wall_kw_per_k": 2.3,
        "ua_air_product_kw_per_k": 14.0,
        "q_cool_max_kw": 250.0,
        "t_product_min_c": -22.0,
        "t_product_max_c": -18.0,
        "t_air_min_c": -24.0,
        "t_air_max_c": -17.0,
        "t_setpoint_c": -19.0,
        "refrigerant": "co2_r744",
        "q_infiltration_kw": 10.0,
        "aux_elec_kw": 6.0,
        "peak_demand_charge_eur_per_kw": 9.0,
        "include_timeseries": True,
    }
    payload.update(overrides)
    return payload


def _datacenter_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "dt_hours": 1.0,
        "base_it_kw": [
            160.0,
            155.0,
            150.0,
            150.0,
            155.0,
            165.0,
            180.0,
            200.0,
            220.0,
            230.0,
            235.0,
            240.0,
            235.0,
            230.0,
            225.0,
            235.0,
            250.0,
            255.0,
            245.0,
            225.0,
            205.0,
            190.0,
            175.0,
            165.0,
        ],
        "ambient_temp_c": [
            10.5,
            10.0,
            9.5,
            9.5,
            10.0,
            11.2,
            13.5,
            16.0,
            18.5,
            20.5,
            22.0,
            23.0,
            23.8,
            24.2,
            23.8,
            22.8,
            21.0,
            19.2,
            17.2,
            15.5,
            14.2,
            13.0,
            12.0,
            11.2,
        ],
        "electricity_price_eur_per_kwh": [
            0.06,
            0.05,
            0.05,
            0.05,
            0.06,
            0.09,
            0.13,
            0.19,
            0.25,
            0.21,
            0.15,
            0.12,
            0.11,
            0.12,
            0.16,
            0.23,
            0.32,
            0.36,
            0.33,
            0.24,
            0.17,
            0.12,
            0.09,
            0.07,
        ],
        "cooling_type": "liquid",
        "deferrable_workloads": [
            {
                "job_id": "model_retrain",
                "release_step": 0,
                "deadline_step": 20,
                "energy_kwh": 220.0,
                "p_max_kw": 55.0,
            },
            {
                "job_id": "archive_sync",
                "release_step": 6,
                "deadline_step": 24,
                "energy_kwh": 100.0,
                "p_max_kw": 35.0,
            },
        ],
        "ups": {
            "enabled": True,
            "capacity_kwh": 380.0,
            "p_charge_max_kw": 110.0,
            "p_discharge_max_kw": 110.0,
            "autonomy_minutes": 10.0,
        },
        "enable_waste_heat_recovery": True,
        "demand_charge_eur_per_kw": 10.0,
        "heat_price_eur_per_kwh": 0.045,
        "t_dh_supply_c": 65.0,
    }
    payload.update(overrides)
    return payload


def _chiller_tes_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "step_hours": 1.0,
        "cooling_demand_kw_th": [
            40.0,
            38.0,
            35.0,
            35.0,
            40.0,
            55.0,
            90.0,
            140.0,
            195.0,
            240.0,
            285.0,
            320.0,
            340.0,
            350.0,
            345.0,
            325.0,
            290.0,
            235.0,
            175.0,
            130.0,
            95.0,
            72.0,
            58.0,
            48.0,
        ],
        "ambient_temp_c": [
            15.0,
            14.2,
            13.8,
            13.5,
            14.0,
            15.5,
            18.0,
            21.0,
            24.0,
            26.5,
            29.0,
            31.0,
            32.5,
            33.0,
            32.5,
            31.2,
            29.0,
            26.5,
            23.8,
            21.2,
            19.0,
            17.5,
            16.5,
            15.5,
        ],
        "import_price_eur_per_kwh": [
            0.06,
            0.05,
            0.05,
            0.05,
            0.06,
            0.09,
            0.14,
            0.21,
            0.27,
            0.25,
            0.20,
            0.18,
            0.19,
            0.23,
            0.27,
            0.33,
            0.37,
            0.35,
            0.29,
            0.22,
            0.16,
            0.12,
            0.09,
            0.07,
        ],
        "chiller": {
            "q_max_kw_th": 420.0,
            "cop_nominal": 4.5,
            "min_plr": 0.2,
            "ice_cop_factor": 0.72,
            "free_cooling_enabled": True,
        },
        "tes": {
            "storage_type": "ice",
            "capacity_kwh_th": 850.0,
            "max_charge_kw_th": 210.0,
            "max_discharge_kw_th": 250.0,
            "eta_charge": 0.95,
            "eta_discharge": 0.95,
            "standby_gain_per_hour": 0.005,
        },
        "demand_charge_eur_per_kw": 12.0,
    }
    payload.update(overrides)
    return payload


async def _register_and_login(client: AsyncClient) -> dict[str, str]:
    unique = uuid.uuid4().hex[:8]
    email = f"ci-api-{unique}@example.com"
    password = "testpassword123"
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "name": f"CI User {unique}"},
    )
    assert reg.status_code in (200, 201)
    token = reg.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_all_four_ci_flexibility_endpoints_succeed_and_reconcile(
    client: AsyncClient,
    auth_headers: dict[str, str],
) -> None:
    r1 = await client.post(
        "/api/v1/ci-flexibility/industrial-batch-dr",
        headers=auth_headers,
        json=_industrial_payload(),
    )
    assert r1.status_code == 200, r1.text
    d1 = r1.json()
    assert d1["schedule_feasible"] is True
    assert d1["energy_reconciled"] is True
    assert d1["cost_reconciled"] is True
    assert d1["optimized_total_cost_eur"] <= d1["baseline_total_cost_eur"] + 1e-6

    r2 = await client.post(
        "/api/v1/ci-flexibility/cold-chain-dr",
        headers=auth_headers,
        json=_cold_chain_payload(),
    )
    assert r2.status_code == 200, r2.text
    d2 = r2.json()
    assert d2["kpis"]["cost_dominance_verified"] is True
    assert d2["kpis"]["terminal_state_verified"] is True
    assert d2["kpis"]["flexible_haccp_compliance_pct"] == pytest.approx(100.0)
    assert d2["flexible"]["total_cost_eur"] <= d2["baseline"]["total_cost_eur"] + 1e-6

    r3 = await client.post(
        "/api/v1/ci-flexibility/datacenter-flex",
        headers=auth_headers,
        json=_datacenter_payload(),
    )
    assert r3.status_code == 200, r3.text
    d3 = r3.json()
    assert d3["all_reconciled"] is True
    assert d3["flexible"]["net_cost_eur"] <= d3["baseline"]["net_cost_eur"] + 1e-6
    assert d3["waste_heat_revenue_eur"] > 0.0
    assert "erf_delta" in d3["kpi_deltas"]

    r4 = await client.post(
        "/api/v1/ci-flexibility/chiller-tes",
        headers=auth_headers,
        json=_chiller_tes_payload(),
    )
    assert r4.status_code == 200, r4.text
    d4 = r4.json()
    assert d4["baseline"]["conservation"]["all_balanced"] is True
    assert d4["flexible"]["conservation"]["all_balanced"] is True
    assert (
        d4["flexible"]["kpis"]["total_cost_eur"]
        <= d4["baseline"]["kpis"]["total_cost_eur"] + 1e-6
    )
    assert d4["delta"]["cost_savings_eur"] >= -1e-6


@pytest.mark.asyncio
async def test_ci_flexibility_idor_foreign_environment_returns_404(
    client: AsyncClient,
    auth_headers: dict[str, str],
) -> None:
    env_resp = await client.post(
        "/api/v1/environments",
        headers=auth_headers,
        json={
            "name": "Owner Industrial Site",
            "environment_type": "LEC",
            "country": "NL",
        },
    )
    assert env_resp.status_code in (200, 201), env_resp.text
    env_id = env_resp.json()["id"]

    other_headers = await _register_and_login(client)

    cases = (
        (
            "/api/v1/ci-flexibility/industrial-batch-dr",
            _industrial_payload(environment_id=env_id),
        ),
        (
            "/api/v1/ci-flexibility/cold-chain-dr",
            _cold_chain_payload(environment_id=env_id),
        ),
        (
            "/api/v1/ci-flexibility/datacenter-flex",
            _datacenter_payload(environment_id=env_id),
        ),
        (
            "/api/v1/ci-flexibility/chiller-tes",
            _chiller_tes_payload(environment_id=env_id),
        ),
    )
    for path, body in cases:
        resp = await client.post(path, headers=other_headers, json=body)
        assert resp.status_code == 404, (
            f"{path} expected 404, got {resp.status_code}: {resp.text}"
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/ci-flexibility/industrial-batch-dr",
        "/api/v1/ci-flexibility/cold-chain-dr",
        "/api/v1/ci-flexibility/datacenter-flex",
        "/api/v1/ci-flexibility/chiller-tes",
    ],
)
@pytest.mark.parametrize("bad_token", ["NaN", "Infinity", "-Infinity"])
async def test_raw_non_finite_json_returns_422_not_500(
    client: AsyncClient,
    auth_headers: dict[str, str],
    path: str,
    bad_token: str,
) -> None:
    raw_body = f'{{"dt_hours": {bad_token}, "step_hours": {bad_token}}}'.encode()
    headers = {**auth_headers, "Content-Type": "application/json"}
    resp = await client.post(path, headers=headers, content=raw_body)
    assert resp.status_code == 422, (
        f"{path} ({bad_token}) returned {resp.status_code}: {resp.text}"
    )


@pytest.mark.asyncio
async def test_extra_fields_and_unauthenticated_rejected(
    client: AsyncClient,
    auth_headers: dict[str, str],
) -> None:
    unauth = await client.post(
        "/api/v1/ci-flexibility/industrial-batch-dr",
        json=_industrial_payload(),
    )
    assert unauth.status_code == 401

    extra_cases = (
        (
            "/api/v1/ci-flexibility/industrial-batch-dr",
            _industrial_payload(unexpected_flag=True),
        ),
        (
            "/api/v1/ci-flexibility/cold-chain-dr",
            _cold_chain_payload(ambient_temp_c=[20.0] * 24),
        ),
        (
            "/api/v1/ci-flexibility/datacenter-flex",
            _datacenter_payload(pv_kw=[0.0] * 24),
        ),
        ("/api/v1/ci-flexibility/chiller-tes", _chiller_tes_payload(dt_hours=1.0)),
    )
    for path, body in extra_cases:
        resp = await client.post(path, headers=auth_headers, json=body)
        assert resp.status_code == 422, (
            f"{path} expected 422 on extra field, got {resp.status_code}"
        )
