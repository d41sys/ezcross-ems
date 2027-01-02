"""Async API integration tests for Research Analytics Studio (P11/P13/P15/P16/P17/P19)."""

from __future__ import annotations

import math
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_access_token, hash_password
from app.models.enums import (
    AlgorithmType,
    Country,
    EnvironmentType,
    ScenarioStrategy,
    SimulationScope,
    SimulationStatus,
)
from app.models.environment import Environment
from app.models.scenario import Scenario
from app.models.simulation import Simulation
from app.models.strategy import Strategy
from app.models.user import User
from app.services.research_analytics_service import (
    _extract_soc_series_from_simulation,
    _simulated_capacity_kwh,
)


def _sample_dispatch_rows() -> list[dict[str, float]]:
    """24-hour dispatch profile with PV generation, grid import/export, and battery cycling."""
    rows: list[dict[str, float]] = []
    socs = [
        0.50,
        0.45,
        0.40,
        0.35,
        0.30,
        0.28,
        0.30,
        0.40,
        0.55,
        0.72,
        0.85,
        0.90,
        0.88,
        0.82,
        0.75,
        0.65,
        0.52,
        0.38,
        0.26,
        0.20,
        0.25,
        0.32,
        0.40,
        0.48,
    ]
    pv_kw = [
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
        1.5,
        8.0,
        22.0,
        36.0,
        48.0,
        56.0,
        60.0,
        58.0,
        52.0,
        42.0,
        28.0,
        14.0,
        4.0,
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
    ]
    demand_kw = [
        18.0,
        16.0,
        15.0,
        15.0,
        16.0,
        20.0,
        28.0,
        35.0,
        40.0,
        42.0,
        44.0,
        45.0,
        44.0,
        43.0,
        41.0,
        39.0,
        42.0,
        46.0,
        38.0,
        30.0,
        24.0,
        22.0,
        20.0,
        18.0,
    ]
    for hr in range(24):
        surplus = pv_kw[hr] - demand_kw[hr]
        grid_imp = max(0.0, -surplus * 0.7)
        grid_exp = max(0.0, surplus * 0.4)
        batt_ch = max(0.0, surplus * 0.6)
        batt_dis = max(0.0, -surplus * 0.3)
        rows.append(
            {
                "hour": float(hr),
                "demand_kw": demand_kw[hr],
                "pv_kw": pv_kw[hr],
                "grid_import_kw": grid_imp,
                "grid_export_kw": grid_exp,
                "battery_charge_kw": batt_ch,
                "battery_discharge_kw": batt_dis,
                "battery_soc": socs[hr],
            }
        )
    return rows


async def _create_user_with_simulation(
    db: AsyncSession,
    *,
    email: str,
    name: str,
) -> tuple[User, dict[str, str], Environment, Simulation]:
    user = User(
        email=email,
        password_hash=hash_password("analytics-pass-123"),
        name=name,
    )
    db.add(user)
    await db.flush()

    env = Environment(
        name=f"{name} Microgrid",
        environment_type=EnvironmentType.BUILDING,
        country=Country.NL,
        user_id=user.id,
    )
    db.add(env)
    await db.flush()

    scenario = Scenario(
        name="Baseline vs EMS",
        strategy=ScenarioStrategy.BALANCED,
        environment_id=env.id,
    )
    db.add(scenario)
    await db.flush()

    strategy = Strategy(
        name="MILP Strategy",
        scenario_id=scenario.id,
        scope=SimulationScope.NETWORK,
        algorithm=AlgorithmType.MILP,
    )
    db.add(strategy)
    await db.flush()

    sim = Simulation(
        strategy_id=strategy.id,
        status=SimulationStatus.COMPLETED,
        algorithm_used="MILP",
        horizon_hours=24,
        dispatch=_sample_dispatch_rows(),
        kpis={"total_cost_eur": 1240.0, "self_sufficiency_pct": 54.0},
    )
    db.add(sim)
    await db.commit()
    await db.refresh(user)
    await db.refresh(env)
    await db.refresh(sim)

    token = create_access_token(user.id)
    headers = {"Authorization": f"Bearer {token}"}
    return user, headers, env, sim


async def test_analytics_endpoints_require_authentication(client: AsyncClient) -> None:
    assert (await client.get("/api/v1/analytics/catalog")).status_code == 401
    for path in (
        "/api/v1/analytics/carbon",
        "/api/v1/analytics/battery-degradation",
        "/api/v1/analytics/capacity-sweep",
        "/api/v1/analytics/conformal-price-forecast",
        "/api/v1/analytics/ipmvp-mv",
        "/api/v1/analytics/dr-event",
    ):
        resp = await client.post(path, json={})
        assert resp.status_code == 401, path


