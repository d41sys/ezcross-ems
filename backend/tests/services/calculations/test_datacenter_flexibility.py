"""Tests for ISO/IEC 30134 data center flexibility, waste-heat & N+1 UPS module."""

from __future__ import annotations

import math
import random
from typing import Any

import pytest

from app.services.calculations.datacenter_flexibility import (
    compute_datacenter_kpis,
    evaluate_datacenter_flexibility,
    simulate_datacenter_flexibility,
)


def _is_close(a: float, b: float, scale: float | None = None) -> bool:
    ref = max(abs(a), abs(b)) if scale is None else abs(scale)
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=max(1e-12, 1e-9 * ref))


# ---------------------------------------------------------------------------
# 1. ISO/IEC 30134 KPIs & Cooling / Waste-Heat Physics
# ---------------------------------------------------------------------------
def test_iso30134_exact_kpis_no_renewables_no_whr() -> None:
    """Verify exact ISO/IEC 30134-2/3/6/8/9 formulas with constant inputs."""
    horizon = 24
    it_kw = [100.0] * horizon
    t_amb = [10.0] * horizon  # below air free-cooling threshold (12 C) -> COP = 12.0
    grid_ef = 0.40

    res = compute_datacenter_kpis(
        {
            "it_load_kw": it_kw,
            "ambient_temp_c": t_amb,
            "dt_hours": 1.0,
            "cooling_type": "air",
            "eta_ups_path": 0.95,
            "aux_load_kw": 5.0,
            "enable_waste_heat_recovery": False,
            "grid_emission_factor_kg_per_kwh": grid_ef,
            "water_intensity_l_per_kwh_rejected": 0.40,
        }
    )

    expected_e_it = 2400.0
    expected_e_cool = 2400.0 / 12.0
    expected_e_loss = 2400.0 * (1.0 / 0.95 - 1.0)
    expected_e_aux = 5.0 * 24.0
    expected_e_total = (
        expected_e_it + expected_e_cool + expected_e_loss + expected_e_aux
    )
    expected_pue = expected_e_total / expected_e_it

    assert res["thermal_reconciled"] is True
    assert res["electrical_reconciled"] is True
    assert res["pue"] >= 1.0
    assert _is_close(res["e_it_kwh"], expected_e_it)
    assert _is_close(res["e_total_kwh"], expected_e_total)
    assert _is_close(res["pue"], expected_pue)
    assert _is_close(res["pue_excluding_hp"], expected_pue)
    assert res["ref"] == 0.0
    assert res["erf"] == 0.0
    assert res["erf_capture_only"] == 0.0
    # ISO/IEC 30134-8 identity: CUE == PUE * CEF when onsite/grid renewables == 0
    assert _is_close(res["cue_kg_per_kwh"], expected_pue * grid_ef)
    # All IT heat is rejected when WHR is disabled -> WUE == water_intensity
    assert _is_close(res["wue_l_per_kwh"], 0.40)
    assert res["hp_boost_active"] is False
    assert res["hp_cop"] is None


def test_iso30134_ref_bounds_with_onsite_pv_and_grid_ppa() -> None:
    """Verify REF stays strictly in [0, 1] even when onsite PV exceeds facility load."""
    res = compute_datacenter_kpis(
        {
            "it_load_kw": [100.0, 100.0, 100.0, 100.0],
            "ambient_temp_c": [15.0, 15.0, 15.0, 15.0],
            "cooling_type": "liquid",
            "t_dh_supply_c": 55.0,  # direct exchange (<= 60 C capture)
            "renewable_kw": [500.0, 50.0, 0.0, 0.0],  # step 0 has huge PV surplus
            "grid_renewable_share": 0.25,
            "grid_emission_factor_kg_per_kwh": [0.30, 0.35, 0.40, 0.45],
        }
    )

    assert 0.0 <= res["ref"] <= 1.0
    assert res["pue"] >= 1.0
    assert res["e_onsite_renewable_used_kwh"] < 550.0
    assert res["e_renewable_kwh"] <= res["e_total_kwh"] + 1e-12
    assert _is_close(res["ref"], res["e_renewable_kwh"] / res["e_total_kwh"])
    assert res["thermal_reconciled"] is True
    assert res["electrical_reconciled"] is True


def test_ambient_cooling_cop_monotonicity_air_and_liquid() -> None:
    """Verify cooling COP is monotonically non-increasing with ambient temperature."""
    temps = [float(t) for t in range(-10, 46)]
    it_kw = [200.0] * len(temps)

    for cooling_type in ("air", "liquid", "direct_to_chip"):
        res = compute_datacenter_kpis(
            {
                "it_load_kw": it_kw,
                "ambient_temp_c": temps,
                "cooling_type": cooling_type,
                "enable_waste_heat_recovery": False,
            }
        )
        cops = res["cop_cooling_series"]
        pue_marg = res["pue_marginal_series"]

        for i in range(1, len(cops)):
            assert cops[i] <= cops[i - 1] + 1e-12
            assert pue_marg[i] >= pue_marg[i - 1] - 1e-12
            assert pue_marg[i] > 1.0

        # Free cooling at -10 C strictly better than mechanical chiller at +40 C
        assert cops[0] > cops[-1]
        assert res["cop_cooling_max"] == cops[0]
        assert res["cop_cooling_min"] == cops[-1]


def test_liquid_vs_air_waste_heat_and_hp_boost_first_law() -> None:
    """Verify direct-to-chip liquid direct exchange vs air-cooled HP boost First Law."""
    base_args: dict[str, Any] = {
        "it_load_kw": [500.0] * 10,
        "ambient_temp_c": [18.0] * 10,
        "dt_hours": 1.0,
        "t_dh_supply_c": 60.0,
    }

    liquid = compute_datacenter_kpis({**base_args, "cooling_type": "direct_to_chip"})
    air = compute_datacenter_kpis({**base_args, "cooling_type": "air"})

    # Liquid at 60 C capture -> 60 C DH needs no HP boost
    assert liquid["cooling_type"] == "liquid"
    assert liquid["hp_boost_active"] is False
    assert liquid["hp_cop"] is None
    assert liquid["q_hp_boost_elec_kwh"] == 0.0
    assert _is_close(liquid["q_waste_captured_kwh"], 0.80 * liquid["q_it_heat_kwh"])
    assert _is_close(liquid["q_reused_dh_kwh"], liquid["q_waste_captured_kwh"])
    assert _is_close(
        liquid["q_it_heat_kwh"],
        liquid["q_waste_captured_kwh"] + liquid["q_waste_rejected_kwh"],
    )
    assert liquid["thermal_reconciled"] is True
    assert 0.0 <= liquid["erf"] <= 1.0

    # Air at 35 C capture -> 60 C DH requires Carnot/Lorentz HP boost
    assert air["hp_boost_active"] is True
    assert air["hp_cop"] is not None and air["hp_cop"] > 1.0
    expected_carnot = (60.0 + 273.15) / (60.0 - 35.0)
    assert _is_close(air["hp_cop"], 0.50 * expected_carnot)
    assert air["q_hp_boost_elec_kwh"] > 0.0
    assert _is_close(
        air["q_hp_boost_elec_kwh"],
        air["q_reused_dh_kwh"] / air["hp_cop"],
    )
    assert _is_close(
        air["q_reused_dh_kwh"],
        air["q_waste_captured_kwh"] + air["q_hp_boost_elec_kwh"],
    )
    assert _is_close(
        air["q_it_heat_kwh"],
        air["q_waste_captured_kwh"] + air["q_waste_rejected_kwh"],
    )
    assert air["thermal_reconciled"] is True
    assert air["electrical_reconciled"] is True
    assert _is_close(air["erf"], air["q_reused_dh_kwh"] / air["e_total_kwh"])
    assert air["pue"] > air["pue_excluding_hp"] >= 1.0
    # Liquid has higher capture fraction and lower WUE than air
    assert liquid["q_waste_captured_kwh"] > air["q_waste_captured_kwh"]
    assert liquid["wue_l_per_kwh"] < air["wue_l_per_kwh"]


