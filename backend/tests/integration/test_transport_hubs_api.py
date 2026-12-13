"""Integration tests for /api/v1/transport-hubs/* endpoints."""

from __future__ import annotations

import uuid

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app


def _prices_24h_kwh() -> list[float]:
    return [
        0.055,
        0.048,
        0.042,
        0.040,
        0.046,
        0.072,
        0.118,
        0.165,
        0.152,
        0.105,
        0.068,
        0.045,
        0.032,
        0.038,
        0.058,
        0.095,
        0.158,
        0.228,
        0.245,
        0.205,
        0.152,
        0.112,
        0.082,
        0.062,
    ]


def _port_payload(environment_id: int | None = None) -> dict[str, object]:
    payload: dict[str, object] = {
        "horizon_steps": 24,
        "step_hours": 1.0,
        "substation_limit_kw": 4000.0,
        "berths": [
            {
                "berth_id": "B1",
                "ops_type": "hvsc_6_6kv",
                "max_power_kw": 3000.0,
                "grid_frequency_hz": 50,
            },
            {
                "berth_id": "B2",
                "ops_type": "hvsc_11kv",
                "max_power_kw": 2500.0,
                "grid_frequency_hz": 50,
            },
            {
                "berth_id": "B3",
                "ops_type": "none",
                "max_power_kw": 0.0,
                "standby_loss_kw": 0.0,
            },
        ],
        "vessel_calls": [
            {
                "call_id": "CONT-01",
                "berth_id": "B1",
                "vessel_type": "container",
                "gross_tonnage": 65000.0,
                "arrival_step": 2,
                "departure_step": 16,
                "berth_load_kw": 1800.0,
                "vessel_frequency_hz": 60,
                "ops_ready": True,
                "connect_steps": 1,
                "disconnect_steps": 1,
            },
            {
                "call_id": "FERRY-02",
                "berth_id": "B2",
                "vessel_type": "passenger",
                "gross_tonnage": 42000.0,
                "arrival_step": 6,
                "departure_step": 21,
                "berth_load_kw": 1400.0,
                "vessel_frequency_hz": 50,
                "ops_ready": True,
                "connect_steps": 1,
                "disconnect_steps": 1,
            },
        ],
        "electricity_price_eur_per_kwh": _prices_24h_kwh(),
        "demand_charge_eur_per_kw": 12.0,
        "diesel_price_eur_per_l": 0.95,
        "carbon_price_eur_per_tonne": 85.0,
        "bess": {
            "capacity_kwh": 2500.0,
            "max_charge_kw": 1200.0,
            "max_discharge_kw": 1200.0,
            "soc_min": 0.10,
            "soc_max": 0.90,
            "soc_init": 0.50,
            "peak_shave_target_kw": 2200.0,
        },
    }
    if environment_id is not None:
        payload["environment_id"] = environment_id
    return payload