async def test_analytics_catalog_lists_all_six_modules(
    auth_client: AsyncClient,
) -> None:
    resp = await auth_client.get("/api/v1/analytics/catalog")
    assert resp.status_code == 200
    body = resp.json()
    codes = [item["code"] for item in body["modules"]]
    assert codes == ["P11", "P13", "P15", "P16", "P17", "P19"]


async def test_p11_carbon_and_p13_degradation_simulation_backed_and_idor_404(
    client: AsyncClient,
    db: AsyncSession,
) -> None:
    _, owner_headers, _, owner_sim = await _create_user_with_simulation(
        db, email="owner-analytics@example.com", name="Owner"
    )
    _, other_headers, _, _ = await _create_user_with_simulation(
        db, email="other-analytics@example.com", name="Other"
    )

    # Cross-user IDOR returns 404 (not 403 / 200) for both P11 and P13
    idor_p11 = await client.post(
        "/api/v1/analytics/carbon",
        headers=other_headers,
        json={"simulation_id": owner_sim.id, "country": "NL"},
    )
    assert idor_p11.status_code == 404

    idor_p13 = await client.post(
        "/api/v1/analytics/battery-degradation",
        headers=other_headers,
        json={"simulation_id": owner_sim.id, "chemistry": "LFP", "capacity_kwh": 100.0},
    )
    assert idor_p13.status_code == 404

    # Owner succeeds on P11 Carbon Accounting from real persisted simulation dispatch
    p11_resp = await client.post(
        "/api/v1/analytics/carbon",
        headers=owner_headers,
        json={"simulation_id": owner_sim.id, "country": "NL"},
    )
    assert p11_resp.status_code == 200, p11_resp.text
    p11 = p11_resp.json()
    assert p11["source_simulation_id"] == owner_sim.id
    assert p11["country"] == "NL"
    assert p11["intervals"] == 24
    assert p11["scope2_dual_reporting"]["location_based_avoided_kg"] > 0.0
    assert p11["cfe_247_matching"]["controlled"]["cfe_247_pct"] > 0.0
    assert p11["reconciliation"]["all_balances_reconciled"] is True

    # Owner succeeds on P13 Battery Degradation from real persisted simulation dispatch
    p13_resp = await client.post(
        "/api/v1/analytics/battery-degradation",
        headers=owner_headers,
        json={
            "simulation_id": owner_sim.id,
            "chemistry": "NMC",
            "capacity_kwh": 120.0,
            "ambient_temp_c": 30.0,
            "capex_eur_per_kwh": 320.0,
        },
    )
    assert p13_resp.status_code == 200, p13_resp.text
    p13 = p13_resp.json()
    assert p13["source_simulation_id"] == owner_sim.id
    assert p13["summary"]["chemistry"] == "NMC"
    assert p13["summary"]["equivalent_full_cycles"] > 0.0
    assert p13["summary"]["total_fade"] > 0.0
    assert p13["summary"]["lcos_eur_per_mwh"] > 0.0
    assert p13["audit_receipt"]["all_checks_reconciled"] is True


