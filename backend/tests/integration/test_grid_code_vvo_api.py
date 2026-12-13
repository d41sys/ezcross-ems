"""Integration tests for /api/v1/grid-code-vvo/* endpoints against real PostgreSQL."""

from __future__ import annotations

import math
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.main import app
from app.models.asset import Asset
from app.models.enums import AssetType
from app.models.environment import Environment
from app.models.lec import LEC
from app.models.user import User


def _three_phase_payload(
    *,
    environment_id: int | None = None,
    s_max_phase_kva: float | None = 12.0,
) -> dict[str, object]:
    inverter: dict[str, object] = {
        "inverter_id": "inv-bus-3",
        "bus_id": 3,
        "mode": "phase_shifter",
        "balance_reactive": True,
    }
    if s_max_phase_kva is not None:
        inverter["s_max_phase_kva"] = s_max_phase_kva

    payload: dict[str, object] = {
        "base_kv_ll": 0.4,
        "slack_bus_id": 0,
        "slack_voltage_pu": 1.0,
        "v_min_pu": 0.90,
        "v_max_pu": 1.10,
        "vuf_limit_pct": 2.0,
        "default_phase_ampacity_a": 180.0,
        "default_neutral_ampacity_a": 120.0,
        "buses": [
            {"bus_id": 0},
            {"bus_id": 1, "p_a_kw": 8.5, "p_b_kw": 3.0, "p_c_kw": 2.5},
            {"bus_id": 2, "p_a_kw": 16.0, "p_b_kw": 2.5, "p_c_kw": 2.0},
            {"bus_id": 3, "p_a_kw": 15.0, "p_b_kw": -3.5, "p_c_kw": 1.5},
        ],
        "branches": [
            {
                "branch_id": "L0-1",
                "from_bus": 0,
                "to_bus": 1,
                "r1_ohm_per_km": 0.206,
                "x1_ohm_per_km": 0.080,
                "r0_ohm_per_km": 0.824,
                "x0_ohm_per_km": 0.320,
                "length_km": 0.18,
            },
            {
                "branch_id": "L1-2",
                "from_bus": 1,
                "to_bus": 2,
                "r1_ohm_per_km": 0.206,
                "x1_ohm_per_km": 0.080,
                "r0_ohm_per_km": 0.824,
                "x0_ohm_per_km": 0.320,
                "length_km": 0.20,
            },
            {
                "branch_id": "L2-3",
                "from_bus": 2,
                "to_bus": 3,
                "r1_ohm_per_km": 0.320,
                "x1_ohm_per_km": 0.082,
                "r0_ohm_per_km": 1.280,
                "x0_ohm_per_km": 0.328,
                "length_km": 0.16,
            },
        ],
        "inverters": [inverter],
    }
    if environment_id is not None:
        payload["environment_id"] = environment_id
    return payload