def test_hp_cop_override_and_dh_demand_ceiling_first_law() -> None:
    """Verify explicit hp_cop_override and dh_demand_kw cap preserve First-Law balance."""
    res = compute_datacenter_kpis(
        {
            "it_load_kw": [400.0, 400.0, 400.0, 400.0],
            "ambient_temp_c": [20.0, 20.0, 20.0, 20.0],
            "cooling_type": "air",
            "t_capture_c": 35.0,
            "t_dh_supply_c": 70.0,
            "hp_cop_override": 3.5,
            "dh_demand_kw": [100.0, 100.0, 50.0, 0.0],
            "water_intensity_l_per_kwh_rejected": 0.0,  # dry cooler
        }
    )

    assert res["hp_boost_active"] is True
    assert res["hp_cop"] == 3.5
    assert _is_close(res["q_reused_dh_kwh"], 250.0)
    assert _is_close(res["q_hp_boost_elec_kwh"], 250.0 / 3.5)
    assert _is_close(res["q_waste_captured_kwh"], 250.0 - 250.0 / 3.5)
    assert _is_close(
        res["q_it_heat_kwh"],
        res["q_waste_captured_kwh"] + res["q_waste_rejected_kwh"],
    )
    assert res["thermal_reconciled"] is True
    assert res["wue_l_per_kwh"] == 0.0


# ---------------------------------------------------------------------------
# 2. Deferrable Compute Workload Shifting
# ---------------------------------------------------------------------------
def test_deferrable_workload_shifts_to_cheapest_pue_and_price_windows() -> None:
    """Verify deferrable jobs shift to lowest effective marginal cost & honor SLAs."""
    horizon = 24
    # Expensive hot daytime (hours 8..17), cheap cool night (hours 0..7, 18..23)
    prices = [0.06 if (h < 8 or h >= 18) else 0.32 for h in range(horizon)]
    temps = [6.0 if (h < 8 or h >= 18) else 30.0 for h in range(horizon)]
    base_it = [100.0] * horizon

    workloads = [
        {
            "job_id": "ai-train-1",
            "release_step": 6,
            "deadline_step": 22,
            "energy_kwh": 200.0,
            "p_max_kw": 50.0,
        },
        {
            "job_id": "zero-job",
            "release_step": 0,
            "deadline_step": 4,
            "energy_kwh": 0.0,
            "p_max_kw": 0.0,
        },
    ]

    flex = simulate_datacenter_flexibility(
        {
            "base_it_kw": base_it,
            "ambient_temp_c": temps,
            "electricity_price_eur_per_kwh": prices,
            "deferrable_workloads": workloads,
            "p_it_max_kw": 200.0,
            "workload_mode": "flexible",
            "enable_waste_heat_recovery": False,
        }
    )
    asap = simulate_datacenter_flexibility(
        {
            "base_it_kw": base_it,
            "ambient_temp_c": temps,
            "electricity_price_eur_per_kwh": prices,
            "deferrable_workloads": workloads,
            "p_it_max_kw": 200.0,
            "workload_mode": "asap",
            "enable_waste_heat_recovery": False,
        }
    )

    assert flex["all_slas_met"] is True
    assert flex["deferrable_energy_reconciled"] is True
    assert asap["all_slas_met"] is True
    assert asap["deferrable_energy_reconciled"] is True

    # Flexible job should run exclusively in cheap cool hours {6, 7, 18, 19, 20, 21}
    sched = flex["job_schedules"]["ai-train-1"]
    assert sched["sla_met"] is True
    for step, kw in sched["active_steps"]:
        assert 6 <= step < 22
        assert step in {6, 7, 18, 19, 20, 21}
        assert kw <= 50.0 + 1e-12

    # Flexible achieves strictly lower electricity cost AND lower PUE than ASAP
    assert flex["electricity_cost_eur"] < asap["electricity_cost_eur"]
    assert flex["pue"] < asap["pue"]


def test_deferrable_workload_prefers_surplus_onsite_pv() -> None:
    """Verify flexible scheduling prioritizes zero-cost surplus onsite PV slots."""
    horizon = 6
    prices = [0.20] * horizon
    temps = [15.0] * horizon
    base_it = [50.0] * horizon
    # Huge PV surplus at steps 2 and 3
    renewable_kw = [0.0, 0.0, 300.0, 300.0, 0.0, 0.0]

    res = simulate_datacenter_flexibility(
        {
            "base_it_kw": base_it,
            "ambient_temp_c": temps,
            "electricity_price_eur_per_kwh": prices,
            "renewable_kw": renewable_kw,
            "deferrable_workloads": [
                {
                    "job_id": "pv-batch",
                    "release_step": 0,
                    "deadline_step": 6,
                    "energy_kwh": 100.0,
                    "p_max_kw": 60.0,
                }
            ],
            "enable_waste_heat_recovery": False,
        }
    )

    active_steps = {s for s, _ in res["job_schedules"]["pv-batch"]["active_steps"]}
    assert active_steps == {2, 3}
    assert res["all_slas_met"] is True
    assert res["deferrable_energy_reconciled"] is True


def test_deferrable_workload_bfs_augmenting_path_reallocation() -> None:
    """Verify BFS augmenting path resolves multi-job rack ceiling contention."""
    # Rack headroom is 100 kW at every step (p_it_max=150, base=50).
    # Prices make steps 1 and 2 cheap so greedy packs job-1 into step 1, job-2 into
    # step 2, and job-4 into step 3, leaving job-3 [1, 4) with zero free headroom
    # until BFS augments job-3 -> step 1 -> job-1 -> step 0.
    prices = [0.30, 0.05, 0.05, 0.30]
    res = simulate_datacenter_flexibility(
        {
            "base_it_kw": [50.0, 50.0, 50.0, 50.0],
            "ambient_temp_c": [15.0, 15.0, 15.0, 15.0],
            "electricity_price_eur_per_kwh": prices,
            "p_it_max_kw": 150.0,
            "deferrable_workloads": [
                {
                    "job_id": "job-4",
                    "release_step": 3,
                    "deadline_step": 4,
                    "energy_kwh": 100.0,
                    "p_max_kw": 100.0,
                },
                {
                    "job_id": "job-1",
                    "release_step": 0,
                    "deadline_step": 2,
                    "energy_kwh": 100.0,
                    "p_max_kw": 100.0,
                },
                {
                    "job_id": "job-2",
                    "release_step": 1,
                    "deadline_step": 3,
                    "energy_kwh": 100.0,
                    "p_max_kw": 100.0,
                },
                {
                    "job_id": "job-3",
                    "release_step": 1,
                    "deadline_step": 4,
                    "energy_kwh": 100.0,
                    "p_max_kw": 100.0,
                },
            ],
            "enable_waste_heat_recovery": False,
        }
    )

    assert res["all_slas_met"] is True
    assert res["deferrable_energy_reconciled"] is True
    assert _is_close(res["deferrable_scheduled_kwh"], 400.0)
    assert all(p <= 150.0 + 1e-12 for p in res["p_it_total_kw_series"])


def test_deferrable_workload_aggregate_ceiling_infeasible_raises() -> None:
    """Verify aggregate IT rack ceiling infeasibility raises ValueError."""
    with pytest.raises(ValueError, match="rack ceiling"):
        simulate_datacenter_flexibility(
            {
                "base_it_kw": [80.0, 80.0],
                "ambient_temp_c": [15.0, 15.0],
                "electricity_price_eur_per_kwh": [0.10, 0.10],
                "p_it_max_kw": 100.0,  # only 40 kWh total headroom
                "deferrable_workloads": [
                    {
                        "job_id": "j1",
                        "release_step": 0,
                        "deadline_step": 2,
                        "energy_kwh": 30.0,
                        "p_max_kw": 20.0,
                    },
                    {
                        "job_id": "j2",
                        "release_step": 0,
                        "deadline_step": 2,
                        "energy_kwh": 30.0,
                        "p_max_kw": 20.0,
                    },
                ],
            }
        )