def _airport_payload(environment_id: int | None = None) -> dict[str, object]:
    payload: dict[str, object] = {
        "import_prices_eur_per_kwh": _prices_24h_kwh(),
        "export_price_ratio": 0.75,
        "dt_hours": 1.0,
        "ambient_temp_c": [
            12.0,
            11.0,
            11.0,
            10.5,
            11.0,
            12.5,
            15.0,
            18.0,
            21.0,
            23.5,
            25.5,
            27.0,
            28.0,
            28.5,
            27.5,
            26.0,
            24.0,
            21.5,
            19.0,
            17.0,
            15.5,
            14.5,
            13.5,
            12.5,
        ],
        "terminal_base_load_kw": [220.0] * 6 + [380.0] * 12 + [260.0] * 6,
        "turnarounds": [
            {
                "flight_id": "KL102",
                "aircraft_class": "narrow_body",
                "t_arr": 6,
                "t_dep": 9,
            },
            {
                "flight_id": "KL408",
                "aircraft_class": "wide_body",
                "t_arr": 11,
                "t_dep": 15,
            },
            {
                "flight_id": "EV09",
                "aircraft_class": "regional_electric",
                "t_arr": 15,
                "t_dep": 18,
                "energy_kwh": 260.0,
                "p_max_kw": 180.0,
            },
        ],
        "egse_sessions": [
            {
                "session_id": "TUG-01",
                "equipment_type": "pushback_tug",
                "t_arr": 5,
                "t_dep": 16,
                "battery_capacity_kwh": 180.0,
                "soc_init": 0.25,
                "soc_target": 0.90,
                "p_charge_max_kw": 60.0,
                "v2g_enabled": True,
                "p_discharge_max_kw": 50.0,
            },
            {
                "session_id": "BAG-02",
                "equipment_type": "baggage_tractor",
                "t_arr": 14,
                "t_dep": 23,
                "battery_capacity_kwh": 120.0,
                "soc_init": 0.20,
                "soc_target": 0.88,
                "p_charge_max_kw": 44.0,
                "v2g_enabled": False,
            },
        ],
        "bess": {
            "capacity_kwh": 1200.0,
            "p_charge_max_kw": 450.0,
            "p_discharge_max_kw": 450.0,
            "soc_min": 0.10,
            "soc_max": 0.95,
            "emergency_reserve_soc": 0.20,
            "soc_init": 0.55,
            "soc_terminal_min": 0.40,
            "soc_terminal_max": 0.90,
            "degradation_eur_per_kwh": 0.015,
        },
        "peak_demand_charge_eur_per_kw": 14.0,
    }
    if environment_id is not None:
        payload["environment_id"] = environment_id
    return payload


def _rail_payload(environment_id: int | None = None) -> dict[str, object]:
    payload: dict[str, object] = {
        "traction_demand_kw": [
            420.0,
            360.0,
            320.0,
            340.0,
            520.0,
            980.0,
            1650.0,
            2250.0,
            2150.0,
            1580.0,
            1320.0,
            1280.0,
            1350.0,
            1420.0,
            1580.0,
            1850.0,
            2320.0,
            2450.0,
            2050.0,
            1480.0,
            1120.0,
            880.0,
            680.0,
            520.0,
        ],
        "regen_braking_kw": [
            140.0,
            120.0,
            105.0,
            115.0,
            190.0,
            380.0,
            620.0,
            840.0,
            790.0,
            580.0,
            490.0,
            470.0,
            500.0,
            530.0,
            600.0,
            710.0,
            880.0,
            920.0,
            760.0,
            540.0,
            410.0,
            310.0,
            230.0,
            175.0,
        ],
        "import_price_eur_per_kwh": _prices_24h_kwh(),
        "export_price_eur_per_kwh": 0.03,
        "receptivity_fraction": 0.35,
        "step_hours": 1.0,
        "nominal_voltage_v": 1500.0,
        "reversible_substation": False,
        "capacity_kwh": 1500.0,
        "p_charge_max_kw": 1000.0,
        "p_discharge_max_kw": 1000.0,
        "soc_min": 0.10,
        "soc_max": 0.90,
        "soc_init": 0.50,
        "enforce_terminal_soc": True,
        "demand_charge_eur_per_kw": 15.0,
    }
    if environment_id is not None:
        payload["environment_id"] = environment_id
    return payload