async def test_all_six_endpoints_end_to_end_and_422_validation(
    auth_client: AsyncClient,
) -> None:
    # 1. P11 Carbon Accounting (explicit profiles)
    p11_resp = await auth_client.post(
        "/api/v1/analytics/carbon",
        json={
            "country": "BE",
            "baseline": {
                "demand_kwh": [20.0, 25.0, 30.0, 22.0],
                "grid_import_kwh": [20.0, 25.0, 30.0, 22.0],
            },
            "controlled": {
                "demand_kwh": [20.0, 25.0, 30.0, 22.0],
                "grid_import_kwh": [10.0, 10.0, 12.0, 14.0],
                "self_consumed_cfe_kwh": [10.0, 15.0, 18.0, 8.0],
                "contracted_gc_kwh": [4.0, 4.0, 4.0, 4.0],
            },
        },
    )
    assert p11_resp.status_code == 200, p11_resp.text
    assert p11_resp.json()["scope2_dual_reporting"]["market_based_avoided_kg"] > 0.0

    # P11 422 when missing both simulation_id and profiles
    assert (
        await auth_client.post("/api/v1/analytics/carbon", json={"country": "NL"})
    ).status_code == 422

    # 2. P13 Battery Degradation (explicit SoC series)
    p13_resp = await auth_client.post(
        "/api/v1/analytics/battery-degradation",
        json={
            "soc_series": [0.2, 0.85, 0.25, 0.90, 0.15, 0.80, 0.20],
            "dt_hours": 1.0,
            "capacity_kwh": 100.0,
            "chemistry": "LFP",
            "ambient_temp_c": 25.0,
        },
    )
    assert p13_resp.status_code == 200, p13_resp.text
    assert p13_resp.json()["summary"]["marginal_wear_cost_eur_per_mwh"] > 0.0

    # P13 422 when missing soc_series and simulation_id
    assert (
        await auth_client.post(
            "/api/v1/analytics/battery-degradation", json={"chemistry": "LFP"}
        )
    ).status_code == 422

    # 3. P15 Capacity Sweep
    p15_resp = await auth_client.post(
        "/api/v1/analytics/capacity-sweep",
        json={
            "load_kw": [20.0, 18.0, 22.0, 35.0, 50.0, 60.0, 55.0, 45.0, 30.0, 25.0],
            "pv_unit_profile_kw_per_kwp": [
                0.0,
                0.0,
                0.1,
                0.4,
                0.7,
                0.85,
                0.8,
                0.5,
                0.15,
                0.0,
            ],
            "pv_capacities_kwp": [0.0, 40.0, 80.0],
            "bess_capacities_kwh": [0.0, 50.0, 100.0],
            "import_tariff_eur_per_kwh": 0.30,
            "export_tariff_eur_per_kwh": 0.06,
        },
    )
    assert p15_resp.status_code == 200, p15_resp.text
    p15 = p15_resp.json()
    assert len(p15["grid"]) == 9
    assert p15["baseline_delta"]["annualized_cost_savings_eur"] >= 0.0

    # P15 422 on mismatched load / pv length
    assert (
        await auth_client.post(
            "/api/v1/analytics/capacity-sweep",
            json={
                "load_kw": [10.0, 20.0],
                "pv_unit_profile_kw_per_kwp": [0.1],
            },
        )
    ).status_code == 422

    # 4. P16 Conformal Day-Ahead Price Forecast
    y_cal = [45.0 + 25.0 * math.sin(i * 0.5) + (i % 5 - 2) * 3.0 for i in range(48)]
    y_hat_cal = [45.0 + 25.0 * math.sin(i * 0.5) for i in range(48)]
    y_hat_test = [48.0 + 30.0 * math.sin(i * 0.5) for i in range(24)]
    y_test = [48.0 + 30.0 * math.sin(i * 0.5) + (i % 3 - 1) * 2.5 for i in range(24)]
    p16_resp = await auth_client.post(
        "/api/v1/analytics/conformal-price-forecast",
        json={
            "method": "split",
            "mode": "symmetric",
            "alpha": 0.1,
            "y_cal": y_cal,
            "y_hat_cal": y_hat_cal,
            "y_hat_test": y_hat_test,
            "y_test": y_test,
            "bess": {
                "capacity_kwh": 100.0,
                "max_charge_kw": 50.0,
                "max_discharge_kw": 50.0,
            },
        },
    )
    assert p16_resp.status_code == 200, p16_resp.text
    p16 = p16_resp.json()
    assert p16["method"] == "split"
    assert len(p16["conformal"]["predictions"]["lower"]) == 24
    assert p16["diagnostics"]["picp"] >= 0.5
    assert p16["bess_arbitrage"]["summary"]["robust_worst_case_non_negative"] is True

    # P16 422 when split method omits calibration series
    assert (
        await auth_client.post(
            "/api/v1/analytics/conformal-price-forecast",
            json={"method": "split", "alpha": 0.1},
        )
    ).status_code == 422

    # 5. P17 Weather-Normalised IPMVP M&V / EnPI
    base_temps = [2.0, 4.0, 7.0, 11.0, 15.0, 19.0, 22.0, 21.0, 17.0, 12.0, 7.0, 3.0]
    base_energy = [
        1000.0 + 45.0 * max(0.0, 16.0 - t) + (idx % 2 - 0.5) * 4.0
        for idx, t in enumerate(base_temps)
    ]
    rep_temps = [3.0, 5.0, 8.0, 12.0, 16.0, 20.0]
    rep_energy = [(1000.0 + 45.0 * max(0.0, 16.0 - t)) * 0.85 for t in rep_temps]
    p17_resp = await auth_client.post(
        "/api/v1/analytics/ipmvp-mv",
        json={
            "baseline_temp_c": base_temps,
            "baseline_energy_kwh": base_energy,
            "reporting_temp_c": rep_temps,
            "reporting_energy_kwh": rep_energy,
            "model_type": "3P_H",
            "granularity": "monthly",
            "enpi_denominator": 2500.0,
        },
    )
    assert p17_resp.status_code == 200, p17_resp.text
    p17 = p17_resp.json()
    assert p17["audit_summary"]["ashrae14_compliant"] is True
    assert p17["audit_summary"]["total_avoided_kwh"] > 0.0
    assert p17["audit_summary"]["all_reconciled"] is True

    # P17 422 on mismatched baseline lengths
    assert (
        await auth_client.post(
            "/api/v1/analytics/ipmvp-mv",
            json={
                "baseline_temp_c": [5.0, 10.0, 15.0],
                "baseline_energy_kwh": [1000.0, 900.0, 800.0, 700.0],
                "reporting_temp_c": [10.0],
                "reporting_energy_kwh": [800.0],
            },
        )
    ).status_code == 422

    # 6. P19 OpenADR 3.0 DR Event Simulator & CBL Settlement
    horizon = 16
    base_day = [
        80.0,
        82.0,
        85.0,
        90.0,
        95.0,
        105.0,
        115.0,
        120.0,
        122.0,
        125.0,
        120.0,
        115.0,
        108.0,
        100.0,
        92.0,
        86.0,
    ]
    historical_days: list[dict[str, Any]] = [
        {
            "day_id": f"2026-06-0{d}",
            "load_kw": [v + d * 1.5 for v in base_day],
        }
        for d in range(1, 6)
    ]
    # Metered event day curtails ~35 kW during steps 8..12
    metered = [
        (v + 3.0 - 35.0) if 8 <= idx < 12 else (v + 3.0)
        for idx, v in enumerate(base_day)
    ]
    p19_resp = await auth_client.post(
        "/api/v1/analytics/dr-event",
        json={
            "site_net_import_kw": metered,
            "metered_load_kw": metered,
            "dt_hours": 0.25,
            "event_start_step": 8,
            "event_end_step": 12,
            "committed_reduction_kw": 30.0,
            "energy_payment_eur_per_kwh": 0.85,
            "capacity_payment_eur_per_kw": 2.0,
            "events": [
                {
                    "event_id": "evt-peak-01",
                    "program_id": "tue-dr-flex",
                    "priority": 1,
                    "opt_state": "opt_in",
                    "intervals": [
                        {
                            "start_step": 8,
                            "end_step": 12,
                            "payloads": [
                                {
                                    "type": "IMPORT_CAPACITY_LIMIT",
                                    "values": [95.0],
                                }
                            ],
                        }
                    ],
                }
            ],
            "historical_days": historical_days,
            "x_days": 4,
            "y_days": 5,
            "adjustment_window_steps": [4, 5, 6, 7],
        },
    )
    assert p19_resp.status_code == 200, p19_resp.text
    p19 = p19_resp.json()
    assert p19["horizon"] == horizon
    assert p19["reconciliation_ok"] is True
    assert p19["mv_settlement"]["verified_reduction_kwh"] > 0.0
    assert p19["mv_settlement"]["net_payout_eur"] > 0.0
    assert p19["mv_settlement"]["compliance_status"] == "PASS"

    # P19 422 when x_days > y_days
    assert (
        await auth_client.post(
            "/api/v1/analytics/dr-event",
            json={
                "site_net_import_kw": metered,
                "metered_load_kw": metered,
                "event_start_step": 8,
                "event_end_step": 12,
                "committed_reduction_kw": 30.0,
                "energy_payment_eur_per_kwh": 0.85,
                "events": [],
                "historical_days": historical_days,
                "x_days": 6,
                "y_days": 5,
            },
        )
    ).status_code == 422


def test_the_charge_of_a_run_is_a_share_of_its_own_battery() -> None:
    rows = [{"battery_soc": energy} for energy in (45.0, 5.0, 45.0)]
    run = Simulation(id=1, dispatch=rows, kpis={"battery_capacity_kwh": 50.0})
    capacity = _simulated_capacity_kwh(run)
    assert capacity == 50.0
    shares = _extract_soc_series_from_simulation(run, capacity_kwh=capacity, dt_hours=1)
    assert shares == pytest.approx([0.9, 0.1, 0.9])