# ---------------------------------------------------------------------------
# 3. N+1 UPS Battery Autonomy Reserve, Peak Shaving & Arbitrage
# ---------------------------------------------------------------------------
def test_ups_autonomy_reserve_invariance_and_arbitrage() -> None:
    """Verify N+1 UPS arbitrage never breaches autonomy reserve and conserves energy."""
    horizon = 24
    # Low overnight price, steep evening price -> profitable arbitrage
    prices = [0.05] * 8 + [0.15] * 8 + [0.40] * 8
    base_it = [200.0] * horizon
    temps = [15.0] * horizon

    # Autonomy requirement: 200 kW * (30/60) / 0.95 = 105.263... kWh
    # soc_min = 0.10 * 500 = 50 kWh -> soc_reserve_min = 155.263... kWh
    res = simulate_datacenter_flexibility(
        {
            "base_it_kw": base_it,
            "ambient_temp_c": temps,
            "electricity_price_eur_per_kwh": prices,
            "enable_waste_heat_recovery": False,
            "ups": {
                "capacity_kwh": 500.0,
                "p_charge_max_kw": 150.0,
                "p_discharge_max_kw": 150.0,
                "eta_charge": 0.95,
                "eta_discharge": 0.95,
                "soc_min_fraction": 0.10,
                "soc_max_fraction": 0.95,
                "soc_initial_kwh": 250.0,
                "autonomy_minutes": 30.0,
            },
        }
    )

    expected_autonomy = 200.0 * (30.0 / 60.0) / 0.95
    expected_reserve = 50.0 + expected_autonomy

    assert res["ups_enabled"] is True
    assert _is_close(res["autonomy_energy_kwh"], expected_autonomy)
    assert _is_close(res["soc_reserve_min_kwh"], expected_reserve)
    assert res["autonomy_reserve_respected"] is True
    assert res["energy_reconciled"] is True
    assert res["e_ups_charged_kwh"] > 0.0
    assert res["e_ups_discharged_kwh"] > 0.0
    assert all(s >= expected_reserve - 1e-12 for s in res["soc_kwh_series"])
    assert all(s <= 475.0 + 1e-12 for s in res["soc_kwh_series"])
    # No simultaneous charge and discharge
    for chg, dis in zip(
        res["p_ups_charge_kw_series"], res["p_ups_discharge_kw_series"], strict=True
    ):
        assert chg == 0.0 or dis == 0.0
    # Cyclic neutrality preserves initial SoC
    assert _is_close(res["soc_final_kwh"], res["soc_initial_kwh"], scale=500.0)


def test_ups_peak_shaving_under_demand_charge_and_explicit_target() -> None:
    """Verify UPS shaves grid peak under demand charge and explicit target."""
    horizon = 24
    # Sharp 2-hour load spike at hours 14-15, flat prices so only peak shaving drives UPS
    base_it = [100.0] * 14 + [300.0, 300.0] + [100.0] * 8
    prices = [0.15] * horizon
    temps = [18.0] * horizon

    no_ups = simulate_datacenter_flexibility(
        {
            "base_it_kw": base_it,
            "ambient_temp_c": temps,
            "electricity_price_eur_per_kwh": prices,
            "demand_charge_eur_per_kw": 25.0,
            "enable_waste_heat_recovery": False,
        }
    )
    with_demand_charge = simulate_datacenter_flexibility(
        {
            "base_it_kw": base_it,
            "ambient_temp_c": temps,
            "electricity_price_eur_per_kwh": prices,
            "demand_charge_eur_per_kw": 25.0,
            "enable_waste_heat_recovery": False,
            "ups": {
                "capacity_kwh": 1000.0,
                "p_charge_max_kw": 150.0,
                "p_discharge_max_kw": 150.0,
                "autonomy_minutes": 15.0,
                "soc_initial_kwh": 500.0,
            },
        }
    )
    with_explicit_target = simulate_datacenter_flexibility(
        {
            "base_it_kw": base_it,
            "ambient_temp_c": temps,
            "electricity_price_eur_per_kwh": prices,
            "demand_charge_eur_per_kw": 0.0,
            "enable_waste_heat_recovery": False,
            "ups": {
                "capacity_kwh": 1000.0,
                "p_charge_max_kw": 150.0,
                "p_discharge_max_kw": 150.0,
                "autonomy_minutes": 15.0,
                "soc_initial_kwh": 500.0,
                "peak_shaving_target_kw": 300.0,
            },
        }
    )

    assert with_demand_charge["autonomy_reserve_respected"] is True
    assert with_demand_charge["energy_reconciled"] is True
    assert with_demand_charge["peak_grid_import_kw"] < no_ups["peak_grid_import_kw"]
    assert (
        with_demand_charge["total_operating_cost_eur"]
        < no_ups["total_operating_cost_eur"]
    )

    assert with_explicit_target["autonomy_reserve_respected"] is True
    assert with_explicit_target["energy_reconciled"] is True
    assert with_explicit_target["peak_grid_import_kw"] <= 300.0 + 1e-6


def test_ups_reverse_discharge_then_recharge_and_pv_charging() -> None:
    """Verify UPS can discharge early peak then recharge during midday PV surplus."""
    horizon = 6
    base_it = [200.0] * horizon
    temps = [15.0] * horizon
    # Expensive early step 0, sunny PV surplus at step 3
    prices = [0.40, 0.10, 0.10, 0.10, 0.10, 0.10]
    renewable_kw = [0.0, 0.0, 0.0, 600.0, 0.0, 0.0]

    res = simulate_datacenter_flexibility(
        {
            "base_it_kw": base_it,
            "ambient_temp_c": temps,
            "electricity_price_eur_per_kwh": prices,
            "renewable_kw": renewable_kw,
            "enable_waste_heat_recovery": False,
            "ups": {
                "capacity_kwh": 600.0,
                "p_charge_max_kw": 200.0,
                "p_discharge_max_kw": 200.0,
                "autonomy_minutes": 15.0,
                "soc_initial_fraction": 0.70,
                "cycle_degradation_eur_per_kwh": 0.02,
            },
        }
    )

    assert res["autonomy_reserve_respected"] is True
    assert res["energy_reconciled"] is True
    assert res["p_ups_discharge_kw_series"][0] > 0.0
    assert res["p_ups_charge_kw_series"][3] > 0.0
    assert _is_close(res["soc_final_kwh"], res["soc_initial_kwh"], scale=600.0)


def test_ups_forward_pv_charging_and_unachievable_peak_target() -> None:
    """Verify forward PV charging (i < j) and partial peak shave when target is tight."""
    horizon = 6
    base_it = [150.0, 150.0, 150.0, 350.0, 350.0, 150.0]
    temps = [15.0] * horizon
    prices = [0.10, 0.10, 0.10, 0.35, 0.35, 0.01]
    renewable_kw = [500.0, 0.0, 0.0, 0.0, 0.0, 0.0]

    res = simulate_datacenter_flexibility(
        {
            "base_it_kw": base_it,
            "ambient_temp_c": temps,
            "electricity_price_eur_per_kwh": prices,
            "renewable_kw": renewable_kw,
            "enable_waste_heat_recovery": False,
            "ups": {
                "capacity_kwh": 400.0,
                "p_charge_max_kw": 120.0,
                "p_discharge_max_kw": 100.0,
                "autonomy_minutes": 15.0,
                "soc_initial_kwh": 200.0,
                "peak_shaving_target_kw": 200.0,  # tighter than 100 kW discharge cap
                "cycle_degradation_eur_per_kwh": 0.02,
            },
        }
    )
    assert res["autonomy_reserve_respected"] is True
    assert res["energy_reconciled"] is True
    assert res["p_ups_charge_kw_series"][0] > 0.0
    assert res["p_ups_discharge_kw_series"][3] > 0.0