def _oltc_payload(
    *,
    environment_id: int | None = None,
    base_kva: float | None = 400.0,
    s_rated_kva: float | None = 60.0,
) -> dict[str, object]:
    pv_kw = [0.0, 25.0, 52.0, 48.0, 12.0, 0.0]
    load_scale = [0.45, 0.65, 0.58, 0.72, 1.15, 0.85]
    timesteps = [
        {
            "loads": {
                "B1": {"p0_kw": round(20.0 * load_scale[i], 2), "q0_kvar": 4.0},
                "B2": {"p0_kw": round(26.0 * load_scale[i], 2), "q0_kvar": 6.0},
                "B3": {"p0_kw": round(30.0 * load_scale[i], 2), "q0_kvar": 7.5},
            },
            "inverters": {"B3": {"p_avail_kw": pv_kw[i]}},
        }
        for i in range(6)
    ]

    network: dict[str, object] = {
        "base_kv": 0.4,
        "default_zip_p": {"z": 0.4, "i": 0.3, "p": 0.3},
        "buses": [
            {"id": "B0", "is_slack": True},
            {"id": "B1"},
            {"id": "B2"},
            {"id": "B3"},
        ],
        "branches": [
            {
                "id": "L01",
                "from_bus": "B0",
                "to_bus": "B1",
                "r_ohm": 0.045,
                "x_ohm": 0.018,
            },
            {
                "id": "L12",
                "from_bus": "B1",
                "to_bus": "B2",
                "r_ohm": 0.055,
                "x_ohm": 0.020,
            },
            {
                "id": "L23",
                "from_bus": "B2",
                "to_bus": "B3",
                "r_ohm": 0.060,
                "x_ohm": 0.022,
            },
        ],
    }
    if base_kva is not None:
        network["base_kva"] = base_kva

    inv_b3: dict[str, object] = {
        "p_avail_kw": 0.0,
        "volt_var_enabled": True,
        "volt_watt_enabled": True,
        "q_max_pu": 0.44,
    }
    if s_rated_kva is not None:
        inv_b3["s_rated_kva"] = s_rated_kva

    payload: dict[str, object] = {
        "network": network,
        "inverters": {"B3": inv_b3},
        "timesteps": timesteps,
        "oltc": {
            "tap_min": -6,
            "tap_max": 6,
            "tap_init": 0,
            "tap_step_pu": 0.0125,
            "wear_cost_eur_per_step": 0.4,
            "max_tap_ops": 12,
        },
        "economics": {
            "dt_hours": 1.0,
            "energy_price_eur_per_kwh": 0.18,
            "voltage_penalty_eur_per_pu_h": 4000.0,
        },
    }
    if environment_id is not None:
        payload["environment_id"] = environment_id
    return payload


def _grid_code_payload(
    *,
    environment_id: int | None = None,
    inverter_kva: float | None = 100.0,
    transformer_kva: float | None = 160.0,
) -> dict[str, object]:
    inverter: dict[str, object] = {
        "pf_min": 0.90,
        "priority": "var",
        "volt_var_enabled": True,
        "volt_watt_enabled": True,
    }
    if inverter_kva is not None:
        inverter["s_rated_kva"] = inverter_kva

    transformer: dict[str, object] = {"ambient_temp_c": 24.0}
    if transformer_kva is not None:
        transformer["s_rated_kva"] = transformer_kva

    payload: dict[str, object] = {
        "p_der_avail_kw": [10.0, 45.0, 88.0, 96.0, 92.0, 60.0, 20.0, 0.0],
        "p_load_kw": [16.0, 14.0, 10.0, 9.0, 11.0, 18.0, 24.0, 22.0],
        "q_load_kvar": [4.0, 3.5, 2.5, 2.2, 2.8, 4.5, 6.0, 5.5],
        "frequency_hz": [50.0, 50.0, 50.0, 50.35, 50.40, 50.0, 50.0, 50.0],
        "dt_hours": 0.25,
        "inverter": inverter,
        "droop": {"f_over_hz": 50.2, "s_pct": 5.0},
        "feeder": {
            "r_ohm": 0.22,
            "x_ohm": 0.08,
            "u_nominal_v": 400.0,
            "u_source_pu": 1.02,
            "i_max_a": 220.0,
        },
        "transformer": transformer,
    }
    if environment_id is not None:
        payload["environment_id"] = environment_id
    return payload


@pytest.fixture
async def seeded_environment(db: AsyncSession, auth_client: AsyncClient) -> Environment:
    """Create an owned environment with an LEC transformer + Solar PV + BESS."""
    user_email = getattr(auth_client, "_test_user_email")
    result = await db.execute(select(User).where(User.email == user_email))
    user = result.scalar_one()

    env = Environment(
        name="Almelo LV Feeder",
        environment_type="LEC",
        country="NL",
        latitude=52.3567,
        longitude=6.6625,
        user_id=user.id,
    )
    db.add(env)
    await db.flush()

    db.add(
        LEC(
            name="Almelo Community Grid",
            transformer_capacity_kw=250.0,
            environment_id=env.id,
        )
    )
    db.add(
        Asset(
            name="Rooftop PV Cluster",
            asset_type=AssetType.SOLAR_PV,
            capacity_kw=95.0,
            environment_id=env.id,
        )
    )
    db.add(
        Asset(
            name="Community BESS",
            asset_type=AssetType.BATTERY,
            capacity_kw=36.0,
            storage_kwh=80.0,
            efficiency=0.92,
            environment_id=env.id,
        )
    )
    await db.commit()
    await db.refresh(env)
    return env