@pytest.mark.asyncio
async def test_all_three_endpoints_succeed_and_satisfy_physics(
    auth_client: AsyncClient,
) -> None:
    r_port = await auth_client.post(
        "/api/v1/transport-hubs/port-cold-ironing",
        json=_port_payload(),
    )
    assert r_port.status_code == 200, r_port.text
    d_port = r_port.json()
    assert d_port["energy_summary"]["ops_coverage_ratio"] > 0.7
    assert d_port["energy_summary"]["max_power_balance_residual_kw"] < 1e-6
    assert d_port["energy_summary"]["bess_energy_conservation_residual_kwh"] < 1e-6
    assert d_port["financials"]["total_cost_savings_eur"] > 0.0
    assert d_port["fueleu_maritime"]["avoided_penalty_eur"] > 0.0

    r_airport = await auth_client.post(
        "/api/v1/transport-hubs/airport-egse",
        json=_airport_payload(),
    )
    assert r_airport.status_code == 200, r_airport.text
    d_airport = r_airport.json()
    assert d_airport["kpis"]["total_opex_savings_eur"] > 0.0
    assert d_airport["kpis"]["peak_feeder_reduction_kw"] > 0.0
    assert d_airport["kpis"]["avoided_apu_co2_kg"] > 0.0
    assert d_airport["kpis"]["avoided_diesel_gse_co2_kg"] > 0.0
    assert (
        d_airport["flexible"]["total_cost_eur"]
        <= d_airport["baseline"]["total_cost_eur"] + 1e-6
    )

    r_rail = await auth_client.post(
        "/api/v1/transport-hubs/rail-regen-ess",
        json=_rail_payload(),
    )
    assert r_rail.status_code == 200, r_rail.text
    d_rail = r_rail.json()
    assert d_rail["kpis"]["rheostatic_waste_avoided_kwh"] > 0.0
    assert d_rail["kpis"]["total_cost_savings_eur"] > 0.0
    assert (
        d_rail["kpis"]["braking_recovery_ratio_pct"]
        > d_rail["kpis"]["baseline_braking_recovery_ratio_pct"]
    )
    for err_key, err_val in d_rail["conservation"].items():
        assert abs(float(err_val)) < 1e-6, f"{err_key}={err_val}"


@pytest.mark.asyncio
async def test_requires_authentication(client: AsyncClient) -> None:
    for path, body in (
        ("/api/v1/transport-hubs/port-cold-ironing", _port_payload()),
        ("/api/v1/transport-hubs/airport-egse", _airport_payload()),
        ("/api/v1/transport-hubs/rail-regen-ess", _rail_payload()),
    ):
        resp = await client.post(path, json=body)
        assert resp.status_code == 401


@pytest.mark.asyncio
async def test_environment_hydration_and_anti_idor_404(
    auth_client: AsyncClient,
    environment_id: int,
) -> None:
    # Owned environment hydrates cleanly across all 3 endpoints
    for path, body in (
        ("/api/v1/transport-hubs/port-cold-ironing", _port_payload(environment_id)),
        ("/api/v1/transport-hubs/airport-egse", _airport_payload(environment_id)),
        ("/api/v1/transport-hubs/rail-regen-ess", _rail_payload(environment_id)),
    ):
        r_own = await auth_client.post(path, json=body)
        assert r_own.status_code == 200, f"{path}: {r_own.text}"
        hydrated = r_own.json()["hydrated_from_environment"]
        assert hydrated is not None
        assert hydrated["environment_id"] == environment_id
        assert hydrated["unit_convention"] == "kW_direct"

    # Missing environment_id -> HTTP 404
    r_missing = await auth_client.post(
        "/api/v1/transport-hubs/rail-regen-ess",
        json=_rail_payload(environment_id=999999),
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
                "email": f"th-idor-{uid}@example.com",
                "password": "testpassword123",
                "name": "Other Tenant",
            },
        )
        assert reg.status_code == 201
        other_headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

        for path, body in (
            (
                "/api/v1/transport-hubs/port-cold-ironing",
                _port_payload(environment_id),
            ),
            (
                "/api/v1/transport-hubs/airport-egse",
                _airport_payload(environment_id),
            ),
            (
                "/api/v1/transport-hubs/rail-regen-ess",
                _rail_payload(environment_id),
            ),
        ):
            r_idor = await other_client.post(path, json=body, headers=other_headers)
            assert r_idor.status_code == 404, (
                f"{path} leaked foreign env: {r_idor.status_code}"
            )