def test_ups_negative_electricity_prices_and_disabled_modes() -> None:
    """Verify negative price arbitrage, zero flex band, and disabled UPS paths."""
    base_params: dict[str, Any] = {
        "base_it_kw": [100.0, 100.0, 100.0, 100.0],
        "ambient_temp_c": [12.0, 12.0, 12.0, 12.0],
        "electricity_price_eur_per_kwh": [-0.10, 0.25, -0.05, 0.30],
        "enable_waste_heat_recovery": False,
    }
    neg_res = simulate_datacenter_flexibility(
        {
            **base_params,
            "ups": {
                "capacity_kwh": 400.0,
                "p_charge_max_kw": 100.0,
                "p_discharge_max_kw": 100.0,
                "autonomy_minutes": 15.0,
            },
        }
    )
    assert neg_res["autonomy_reserve_respected"] is True
    assert neg_res["energy_reconciled"] is True
    assert neg_res["p_ups_charge_kw_series"][0] > 0.0
    assert neg_res["p_ups_discharge_kw_series"][3] > 0.0

    # Zero flexible band (autonomy fills entire usable SoC window) -> no cycling
    tight_ups = simulate_datacenter_flexibility(
        {
            **base_params,
            "ups": {
                "capacity_kwh": 100.0,
                "soc_min_kwh": 0.0,
                "soc_max_kwh": 100.0,
                "soc_initial_kwh": 100.0,
                "eta_discharge": 1.0,
                "autonomy_minutes": 60.0,  # 100 kW * 1h / 1.0 = 100 kWh == soc_max
            },
        }
    )
    assert tight_ups["autonomy_reserve_respected"] is True
    assert tight_ups["e_ups_charged_kwh"] == 0.0
    assert tight_ups["e_ups_discharged_kwh"] == 0.0

    # Explicitly disabled UPS
    disabled_ups = simulate_datacenter_flexibility(
        {**base_params, "ups": {"enabled": False}}
    )
    assert disabled_ups["ups_enabled"] is False
    assert disabled_ups["energy_reconciled"] is True


def test_ups_insufficient_capacity_and_low_initial_soc_rejected() -> None:
    """Verify UPS raises ValueError when autonomy cannot be met or initial SoC is low."""
    base_params: dict[str, Any] = {
        "base_it_kw": [400.0, 400.0],
        "ambient_temp_c": [20.0, 20.0],
        "electricity_price_eur_per_kwh": [0.10, 0.20],
    }

    # Autonomy requires 400 * (30/60) / 0.95 = 210.53 kWh, usable capacity = 170 kWh
    with pytest.raises(ValueError, match="Insufficient UPS capacity"):
        simulate_datacenter_flexibility(
            {
                **base_params,
                "ups": {
                    "capacity_kwh": 200.0,
                    "autonomy_minutes": 30.0,
                },
            }
        )

    # Usable capacity is sufficient (1000 kWh), but initial SoC is below reserve floor
    with pytest.raises(ValueError, match="Initial UPS SoC"):
        simulate_datacenter_flexibility(
            {
                **base_params,
                "ups": {
                    "capacity_kwh": 1000.0,
                    "autonomy_minutes": 30.0,
                    "soc_initial_kwh": 150.0,  # floor 100 + 210.53 = 310.53 kWh
                },
            }
        )

    # Initial SoC above soc_max_kwh
    with pytest.raises(ValueError, match="exceeds maximum"):
        simulate_datacenter_flexibility(
            {
                **base_params,
                "ups": {
                    "capacity_kwh": 1000.0,
                    "soc_max_kwh": 900.0,
                    "soc_initial_kwh": 950.0,
                    "autonomy_minutes": 15.0,
                },
            }
        )


# ---------------------------------------------------------------------------
# 4. Baseline vs Flexible Comparative Evaluation (24h, 8,760h, 35,040-step)
# ---------------------------------------------------------------------------
def test_evaluate_datacenter_flexibility_24h_savings_and_kpis() -> None:
    """Verify flexible operation beats baseline on cost, peak, CO2, WUE, and ERF."""
    horizon = 24
    # Daytime peak load, hot afternoon, expensive/dirty evening, cool clean night
    base_it = [200.0 + (150.0 if 14 <= h <= 18 else 0.0) for h in range(horizon)]
    temps = [8.0 + 18.0 * math.sin(math.pi * h / 24.0) for h in range(horizon)]
    prices = [
        0.07 if h < 7 else (0.34 if 15 <= h <= 20 else 0.16) for h in range(horizon)
    ]
    grid_ef = [
        0.18 if h < 7 else (0.48 if 15 <= h <= 20 else 0.30) for h in range(horizon)
    ]
    renewable_kw = [
        max(0.0, 220.0 * math.sin(math.pi * (h - 6) / 12.0)) if 6 <= h <= 18 else 0.0
        for h in range(horizon)
    ]

    result = evaluate_datacenter_flexibility(
        {
            "base_it_kw": base_it,
            "ambient_temp_c": temps,
            "electricity_price_eur_per_kwh": prices,
            "grid_emission_factor_kg_per_kwh": grid_ef,
            "renewable_kw": renewable_kw,
            "cooling_type": "liquid",
            "t_dh_supply_c": 58.0,  # direct exchange with 60 C liquid capture
            "carbon_price_eur_per_kg": 0.08,
            "demand_charge_eur_per_kw": 15.0,
            "heat_price_eur_per_kwh": 0.04,
            "p_it_max_kw": 550.0,
            "deferrable_workloads": [
                {
                    "job_id": "llm-pretrain",
                    "release_step": 14,
                    "deadline_step": 24,
                    "energy_kwh": 400.0,
                    "p_max_kw": 150.0,
                },
                {
                    "job_id": "etl-batch",
                    "release_step": 0,
                    "deadline_step": 18,
                    "energy_kwh": 300.0,
                    "p_max_kw": 100.0,
                },
            ],
            "ups": {
                "capacity_kwh": 1200.0,
                "p_charge_max_kw": 250.0,
                "p_discharge_max_kw": 250.0,
                "autonomy_minutes": 15.0,
                "soc_initial_kwh": 600.0,
            },
        }
    )

    assert result["all_reconciled"] is True
    assert result["cost_savings_eur"] > 0.0
    assert result["waste_heat_revenue_eur"] > 0.0
    assert _is_close(
        result["net_flexibility_value_eur"],
        result["cost_savings_eur"] + result["waste_heat_revenue_eur"],
    )
    assert result["peak_reduction_kw"] > 0.0
    assert result["peak_reduction_pct"] > 0.0
    assert result["co2_reduction_kg"] > 0.0
    assert result["co2_reduction_pct"] > 0.0
    assert result["water_reduction_liters"] > 0.0

    deltas = result["kpi_deltas"]
    assert deltas["erf_delta"] > 0.0
    assert deltas["cue_delta_kg_per_kwh"] < 0.0
    assert deltas["wue_delta_l_per_kwh"] < 0.0
    assert result["flexible"]["pue"] >= 1.0
    assert result["baseline"]["pue"] >= 1.0


def test_full_year_8760h_exact_conservation_and_autonomy() -> None:
    """Verify exact thermal, electrical, workload & UPS conservation over 8,760h."""
    horizon = 8760
    base_it = [
        300.0 + 80.0 * math.sin(2.0 * math.pi * (t % 24) / 24.0) for t in range(horizon)
    ]
    temps = [
        12.0
        + 10.0 * math.sin(2.0 * math.pi * t / horizon)
        + 5.0 * math.sin(2.0 * math.pi * (t % 24) / 24.0)
        for t in range(horizon)
    ]
    prices = [
        0.14 + 0.10 * math.sin(2.0 * math.pi * ((t % 24) - 6) / 24.0)
        for t in range(horizon)
    ]
    grid_ef = [
        0.30 + 0.12 * math.cos(2.0 * math.pi * (t % 24) / 24.0) for t in range(horizon)
    ]

    # 365 daily deferrable batch jobs
    jobs = [
        {
            "job_id": f"daily-{day}",
            "release_step": day * 24 + 8,
            "deadline_step": (day + 1) * 24,
            "energy_kwh": 240.0,
            "p_max_kw": 80.0,
        }
        for day in range(365)
    ]

    result = evaluate_datacenter_flexibility(
        {
            "base_it_kw": base_it,
            "ambient_temp_c": temps,
            "electricity_price_eur_per_kwh": prices,
            "grid_emission_factor_kg_per_kwh": grid_ef,
            "dt_hours": 1.0,
            "cooling_type": "air",
            "t_dh_supply_c": 65.0,  # HP boost active on air capture (35 C -> 65 C)
            "heat_price_eur_per_kwh": 0.06,
            "demand_charge_eur_per_kw": 40.0,
            "deferrable_workloads": jobs,
            "ups": {
                "capacity_kwh": 1500.0,
                "p_charge_max_kw": 250.0,
                "p_discharge_max_kw": 250.0,
                "autonomy_minutes": 15.0,
                "soc_initial_kwh": 750.0,
            },
        }
    )

    assert result["all_reconciled"] is True
    flex = result["flexible"]
    assert flex["deferrable_energy_reconciled"] is True
    assert flex["all_slas_met"] is True
    assert flex["autonomy_reserve_respected"] is True
    assert flex["energy_reconciled"] is True
    assert flex["thermal_reconciled"] is True
    assert flex["electrical_reconciled"] is True
    assert _is_close(flex["deferrable_scheduled_kwh"], 365.0 * 240.0)
    assert len(flex["soc_kwh_series"]) == horizon + 1
    assert flex["soc_min_observed_kwh"] >= flex["soc_reserve_min_kwh"] - 1e-12
    assert result["net_flexibility_value_eur"] > 0.0
    assert result["peak_reduction_kw"] > 0.0