@pytest.mark.asyncio
async def test_unauthenticated_requests_return_401(client: AsyncClient) -> None:
    endpoints = [
        ("/api/v1/grid-code-vvo/three-phase-unbalanced", _three_phase_payload()),
        ("/api/v1/grid-code-vvo/oltc-vvo", _oltc_payload()),
        ("/api/v1/grid-code-vvo/grid-code-compliance", _grid_code_payload()),
    ]
    for path, body in endpoints:
        resp = await client.post(path, json=body)
        assert resp.status_code == 401, f"{path} expected 401, got {resp.status_code}"


@pytest.mark.asyncio
async def test_all_three_endpoints_satisfy_physical_invariants(
    auth_client: AsyncClient,
) -> None:
    r1 = await auth_client.post(
        "/api/v1/grid-code-vvo/three-phase-unbalanced",
        json=_three_phase_payload(),
    )
    assert r1.status_code == 200, r1.text
    d1 = r1.json()
    assert d1["mode"] == "snapshot"
    assert d1["baseline"]["converged"] is True
    assert d1["balanced"]["converged"] is True
    assert d1["comparison"]["max_vuf_reduction_pct"] > 0.0
    assert d1["comparison"]["max_neutral_current_reduction_a"] > 0.0
    assert d1["comparison"]["en_50160_compliance_rescued"] is True

    r2 = await auth_client.post(
        "/api/v1/grid-code-vvo/oltc-vvo",
        json=_oltc_payload(),
    )
    assert r2.status_code == 200, r2.text
    d2 = r2.json()
    assert d2["optimized"]["total_load_kwh"] > 0.0
    assert d2["optimized"]["total_cost_eur"] <= d2["baseline"]["total_cost_eur"] + 1e-9
    assert (
        d2["optimized"]["total_cost_eur"]
        <= d2["passive_baseline"]["total_cost_eur"] + 1e-9
    )

    r3 = await auth_client.post(
        "/api/v1/grid-code-vvo/grid-code-compliance",
        json=_grid_code_payload(),
    )
    assert r3.status_code == 200, r3.text
    d3 = r3.json()
    assert d3["verdict"] in ("PASS", "WARN", "FAIL")
    assert d3["peak_voltage_reduction_pu"] > 0.0
    assert "lfsm_o" in d3["droop_modes"]
    for p_kw, q_kvar in zip(d3["inverter_p_kw"], d3["inverter_q_kvar"], strict=True):
        assert math.hypot(p_kw, q_kvar) <= 100.0 + 1e-9