@pytest.mark.asyncio
async def test_strict_json_nan_infinity_and_domain_traps_return_422(
    auth_client: AsyncClient,
) -> None:
    # 1. Raw unquoted JSON NaN / Infinity / -Infinity -> HTTP 422 (never 500)
    for token in ("NaN", "Infinity", "-Infinity"):
        raw = (
            '{"horizon_steps": 4, "step_hours": '
            + token
            + ', "substation_limit_kw": 1000, '
            '"berths": [{"berth_id": "B1", "ops_type": "lvsc", "max_power_kw": 500}]}'
        )
        resp = await auth_client.post(
            "/api/v1/transport-hubs/port-cold-ironing",
            content=raw.encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        assert resp.status_code == 422, (
            f"Expected 422 for {token}, got {resp.status_code}"
        )

    # 2. Extra unknown field (extra="forbid") -> HTTP 422
    bad_extra = _rail_payload()
    bad_extra["unexpected_key"] = 123
    r_extra = await auth_client.post(
        "/api/v1/transport-hubs/rail-regen-ess", json=bad_extra
    )
    assert r_extra.status_code == 422

    # 3. Port trap: ops_type == "none" with non-zero max_power_kw -> HTTP 422
    bad_port_none = _port_payload()
    bad_port_none["berths"] = [
        {"berth_id": "B1", "ops_type": "none", "max_power_kw": 500.0}
    ]
    bad_port_none["vessel_calls"] = []
    r_p1 = await auth_client.post(
        "/api/v1/transport-hubs/port-cold-ironing", json=bad_port_none
    )
    assert r_p1.status_code == 422

    # 4. Port trap: overlapping vessel calls on same berth -> HTTP 422
    bad_port_overlap = _port_payload()
    bad_port_overlap["vessel_calls"] = [
        {
            "call_id": "C1",
            "berth_id": "B1",
            "vessel_type": "container",
            "gross_tonnage": 50000.0,
            "arrival_step": 2,
            "departure_step": 10,
            "berth_load_kw": 1200.0,
        },
        {
            "call_id": "C2",
            "berth_id": "B1",
            "vessel_type": "container",
            "gross_tonnage": 50000.0,
            "arrival_step": 8,
            "departure_step": 14,
            "berth_load_kw": 1200.0,
        },
    ]
    r_p2 = await auth_client.post(
        "/api/v1/transport-hubs/port-cold-ironing", json=bad_port_overlap
    )
    assert r_p2.status_code == 422

    # 5. Airport trap: v2g_enabled=False with soc_target < soc_init -> HTTP 422
    bad_airport_soc = _airport_payload()
    bad_airport_soc["egse_sessions"] = [
        {
            "session_id": "BAD-SOC",
            "equipment_type": "baggage_tractor",
            "t_arr": 2,
            "t_dep": 10,
            "battery_capacity_kwh": 100.0,
            "soc_init": 0.70,
            "soc_target": 0.40,
            "p_charge_max_kw": 50.0,
            "v2g_enabled": False,
        }
    ]
    r_a1 = await auth_client.post(
        "/api/v1/transport-hubs/airport-egse", json=bad_airport_soc
    )
    assert r_a1.status_code == 422

    # 6. Airport trap: infeasible eGSE deadline -> HTTP 422
    bad_airport_deadline = _airport_payload()
    bad_airport_deadline["egse_sessions"] = [
        {
            "session_id": "BAD-DL",
            "equipment_type": "pushback_tug",
            "t_arr": 2,
            "t_dep": 3,
            "battery_capacity_kwh": 300.0,
            "soc_init": 0.10,
            "soc_target": 0.95,
            "p_charge_max_kw": 20.0,
            "v2g_enabled": False,
        }
    ]
    r_a2 = await auth_client.post(
        "/api/v1/transport-hubs/airport-egse", json=bad_airport_deadline
    )
    assert r_a2.status_code == 422

    # 7. Rail trap: mismatched regen_braking_kw length -> HTTP 422
    bad_rail_len = _rail_payload()
    bad_rail_len["regen_braking_kw"] = [100.0, 100.0, 100.0, 100.0]
    r_r1 = await auth_client.post(
        "/api/v1/transport-hubs/rail-regen-ess", json=bad_rail_len
    )
    assert r_r1.status_code == 422