def test_full_year_35040_quarter_hour_exact_conservation() -> None:
    """Verify exact conservation and N+1 reserve invariance over 35,040 15-min steps."""
    horizon = 35040
    base_it = [
        250.0 + 60.0 * (1.0 if 32 <= (t % 96) <= 76 else 0.0) for t in range(horizon)
    ]
    temps = [
        10.0 + 12.0 * math.sin(2.0 * math.pi * t / horizon) for t in range(horizon)
    ]
    prices = [
        0.06 if (t % 96) < 28 else (0.28 if 60 <= (t % 96) < 84 else 0.14)
        for t in range(horizon)
    ]

    # 365 daily 15-min deferrable training jobs
    jobs = [
        {
            "job_id": f"q15-job-{day}",
            "release_step": day * 96 + 20,
            "deadline_step": (day + 1) * 96,
            "energy_kwh": 120.0,
            "p_max_kw": 80.0,
        }
        for day in range(365)
    ]

    result = evaluate_datacenter_flexibility(
        {
            "base_it_kw": base_it,
            "ambient_temp_c": temps,
            "electricity_price_eur_per_kwh": prices,
            "dt_hours": 0.25,
            "cooling_type": "liquid",
            "t_dh_supply_c": 55.0,
            "heat_price_eur_per_kwh": 0.045,
            "demand_charge_eur_per_kw": 30.0,
            "deferrable_workloads": jobs,
            "ups": {
                "capacity_kwh": 1000.0,
                "p_charge_max_kw": 200.0,
                "p_discharge_max_kw": 200.0,
                "autonomy_minutes": 15.0,
                "soc_initial_kwh": 500.0,
            },
        }
    )

    assert result["all_reconciled"] is True
    flex = result["flexible"]
    assert len(flex["soc_kwh_series"]) == horizon + 1
    assert flex["soc_min_observed_kwh"] >= flex["soc_reserve_min_kwh"] - 1e-12
    assert _is_close(flex["deferrable_scheduled_kwh"], 365.0 * 120.0)
    assert flex["pue"] >= 1.0
    assert result["cost_savings_eur"] > 0.0
    assert result["waste_heat_revenue_eur"] > 0.0
    assert result["net_flexibility_value_eur"] > 0.0


# ---------------------------------------------------------------------------
# 5. Adversarial Input Boundary Validation
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "bad_val",
    [float("nan"), float("inf"), float("-inf"), True, False, "10.0"],
)
def test_validation_rejects_nan_inf_bool_and_non_numeric(bad_val: Any) -> None:
    """Reject NaN, Inf, -Inf, bool, and strings in scalar and sequence inputs."""
    with pytest.raises(ValueError):
        compute_datacenter_kpis(
            {"it_load_kw": [bad_val, 100.0], "ambient_temp_c": [15.0, 15.0]}
        )

    with pytest.raises(ValueError):
        compute_datacenter_kpis(
            {
                "it_load_kw": [100.0],
                "ambient_temp_c": [15.0],
                "dt_hours": bad_val,
            }
        )

    with pytest.raises(ValueError):
        compute_datacenter_kpis(
            {
                "it_load_kw": [100.0],
                "ambient_temp_c": [15.0],
                "grid_emission_factor_kg_per_kwh": bad_val,
            }
        )


def test_validation_kpi_and_thermal_boundaries() -> None:
    """Reject invalid dicts, missing keys, lengths, temperatures, COPs, efficiencies."""
    with pytest.raises(ValueError, match="dict"):
        compute_datacenter_kpis("not-a-dict")  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="it_load_kw"):
        compute_datacenter_kpis({"ambient_temp_c": [15.0]})

    with pytest.raises(ValueError, match="ambient_temp_c"):
        compute_datacenter_kpis({"it_load_kw": [100.0]})

    with pytest.raises(ValueError, match="empty"):
        compute_datacenter_kpis({"it_load_kw": [], "ambient_temp_c": []})

    with pytest.raises(ValueError, match="sequence"):
        compute_datacenter_kpis({"it_load_kw": "100", "ambient_temp_c": [15.0]})

    with pytest.raises(ValueError, match="length"):
        compute_datacenter_kpis(
            {"it_load_kw": [100.0, 100.0], "ambient_temp_c": [15.0]}
        )

    with pytest.raises(ValueError, match="strictly positive"):
        compute_datacenter_kpis(
            {"it_load_kw": [0.0, 0.0], "ambient_temp_c": [15.0, 15.0]}
        )

    with pytest.raises(ValueError, match="cooling_type"):
        compute_datacenter_kpis(
            {
                "it_load_kw": [100.0],
                "ambient_temp_c": [15.0],
                "cooling_type": "immersion_unknown",
            }
        )

    with pytest.raises(ValueError, match="t_free_cooling_c"):
        compute_datacenter_kpis(
            {
                "it_load_kw": [100.0],
                "ambient_temp_c": [15.0],
                "t_free_cooling_c": 25.0,
                "t_mechanical_c": 20.0,
            }
        )

    with pytest.raises(ValueError, match="cop_free_cooling"):
        compute_datacenter_kpis(
            {
                "it_load_kw": [100.0],
                "ambient_temp_c": [15.0],
                "cop_free_cooling": 3.0,
                "cop_mechanical": 5.0,
            }
        )

    with pytest.raises(ValueError, match="cop_min"):
        compute_datacenter_kpis(
            {
                "it_load_kw": [100.0],
                "ambient_temp_c": [15.0],
                "cop_mechanical": 4.0,
                "cop_min": 5.0,
            }
        )

    with pytest.raises(ValueError, match="eta_ups_path"):
        compute_datacenter_kpis(
            {
                "it_load_kw": [100.0],
                "ambient_temp_c": [15.0],
                "eta_ups_path": 1.05,
            }
        )

    with pytest.raises(ValueError, match="ambient_temp_c"):
        compute_datacenter_kpis({"it_load_kw": [100.0], "ambient_temp_c": [-273.15]})

    with pytest.raises(ValueError, match="hp_cop_override"):
        compute_datacenter_kpis(
            {
                "it_load_kw": [100.0],
                "ambient_temp_c": [15.0],
                "hp_cop_override": 1.0,
            }
        )

    with pytest.raises(ValueError, match="enable_waste_heat_recovery"):
        compute_datacenter_kpis(
            {
                "it_load_kw": [100.0],
                "ambient_temp_c": [15.0],
                "enable_waste_heat_recovery": "yes",
            }
        )

    with pytest.raises(ValueError, match="exceeds facility load"):
        compute_datacenter_kpis(
            {
                "it_load_kw": [100.0],
                "ambient_temp_c": [15.0],
                "ups_discharge_kw": [500.0],
            }
        )