@pytest.mark.asyncio
async def test_owned_environment_hydration_populates_capacities(
    auth_client: AsyncClient,
    seeded_environment: Environment,
) -> None:
    env_id = seeded_environment.id

    r1 = await auth_client.post(
        "/api/v1/grid-code-vvo/three-phase-unbalanced",
        json=_three_phase_payload(environment_id=env_id, s_max_phase_kva=None),
    )
    assert r1.status_code == 200, r1.text
    h1 = r1.json()["hydrated_from_environment"]
    assert h1["environment_id"] == env_id
    assert h1["lec_transformer_capacity_kw"] == pytest.approx(250.0)
    assert h1["total_solar_pv_kw"] == pytest.approx(95.0)
    assert h1["total_battery_power_kw"] == pytest.approx(36.0)
    assert "inverters[0].s_max_phase_kva" in h1["applied_fields"]

    r2 = await auth_client.post(
        "/api/v1/grid-code-vvo/oltc-vvo",
        json=_oltc_payload(environment_id=env_id, base_kva=None, s_rated_kva=None),
    )
    assert r2.status_code == 200, r2.text
    h2 = r2.json()["hydrated_from_environment"]
    assert "network.base_kva" in h2["applied_fields"]
    assert "inverters.B3.s_rated_kva" in h2["applied_fields"]

    r3 = await auth_client.post(
        "/api/v1/grid-code-vvo/grid-code-compliance",
        json=_grid_code_payload(
            environment_id=env_id, inverter_kva=None, transformer_kva=None
        ),
    )
    assert r3.status_code == 200, r3.text
    h3 = r3.json()["hydrated_from_environment"]
    assert "inverter.s_rated_kva" in h3["applied_fields"]
    assert "transformer.s_rated_kva" in h3["applied_fields"]


@pytest.mark.asyncio
async def test_foreign_and_missing_environment_id_return_404(
    auth_client: AsyncClient,
    seeded_environment: Environment,
) -> None:
    # Missing environment_id -> 404
    missing = await auth_client.post(
        "/api/v1/grid-code-vvo/grid-code-compliance",
        json=_grid_code_payload(environment_id=999999),
    )
    assert missing.status_code == 404

    # Register a second distinct user and attempt to access seeded_environment -> 404
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as other_client:
        uid = uuid.uuid4().hex[:8]
        reg = await other_client.post(
            "/api/v1/auth/register",
            json={
                "email": f"other-{uid}@example.com",
                "password": "otherpassword123",
                "name": "Other User",
            },
        )
        assert reg.status_code in (200, 201), reg.text
        token = reg.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        for path, body in (
            (
                "/api/v1/grid-code-vvo/three-phase-unbalanced",
                _three_phase_payload(environment_id=seeded_environment.id),
            ),
            (
                "/api/v1/grid-code-vvo/oltc-vvo",
                _oltc_payload(environment_id=seeded_environment.id),
            ),
            (
                "/api/v1/grid-code-vvo/grid-code-compliance",
                _grid_code_payload(environment_id=seeded_environment.id),
            ),
        ):
            resp = await other_client.post(path, json=body, headers=headers)
            assert resp.status_code == 404, (
                f"{path} expected 404, got {resp.status_code}"
            )


@pytest.mark.asyncio
async def test_non_finite_and_extra_fields_return_422(
    auth_client: AsyncClient,
) -> None:
    # Non-finite float strings ("NaN", "Infinity") -> 422
    for token in ("NaN", "Infinity", "-Infinity"):
        bad_gc = _grid_code_payload()
        bad_gc["p_der_avail_kw"] = [10.0, token, 20.0, 30.0, 20.0, 15.0, 10.0, 0.0]
        nan_resp = await auth_client.post(
            "/api/v1/grid-code-vvo/grid-code-compliance",
            json=bad_gc,
        )
        assert nan_resp.status_code == 422, (
            f"{token} expected 422, got {nan_resp.status_code}"
        )

    # Unknown extra field -> 422 (extra="forbid")
    extra_payload = _oltc_payload()
    extra_payload["unexpected_key"] = True
    extra_resp = await auth_client.post(
        "/api/v1/grid-code-vvo/oltc-vvo",
        json=extra_payload,
    )
    assert extra_resp.status_code == 422

    # Invalid physics (inverter on slack bus) -> 422
    bad_pf = _three_phase_payload()
    bad_pf["inverters"] = [
        {"inverter_id": "illegal", "bus_id": 0, "s_max_phase_kva": 10.0}
    ]
    bad_pf_resp = await auth_client.post(
        "/api/v1/grid-code-vvo/three-phase-unbalanced",
        json=bad_pf,
    )
    assert bad_pf_resp.status_code == 422