def test_validation_simulation_workloads_and_ups_boundaries() -> None:
    """Reject malformed workloads, duplicate job_ids, impossible SLAs, and bad UPS."""
    valid_base: dict[str, Any] = {
        "base_it_kw": [100.0, 100.0, 100.0, 100.0],
        "ambient_temp_c": [15.0, 15.0, 15.0, 15.0],
        "electricity_price_eur_per_kwh": [0.10, 0.20, 0.15, 0.10],
    }

    with pytest.raises(ValueError, match="base_it_kw"):
        simulate_datacenter_flexibility(
            {"ambient_temp_c": [15.0], "electricity_price_eur_per_kwh": [0.1]}
        )

    with pytest.raises(ValueError, match="ambient_temp_c"):
        simulate_datacenter_flexibility(
            {"base_it_kw": [100.0], "electricity_price_eur_per_kwh": [0.1]}
        )

    with pytest.raises(ValueError, match="electricity_price_eur_per_kwh"):
        simulate_datacenter_flexibility(
            {"base_it_kw": [100.0], "ambient_temp_c": [15.0]}
        )

    with pytest.raises(ValueError, match="workload_mode"):
        simulate_datacenter_flexibility({**valid_base, "workload_mode": "random"})

    with pytest.raises(ValueError, match="p_it_max_kw"):
        simulate_datacenter_flexibility({**valid_base, "p_it_max_kw": 50.0})

    with pytest.raises(ValueError, match="strictly positive"):
        simulate_datacenter_flexibility(
            {
                "base_it_kw": [0.0, 0.0],
                "ambient_temp_c": [15.0, 15.0],
                "electricity_price_eur_per_kwh": [0.1, 0.1],
            }
        )

    with pytest.raises(ValueError, match="sequence"):
        simulate_datacenter_flexibility(
            {**valid_base, "deferrable_workloads": {"job_id": "a"}}
        )

    with pytest.raises(ValueError, match="non-empty string"):
        simulate_datacenter_flexibility(
            {
                **valid_base,
                "deferrable_workloads": [
                    {
                        "job_id": "   ",
                        "release_step": 0,
                        "deadline_step": 2,
                        "energy_kwh": 10.0,
                        "p_max_kw": 10.0,
                    }
                ],
            }
        )

    with pytest.raises(ValueError, match="Duplicate"):
        simulate_datacenter_flexibility(
            {
                **valid_base,
                "deferrable_workloads": [
                    {
                        "job_id": "dup",
                        "release_step": 0,
                        "deadline_step": 2,
                        "energy_kwh": 10.0,
                        "p_max_kw": 10.0,
                    },
                    {
                        "job_id": "dup",
                        "release_step": 2,
                        "deadline_step": 4,
                        "energy_kwh": 10.0,
                        "p_max_kw": 10.0,
                    },
                ],
            }
        )

    with pytest.raises(ValueError, match="release_step"):
        simulate_datacenter_flexibility(
            {
                **valid_base,
                "deferrable_workloads": [
                    {"job_id": "missing-steps", "energy_kwh": 10.0, "p_max_kw": 10.0}
                ],
            }
        )

    with pytest.raises(ValueError, match="energy_kwh"):
        simulate_datacenter_flexibility(
            {
                **valid_base,
                "deferrable_workloads": [
                    {"job_id": "missing-energy", "release_step": 0, "deadline_step": 2}
                ],
            }
        )

    with pytest.raises(ValueError, match="int"):
        simulate_datacenter_flexibility(
            {
                **valid_base,
                "deferrable_workloads": [
                    {
                        "job_id": "bool-step",
                        "release_step": False,
                        "deadline_step": 2,
                        "energy_kwh": 10.0,
                        "p_max_kw": 10.0,
                    }
                ],
            }
        )

    with pytest.raises(ValueError, match="deadline_step"):
        simulate_datacenter_flexibility(
            {
                **valid_base,
                "deferrable_workloads": [
                    {
                        "job_id": "inverted",
                        "release_step": 2,
                        "deadline_step": 2,
                        "energy_kwh": 10.0,
                        "p_max_kw": 10.0,
                    }
                ],
            }
        )

    with pytest.raises(ValueError, match="infeasible"):
        simulate_datacenter_flexibility(
            {
                **valid_base,
                "deferrable_workloads": [
                    {
                        "job_id": "too-big",
                        "release_step": 0,
                        "deadline_step": 2,
                        "energy_kwh": 500.0,
                        "p_max_kw": 100.0,
                    }
                ],
            }
        )

    with pytest.raises(ValueError, match="capacity_kwh"):
        simulate_datacenter_flexibility({**valid_base, "ups": {"autonomy_minutes": 10}})

    with pytest.raises(ValueError, match="soc_max_kwh"):
        simulate_datacenter_flexibility(
            {
                **valid_base,
                "ups": {
                    "capacity_kwh": 500.0,
                    "soc_min_fraction": 0.6,
                    "soc_max_fraction": 0.5,
                },
            }
        )


# ---------------------------------------------------------------------------
# 6. Regression Tests for Verifier Findings (Scale, Neg+PV, PV Headroom, Tiny dT)
# ---------------------------------------------------------------------------
def test_large_scale_ups_100mwh_and_1gwh_autonomy_reconciled() -> None:
    """Verify >= 100 MWh and 1,000 MWh UPS preserve reserve & reconciliation at scale."""
    # 100 MWh UPS over 8,760h hourly steps
    horizon_8760 = 8760
    res_8760 = evaluate_datacenter_flexibility(
        {
            "base_it_kw": [10_000.0] * horizon_8760,
            "ambient_temp_c": [14.0] * horizon_8760,
            "electricity_price_eur_per_kwh": [
                0.05 if (t % 24) < 8 else (0.30 if (t % 24) >= 16 else 0.15)
                for t in range(horizon_8760)
            ],
            "dt_hours": 1.0,
            "enable_waste_heat_recovery": False,
            "ups": {
                "capacity_kwh": 100_000.0,
                "p_charge_max_kw": 25_000.0,
                "p_discharge_max_kw": 25_000.0,
                "autonomy_minutes": 15.0,
            },
        }
    )
    assert res_8760["all_reconciled"] is True
    assert res_8760["flexible"]["autonomy_reserve_respected"] is True
    assert res_8760["flexible"]["energy_reconciled"] is True
    assert res_8760["flexible"]["e_ups_charged_kwh"] > 0.0

    # 100 MWh UPS over 35,040 15-min steps
    horizon_35040 = 35040
    res_35040 = evaluate_datacenter_flexibility(
        {
            "base_it_kw": [10_000.0] * horizon_35040,
            "ambient_temp_c": [14.0] * horizon_35040,
            "electricity_price_eur_per_kwh": [
                0.05 if (t % 96) < 32 else (0.30 if (t % 96) >= 64 else 0.15)
                for t in range(horizon_35040)
            ],
            "dt_hours": 0.25,
            "enable_waste_heat_recovery": False,
            "ups": {
                "capacity_kwh": 100_000.0,
                "p_charge_max_kw": 25_000.0,
                "p_discharge_max_kw": 25_000.0,
                "autonomy_minutes": 15.0,
            },
        }
    )
    assert res_35040["all_reconciled"] is True
    assert res_35040["flexible"]["autonomy_reserve_respected"] is True
    assert res_35040["flexible"]["energy_reconciled"] is True

    # 1,000 MWh UPS starting right at soc_reserve_min_kwh
    cap_1gwh = 1_000_000.0
    soc_min = 0.10 * cap_1gwh
    autonomy = 50_000.0 * (15.0 / 60.0) / 0.95
    reserve_floor = soc_min + autonomy
    res_1gwh = simulate_datacenter_flexibility(
        {
            "base_it_kw": [50_000.0] * 24,
            "ambient_temp_c": [15.0] * 24,
            "electricity_price_eur_per_kwh": [0.04] * 8 + [0.15] * 8 + [0.35] * 8,
            "enable_waste_heat_recovery": False,
            "ups": {
                "capacity_kwh": cap_1gwh,
                "p_charge_max_kw": 100_000.0,
                "p_discharge_max_kw": 100_000.0,
                "eta_charge": 0.95,
                "eta_discharge": 0.95,
                "soc_min_fraction": 0.10,
                "soc_max_fraction": 0.95,
                "soc_initial_kwh": reserve_floor,
                "autonomy_minutes": 15.0,
            },
        }
    )
    assert res_1gwh["autonomy_reserve_respected"] is True
    assert res_1gwh["energy_reconciled"] is True
    assert res_1gwh["e_ups_charged_kwh"] > 0.0
    assert res_1gwh["soc_min_observed_kwh"] >= reserve_floor - 1e-6


def test_negative_price_with_behind_the_meter_pv_arbitrage_monotonicity() -> None:
    """Verify flexible scheduling accounts for behind-the-meter PV on negative prices."""
    # Verifier reproduction: step 1 has -0.10 EUR/kWh but 500 kW PV absorbs the 50 kW
    # job at 0 EUR/kWh, whereas step 0 has 0 PV and earns -0.05 EUR/kWh grid import.
    params: dict[str, Any] = {
        "base_it_kw": [50.0, 50.0],
        "ambient_temp_c": [15.0, 15.0],
        "electricity_price_eur_per_kwh": [-0.05, -0.10],
        "renewable_kw": [0.0, 500.0],
        "enable_waste_heat_recovery": False,
        "deferrable_workloads": [
            {
                "job_id": "neg-pv-job",
                "release_step": 0,
                "deadline_step": 2,
                "energy_kwh": 50.0,
                "p_max_kw": 50.0,
            }
        ],
    }
    eval_res = evaluate_datacenter_flexibility(params)
    assert eval_res["all_reconciled"] is True
    assert (
        eval_res["flexible"]["electricity_cost_eur"]
        <= eval_res["baseline"]["electricity_cost_eur"] + 1e-9
    )
    active_steps = {
        s
        for s, _ in eval_res["flexible"]["job_schedules"]["neg-pv-job"]["active_steps"]
    }
    assert active_steps == {0}

    # Case where exhausting small PV headroom into deeper negative price IS optimal
    # vs a later smaller remainder that should switch to non-PV negative step.
    params_mixed: dict[str, Any] = {
        "base_it_kw": [50.0, 50.0, 50.0],
        "ambient_temp_c": [10.0, 10.0, 10.0],
        "electricity_price_eur_per_kwh": [-0.05, -0.20, -0.06],
        # Step 1 base DC load ~57.36 kW; renewable 80 kW leaves ~22.64 kW PV surplus.
        # Placing 100 kW IT (~114.7 kW DC) at step 1 imports ~92 kW at -0.20 EUR/kWh
        # (avg ~ -0.184/kWh_IT), strictly beating step 2 (-0.06) and step 0 (-0.05).
        # The remaining 20 kW job energy goes to step 2 (-0.06), beating step 0 (-0.05).
        "renewable_kw": [0.0, 80.0, 0.0],
        "enable_waste_heat_recovery": False,
        "deferrable_workloads": [
            {
                "job_id": "mixed-neg-pv",
                "release_step": 0,
                "deadline_step": 3,
                "energy_kwh": 120.0,
                "p_max_kw": 100.0,
            }
        ],
    }
    mixed_eval = evaluate_datacenter_flexibility(params_mixed)
    assert mixed_eval["all_reconciled"] is True
    assert (
        mixed_eval["flexible"]["electricity_cost_eur"]
        < mixed_eval["baseline"]["electricity_cost_eur"]
    )
    mixed_alloc = dict(
        mixed_eval["flexible"]["job_schedules"]["mixed-neg-pv"]["active_steps"]
    )
    assert _is_close(mixed_alloc.get(1, 0.0), 100.0)
    assert _is_close(mixed_alloc.get(2, 0.0), 20.0)

    # Window where every slot has negative price + surplus PV (no convex tranches)
    all_neg_pv = evaluate_datacenter_flexibility(
        {
            "base_it_kw": [50.0, 50.0],
            "ambient_temp_c": [12.0, 12.0],
            "electricity_price_eur_per_kwh": [-0.05, -0.15],
            "renewable_kw": [200.0, 70.0],
            "enable_waste_heat_recovery": False,
            "deferrable_workloads": [
                {
                    "job_id": "all-neg-pv",
                    "release_step": 0,
                    "deadline_step": 2,
                    "energy_kwh": 60.0,
                    "p_max_kw": 60.0,
                }
            ],
        }
    )
    assert all_neg_pv["all_reconciled"] is True
    assert (
        all_neg_pv["flexible"]["electricity_cost_eur"]
        < all_neg_pv["baseline"]["electricity_cost_eur"]
    )
    assert {
        s
        for s, _ in all_neg_pv["flexible"]["job_schedules"]["all-neg-pv"][
            "active_steps"
        ]
    } == {1}


def test_ups_peak_shaving_and_arbitrage_pv_headroom_no_double_counting() -> None:
    """Verify UPS peak shaving and arbitrage do not double-count PV charging."""
    # Verifier reproduction (idealized 100% path/UPS so target 40 kW is feasible):
    # step 0 has ~100 kW PV surplus; shaving steps 1 & 2 from 100 -> 40 kW requires
    # 120 kW total charge at step 0 (100 kW PV + 20 kW grid <= 40 kW target).
    ideal_res = simulate_datacenter_flexibility(
        {
            "base_it_kw": [100.0, 100.0, 100.0],
            "ambient_temp_c": [10.0, 10.0, 10.0],
            "electricity_price_eur_per_kwh": [0.10, 0.10, 0.10],
            "renewable_kw": [200.0, 0.0, 0.0],
            "eta_ups_path": 1.0,
            "cop_free_cooling": 1e6,
            "enable_waste_heat_recovery": False,
            "ups": {
                "capacity_kwh": 1000.0,
                "p_charge_max_kw": 300.0,
                "p_discharge_max_kw": 300.0,
                "eta_charge": 1.0,
                "eta_discharge": 1.0,
                "autonomy_minutes": 15.0,
                "soc_initial_kwh": 500.0,
                "peak_shaving_target_kw": 40.0,
            },
        }
    )
    assert ideal_res["autonomy_reserve_respected"] is True
    assert ideal_res["energy_reconciled"] is True
    assert _is_close(ideal_res["peak_grid_import_kw"], 40.0, scale=100.0)

    # Realistic 0.94 UPS path / 0.95 battery / air cooling: exact physical equilibrium
    # equalizes grid import across all 3 steps (no double-counting PV headroom).
    res = simulate_datacenter_flexibility(
        {
            "base_it_kw": [100.0, 100.0, 100.0],
            "ambient_temp_c": [15.0, 15.0, 15.0],
            "electricity_price_eur_per_kwh": [0.10, 0.10, 0.10],
            "renewable_kw": [200.0, 0.0, 0.0],
            "enable_waste_heat_recovery": False,
            "ups": {
                "capacity_kwh": 1000.0,
                "p_charge_max_kw": 300.0,
                "p_discharge_max_kw": 300.0,
                "autonomy_minutes": 15.0,
                "soc_initial_kwh": 500.0,
                "peak_shaving_target_kw": 40.0,
            },
        }
    )
    assert res["autonomy_reserve_respected"] is True
    assert res["energy_reconciled"] is True
    p_dc = res["kpis"]["p_dc_load_kw_series"][0]
    surplus0 = 200.0 - p_dc
    eta_rt = 0.95 * 0.95
    expected_eq_peak = (2.0 * p_dc / eta_rt - surplus0) / (1.0 + 2.0 / eta_rt)
    assert _is_close(res["peak_grid_import_kw"], expected_eq_peak, scale=100.0)

    # Also verify grid arbitrage under peak_ceiling_kw uses full PV+grid headroom
    arb_res = simulate_datacenter_flexibility(
        {
            "base_it_kw": [100.0, 100.0, 100.0],
            "ambient_temp_c": [15.0, 15.0, 15.0],
            "electricity_price_eur_per_kwh": [0.05, 0.40, 0.40],
            "renewable_kw": [150.0, 0.0, 0.0],
            "demand_charge_eur_per_kw": 5.0,
            "enable_waste_heat_recovery": False,
            "ups": {
                "capacity_kwh": 1000.0,
                "p_charge_max_kw": 300.0,
                "p_discharge_max_kw": 300.0,
                "autonomy_minutes": 15.0,
                "soc_initial_kwh": 500.0,
            },
        }
    )
    assert arb_res["autonomy_reserve_respected"] is True
    assert arb_res["energy_reconciled"] is True
    assert arb_res["p_ups_charge_kw_series"][0] > 0.0
    assert arb_res["p_ups_discharge_kw_series"][1] > 0.0


def test_carnot_hp_cop_tiny_temperature_lift_no_zero_division() -> None:
    """Verify tiny positive t_dh_supply_c - t_capture_c clamps cleanly to hp_cop_max."""
    for tiny_lift in (1e-14, 1e-300):
        res = compute_datacenter_kpis(
            {
                "it_load_kw": [200.0, 200.0],
                "ambient_temp_c": [15.0, 15.0],
                "cooling_type": "air",
                "t_capture_c": 0.0,
                "t_dh_supply_c": tiny_lift,
                "hp_cop_max": 10.0,
            }
        )
        assert res["hp_boost_active"] is True
        assert res["hp_cop"] == 10.0
        assert res["thermal_reconciled"] is True
        assert res["electrical_reconciled"] is True
        assert math.isfinite(res["pue"]) and res["pue"] >= 1.0


def test_concave_neg_price_pv_two_step_counterexample_and_multi_job_barrier() -> None:
    """Verify exact optimality on concave 2-step counterexample and multi-job barrier."""
    # Verifier 2-step counterexample: step 0 (-0.10, 60 kW PV) vs step 1 (-0.05, 0 PV).
    # Optimal is (100, 50) -> -7.28125 EUR (with air COP at 15 C), not (50, 100).
    counterexample = evaluate_datacenter_flexibility(
        {
            "base_it_kw": [0.0, 0.0],
            "ambient_temp_c": [15.0, 15.0],
            "electricity_price_eur_per_kwh": [-0.10, -0.05],
            "renewable_kw": [60.0, 0.0],
            "eta_ups_path": 1.0,
            "cop_free_cooling": 1e9,
            "p_it_max_kw": 200.0,
            "deferrable_workloads": [
                {
                    "job_id": "j1",
                    "release_step": 0,
                    "deadline_step": 2,
                    "energy_kwh": 150.0,
                    "p_max_kw": 100.0,
                }
            ],
            "ups": {"enabled": False},
            "enable_waste_heat_recovery": False,
        }
    )
    assert counterexample["all_reconciled"] is True
    assert (
        counterexample["flexible"]["electricity_cost_eur"]
        <= counterexample["baseline"]["electricity_cost_eur"] + 1e-9
    )
    alloc = dict(counterexample["flexible"]["job_schedules"]["j1"]["active_steps"])
    assert _is_close(alloc.get(0, 0.0), 100.0)
    assert _is_close(alloc.get(1, 0.0), 50.0)

    # Multi-job concave barrier: two 50 kW jobs must collectively cross 60 kW PV
    # at step 1 (-0.20) rather than sitting at step 0 (-0.05, 0 PV).
    multi_barrier = evaluate_datacenter_flexibility(
        {
            "base_it_kw": [0.0, 0.0],
            "ambient_temp_c": [10.0, 10.0],
            "electricity_price_eur_per_kwh": [-0.05, -0.20],
            "renewable_kw": [0.0, 60.0],
            "eta_ups_path": 1.0,
            "cop_free_cooling": 1e9,
            "p_it_max_kw": 200.0,
            "deferrable_workloads": [
                {
                    "job_id": "b1",
                    "release_step": 0,
                    "deadline_step": 2,
                    "energy_kwh": 50.0,
                    "p_max_kw": 50.0,
                },
                {
                    "job_id": "b2",
                    "release_step": 0,
                    "deadline_step": 2,
                    "energy_kwh": 50.0,
                    "p_max_kw": 50.0,
                },
            ],
            "ups": {"enabled": False},
            "enable_waste_heat_recovery": False,
        }
    )
    assert multi_barrier["all_reconciled"] is True
    assert (
        multi_barrier["flexible"]["electricity_cost_eur"]
        < multi_barrier["baseline"]["electricity_cost_eur"]
    )
    assert _is_close(multi_barrier["flexible"]["p_it_total_kw_series"][1], 100.0)


def test_deterministic_neg_price_pv_fuzz_flex_never_worse_than_asap() -> None:
    """Verify FLEX <= ASAP and exact reconciliation across 200 single & multi-job trials."""
    rng_single = random.Random(999)
    for trial in range(100):
        horizon = rng_single.randint(2, 8)
        base_it = [rng_single.uniform(0.0, 60.0) for _ in range(horizon)]
        temps = [rng_single.uniform(5.0, 30.0) for _ in range(horizon)]
        prices = [rng_single.uniform(-0.25, 0.30) for _ in range(horizon)]
        ren = [
            rng_single.uniform(0.0, 250.0) if rng_single.random() < 0.7 else 0.0
            for _ in range(horizon)
        ]
        r_step = rng_single.randint(0, horizon - 1)
        d_step = rng_single.randint(r_step + 1, horizon)
        p_max = rng_single.uniform(20.0, 120.0)
        energy = rng_single.uniform(5.0, (d_step - r_step) * p_max)
        res = evaluate_datacenter_flexibility(
            {
                "base_it_kw": base_it,
                "ambient_temp_c": temps,
                "electricity_price_eur_per_kwh": prices,
                "renewable_kw": ren,
                "p_it_max_kw": max(base_it) + p_max + 20.0,
                "deferrable_workloads": [
                    {
                        "job_id": f"s-{trial}",
                        "release_step": r_step,
                        "deadline_step": d_step,
                        "energy_kwh": energy,
                        "p_max_kw": p_max,
                    }
                ],
                "ups": {"enabled": False},
                "enable_waste_heat_recovery": False,
            }
        )
        assert res["all_reconciled"] is True
        assert (
            res["flexible"]["electricity_cost_eur"]
            <= res["baseline"]["electricity_cost_eur"] + 1e-7
        )

    rng_multi = random.Random(42)
    for trial in range(100):
        horizon = rng_multi.randint(3, 10)
        base_it = [rng_multi.uniform(10.0, 60.0) for _ in range(horizon)]
        temps = [rng_multi.uniform(5.0, 30.0) for _ in range(horizon)]
        prices = [rng_multi.uniform(-0.25, 0.30) for _ in range(horizon)]
        ren = [
            rng_multi.uniform(0.0, 250.0) if rng_multi.random() < 0.7 else 0.0
            for _ in range(horizon)
        ]
        n_jobs = rng_multi.randint(2, 4)
        jobs: list[dict[str, Any]] = []
        total_pmax = 0.0
        for j in range(n_jobs):
            r_step = rng_multi.randint(0, horizon - 1)
            d_step = rng_multi.randint(r_step + 1, horizon)
            p_max = rng_multi.uniform(15.0, 80.0)
            energy = rng_multi.uniform(5.0, (d_step - r_step) * p_max)
            total_pmax += p_max
            jobs.append(
                {
                    "job_id": f"m-{trial}-{j}",
                    "release_step": r_step,
                    "deadline_step": d_step,
                    "energy_kwh": energy,
                    "p_max_kw": p_max,
                }
            )
        res = evaluate_datacenter_flexibility(
            {
                "base_it_kw": base_it,
                "ambient_temp_c": temps,
                "electricity_price_eur_per_kwh": prices,
                "renewable_kw": ren,
                "p_it_max_kw": max(base_it) + total_pmax,
                "deferrable_workloads": jobs,
                "ups": {"enabled": False},
                "enable_waste_heat_recovery": False,
            }
        )
        assert res["all_reconciled"] is True
        assert (
            res["flexible"]["electricity_cost_eur"]
            <= res["baseline"]["electricity_cost_eur"] + 1e-7
        )
