"""Unit and physics verification tests for stratified_tes_tank.py."""

from __future__ import annotations

import math
from typing import Any

import pytest

from app.services.calculations.stratified_tes_tank import (
    _apply_buoyancy_mixing,
    evaluate_stratified_tes_hp_system,
    simulate_stratified_tes_tank,
)


# ---------------------------------------------------------------------------
# 1. Exact First-Law Enthalpy Conservation (N = 1, 6, 12)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("num_nodes", [1, 6, 12])
@pytest.mark.parametrize("t_charge_c", [65.0, None])
def test_first_law_enthalpy_conservation_multi_node(
    num_nodes: int,
    t_charge_c: float | None,
) -> None:
    """Exact First-Law reconciliation across 1, 6, and 12 nodes for both charge modes."""
    q_charge = [6.0 if (h % 6) < 2 else 0.0 for h in range(48)]
    q_discharge = [3.5 if (h % 6) >= 2 else 1.0 for h in range(48)]
    params: dict[str, Any] = {
        "num_nodes": num_nodes,
        "volume_l": 500.0,
        "initial_temp_c": 45.0,
        "t_min_c": 15.0,
        "t_max_c": 85.0,
        "ambient_temp_c": 20.0,
        "dt_hours": 1.0,
        "q_charge_kw": q_charge,
        "q_discharge_kw": q_discharge,
    }
    if t_charge_c is not None:
        params["t_charge_c"] = t_charge_c

    res = simulate_stratified_tes_tank(params)

    assert res["energy_reconciled"] is True
    assert res["energy_balance_error_kwh"] < 1e-11
    delta_e = res["stored_energy_kwh"] - res["initial_stored_energy_kwh"]
    expected = (
        res["total_charged_kwh"]
        - res["total_discharged_kwh"]
        - res["total_ambient_loss_kwh"]
    )
    assert math.isclose(delta_e, expected, rel_tol=1e-9, abs_tol=1e-12)
    assert 0.0 <= res["thermal_storage_efficiency"] <= 1.0
    assert 0.0 <= res["mix_number"] <= 1.0

    # Strict downward non-increasing temperature monotonicity after simulation
    temps: list[float] = res["final_node_temps_c"]
    assert len(temps) == num_nodes
    for i in range(num_nodes - 1):
        assert temps[i] >= temps[i + 1] - 1e-12


# ---------------------------------------------------------------------------
# 2. Buoyancy Inversion Isotonic Merge Conservation (< 1e-12)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("inverted", "expected"),
    [
        ([20.0, 50.0, 80.0], [50.0, 50.0, 50.0]),
        ([70.0, 30.0, 50.0, 20.0], [70.0, 40.0, 40.0, 20.0]),
        ([30.0, 60.0, 20.0, 80.0, 10.0], [47.5, 47.5, 47.5, 47.5, 10.0]),
        ([60.0, 50.0, 40.0, 30.0], [60.0, 50.0, 40.0, 30.0]),
        ([42.0], [42.0]),
    ],
)
def test_buoyancy_mixing_pava_monotonic_and_enthalpy_conserving(
    inverted: list[float],
    expected: list[float],
) -> None:
    """Pool-Adjacent-Violators produces monotonic order and conserves sum(T) < 1e-12."""
    mixed = _apply_buoyancy_mixing(inverted)
    assert len(mixed) == len(expected)
    for got, exp in zip(mixed, expected, strict=True):
        assert math.isclose(got, exp, rel_tol=1e-12, abs_tol=1e-12)
    for i in range(len(mixed) - 1):
        assert mixed[i] >= mixed[i + 1]
    assert abs(math.fsum(mixed) - math.fsum(inverted)) < 1e-12


def test_buoyancy_inversion_inside_simulation_conserves_enthalpy() -> None:
    """Inverted initial layer profile settles monotonically with exact enthalpy conservation."""
    res = simulate_stratified_tes_tank(
        {
            "num_nodes": 4,
            "volume_l": 400.0,
            "initial_node_temps_c": [25.0, 55.0, 35.0, 65.0],
            "u_loss_w_m2_k": 0.0,
            "lambda_eff_w_m_k": 0.0,
            "num_steps": 1,
        }
    )
    assert res["energy_reconciled"] is True
    assert res["energy_balance_error_kwh"] < 1e-12
    assert res["total_ambient_loss_kwh"] == 0.0
    for t in res["final_node_temps_c"]:
        assert math.isclose(t, 45.0, rel_tol=1e-12, abs_tol=1e-12)
    assert math.isclose(
        res["stored_energy_kwh"],
        res["initial_stored_energy_kwh"],
        rel_tol=1e-12,
        abs_tol=1e-12,
    )


# ---------------------------------------------------------------------------
# 3. Analytical 1-Node Idle Exponential Decay & Geometry Invariance
# ---------------------------------------------------------------------------
def test_one_node_idle_matches_exact_analytical_exponential_decay() -> None:
    """1-node idle tank matches T(t) = T_amb + (T_0 - T_amb) * exp(-UA*t / C)."""
    t0 = 65.0
    t_amb = 18.0
    u_loss = 0.55
    hours = 24
    dt_hours = 0.5
    steps = int(hours / dt_hours)

    res = simulate_stratified_tes_tank(
        {
            "num_nodes": 1,
            "volume_m3": 0.5,
            "height_to_diameter_ratio": 2.5,
            "rho_kg_m3": 988.0,
            "cp_kj_kg_k": 4.184,
            "u_loss_w_m2_k": u_loss,
            "ambient_temp_c": t_amb,
            "initial_temp_c": t0,
            "dt_hours": dt_hours,
            "num_steps": steps,
        }
    )

    ua = u_loss * res["total_surface_area_m2"]
    c_j = res["node_mass_kg"] * 4.184 * 1000.0
    t_analytical = t_amb + (t0 - t_amb) * math.exp(-(ua * hours * 3600.0) / c_j)

    assert math.isclose(
        res["final_node_temps_c"][0], t_analytical, rel_tol=1e-12, abs_tol=1e-12
    )
    assert res["energy_reconciled"] is True
    assert res["energy_balance_error_kwh"] < 1e-12
    assert res["mix_number"] == 1.0
    assert res["stratification_delta_t_c"] == 0.0


def test_geometry_surface_area_invariant_across_node_counts() -> None:
    """Total jacket area is identical for N=1, 6, 12 given identical volume & height."""
    areas: list[float] = []
    for n in (1, 6, 12):
        res = simulate_stratified_tes_tank(
            {
                "num_nodes": n,
                "volume_m3": 0.8,
                "height_m": 1.8,
                "num_steps": 1,
            }
        )
        areas.append(res["total_surface_area_m2"])
    assert math.isclose(areas[0], areas[1], rel_tol=1e-12)
    assert math.isclose(areas[1], areas[2], rel_tol=1e-12)


# ---------------------------------------------------------------------------
# 4. Conduction Stability, Exergy & Stratification Monotonicity
# ---------------------------------------------------------------------------
def test_high_fourier_conduction_stability_no_oscillation_exact_conservation() -> None:
    """High-Fourier conduction stays monotone, bounded, and enthalpy-conserving."""
    init_temps = [80.0] * 10 + [20.0] * 10
    res = simulate_stratified_tes_tank(
        {
            "num_nodes": 20,
            "volume_l": 300.0,
            "lambda_eff_w_m_k": 25.0,  # Artificially huge Fourier number
            "u_loss_w_m2_k": 0.0,
            "initial_temp_c": init_temps,
            "dt_hours": 4.0,
            "num_steps": 10,
        }
    )
    temps: list[float] = res["final_node_temps_c"]
    assert res["energy_reconciled"] is True
    assert res["energy_balance_error_kwh"] < 1e-11
    for t in temps:
        assert 20.0 - 1e-12 <= t <= 80.0 + 1e-12
    for i in range(len(temps) - 1):
        assert temps[i] >= temps[i + 1] - 1e-12
    # MIX number rises monotonically as conduction smears the step thermocline
    mix_series: list[float] = res["mix_number_series"]
    assert 0.0 < mix_series[0] < mix_series[-1] <= 1.0


def test_stratified_tank_retains_higher_exergy_and_delta_t_than_mixed() -> None:
    """N=10 stratified tank retains strictly higher exergy and lower MIX than N=1."""
    # Partial discharge followed by standby: same energy, sharper thermocline in N=10
    q_discharge = [8.0, 8.0, 0.0, 0.0, 0.0, 0.0]
    base: dict[str, Any] = {
        "volume_l": 500.0,
        "initial_temp_c": 60.0,
        "t_min_c": 15.0,
        "t_return_c": 15.0,
        "t_dead_c": 20.0,
        "ambient_temp_c": 20.0,
        "u_loss_w_m2_k": 0.35,
        "lambda_eff_w_m_k": 0.64,
        "q_discharge_kw": q_discharge,
    }
    res_strat = simulate_stratified_tes_tank({**base, "num_nodes": 10})
    res_mixed = simulate_stratified_tes_tank({**base, "num_nodes": 1})

    assert res_strat["energy_reconciled"] is True
    assert res_mixed["energy_reconciled"] is True
    assert res_strat["exergy_kwh"] > res_mixed["exergy_kwh"]
    assert res_strat["stratification_delta_t_c"] > 20.0
    assert res_mixed["stratification_delta_t_c"] == 0.0
    assert res_strat["mix_number"] < res_mixed["mix_number"]
    assert res_mixed["mix_number"] == 1.0
    assert res_strat["top_temp_c_series"][-1] > res_mixed["top_temp_c_series"][-1]
    assert res_strat["bottom_temp_c_series"][-1] < res_mixed["bottom_temp_c_series"][-1]


def test_mix_number_exact_bounds_for_sharp_step_and_uniform() -> None:
    """Sharp step thermocline yields MIX == 0; uniform tank yields MIX == 1."""
    res_step = simulate_stratified_tes_tank(
        {
            "num_nodes": 6,
            "initial_node_temps_c": [60.0, 60.0, 60.0, 20.0, 20.0, 20.0],
            "u_loss_w_m2_k": 0.0,
            "lambda_eff_w_m_k": 0.0,
            "num_steps": 1,
        }
    )
    assert math.isclose(res_step["mix_number"], 0.0, abs_tol=1e-12)

    res_uniform = simulate_stratified_tes_tank(
        {
            "num_nodes": 6,
            "initial_temp_c": 40.0,
            "u_loss_w_m2_k": 0.0,
            "lambda_eff_w_m_k": 0.0,
            "num_steps": 1,
        }
    )
    assert res_uniform["mix_number"] == 1.0


def test_rejected_charge_and_unserved_heat_accounting() -> None:
    """Oversized charge records rejected_charge_kwh; excessive load records unserved_heat_kwh."""
    res_chg = simulate_stratified_tes_tank(
        {
            "num_nodes": 4,
            "volume_l": 200.0,
            "initial_temp_c": 80.0,
            "t_max_c": 85.0,
            "t_charge_c": 85.0,
            "q_charge_kw": [50.0, 50.0],
        }
    )
    assert res_chg["total_rejected_charge_kwh"] > 0.0
    assert max(res_chg["final_node_temps_c"]) <= 85.0 + 1e-9
    assert res_chg["energy_reconciled"] is True

    res_direct = simulate_stratified_tes_tank(
        {
            "num_nodes": 4,
            "volume_l": 200.0,
            "initial_temp_c": 80.0,
            "t_max_c": 85.0,
            "q_charge_kw": [50.0, 50.0],
        }
    )
    assert res_direct["total_rejected_charge_kwh"] > 0.0
    assert res_direct["energy_reconciled"] is True

    res_dis = simulate_stratified_tes_tank(
        {
            "num_nodes": 4,
            "volume_l": 200.0,
            "initial_temp_c": 30.0,
            "t_min_c": 20.0,
            "t_return_c": 20.0,
            "q_discharge_kw": [40.0, 40.0],
        }
    )
    assert res_dis["total_unserved_heat_kwh"] > 0.0
    assert res_dis["energy_reconciled"] is True
    assert min(res_dis["final_node_temps_c"]) >= 19.0  # bounded near return/ambient


# ---------------------------------------------------------------------------
# 5. Heat-Pump Coupling: Stratified SCOP > Mixed SCOP & Electricity Savings
# ---------------------------------------------------------------------------
def test_hp_coupling_stratified_beats_mixed_scop_and_saves_electricity() -> None:
    """N=8 stratified tank achieves strictly higher SCOP and lower electricity than N=1."""
    # Realistic 7-day domestic hot water + space heating draw profile (168h)
    daily_profile = [
        0.5,
        0.3,
        0.2,
        0.2,
        0.3,
        0.8,
        3.5,
        4.5,
        3.0,
        1.5,
        1.0,
        1.0,
        1.5,
        1.0,
        0.8,
        1.0,
        1.5,
        3.0,
        4.5,
        4.0,
        3.0,
        2.0,
        1.2,
        0.8,
    ]
    load_168h = daily_profile * 7
    t_source_168h = [
        7.0 + 3.0 * math.sin(2.0 * math.pi * (h % 24) / 24.0) for h in range(168)
    ]

    res = evaluate_stratified_tes_hp_system(
        {
            "num_nodes": 8,
            "volume_l": 500.0,
            "initial_temp_c": 52.0,
            "t_min_c": 12.0,
            "t_return_c": 15.0,
            "t_max_c": 85.0,
            "ambient_temp_c": 20.0,
            "t_source_c": t_source_168h,
            "eta_lorentz": 0.48,
            "p_hp_elec_max_kw": 4.0,
            "t_charge_target_c": 55.0,
            "t_charge_trigger_c": 48.0,
            "load_kw": load_168h,
            "pasteurization_enabled": False,
        }
    )

    assert res["energy_reconciled"] is True
    assert res["stratified"]["energy_reconciled"] is True
    assert res["mixed_baseline"]["energy_reconciled"] is True
    assert res["stratified_scop"] > res["mixed_scop"]
    assert res["cop_uplift_pct"] > 5.0
    assert res["electricity_savings_kwh"] > 0.0
    assert res["electricity_savings_pct"] > 0.0
    assert res["exergy_retained_ratio"] > 1.0
    assert res["pasteurization_enabled"] is False
    assert res["pasteurization_compliant"] is False
    assert res["pasteurization_elec_overhead_kwh"] == 0.0


def test_hp_coupling_one_node_equals_mixed_baseline() -> None:
    """When num_nodes == 1, stratified and mixed_baseline are identical."""
    load = [2.0, 3.0, 4.0, 1.0, 2.5, 3.5] * 4
    res = evaluate_stratified_tes_hp_system(
        {
            "num_nodes": 1,
            "volume_l": 400.0,
            "initial_temp_c": 50.0,
            "q_discharge_kw": load,
            "pasteurization_enabled": False,
        }
    )
    assert res["energy_reconciled"] is True
    assert math.isclose(res["cop_uplift_pct"], 0.0, abs_tol=1e-12)
    assert math.isclose(res["electricity_savings_kwh"], 0.0, abs_tol=1e-12)
    assert math.isclose(res["exergy_retained_ratio"], 1.0, abs_tol=1e-12)


def test_hp_cop_bounds_extreme_source_temperatures() -> None:
    """Lorentz COP respects cop_max when source >= sink and cop_min for extreme cold."""
    load = [4.0] * 12
    res_warm = evaluate_stratified_tes_hp_system(
        {
            "num_nodes": 6,
            "volume_l": 300.0,
            "initial_temp_c": 40.0,
            "t_source_c": 60.0,  # Warm waste-heat source above sink
            "cop_max": 7.5,
            "q_discharge_kw": load,
            "pasteurization_enabled": False,
        }
    )
    active_cops_warm = [c for c in res_warm["stratified"]["cop_series"] if c > 0.0]
    assert active_cops_warm
    assert all(c <= 7.5 + 1e-9 for c in active_cops_warm)
    assert max(active_cops_warm) == pytest.approx(7.5, rel=1e-6)

    res_cold = evaluate_stratified_tes_hp_system(
        {
            "num_nodes": 6,
            "volume_l": 300.0,
            "initial_temp_c": 40.0,
            "t_source_c": -40.0,
            "eta_lorentz": 0.15,
            "cop_min": 1.1,
            "q_discharge_kw": load,
            "pasteurization_enabled": False,
        }
    )
    active_cops_cold = [c for c in res_cold["stratified"]["cop_series"] if c > 0.0]
    assert active_cops_cold
    assert all(c >= 1.1 - 1e-9 for c in active_cops_cold)


# ---------------------------------------------------------------------------
# 6. EN 806 / ISSO 55.1 Legionella Pasteurization Cycles
# ---------------------------------------------------------------------------
def test_legionella_weekly_pasteurization_compliance_and_overhead() -> None:
    """Two-week (336h) run completes 2 compliant weekly >= 60 C cycles with overhead."""
    load_336h = [1.2 if 6 <= (h % 24) <= 21 else 0.3 for h in range(336)]
    res = evaluate_stratified_tes_hp_system(
        {
            "num_nodes": 6,
            "volume_l": 400.0,
            "initial_temp_c": 52.0,
            "t_min_c": 12.0,
            "t_return_c": 15.0,
            "t_max_c": 85.0,
            "p_hp_elec_max_kw": 4.0,
            "p_aux_max_kw": 6.0,
            "eta_aux": 0.98,
            "t_charge_target_c": 55.0,
            "t_charge_trigger_c": 48.0,
            "q_discharge_kw": load_336h,
            "pasteurization_enabled": True,
            "pasteurization_interval_hours": 168.0,
            "pasteurization_temp_c": 62.0,
            "pasteurization_hold_hours": 1.0,
            "pasteurization_scope": "all",
        }
    )

    assert res["energy_reconciled"] is True
    assert res["pasteurization_cycles_scheduled"] == 2
    assert res["pasteurization_cycles_completed"] == 2
    assert res["pasteurization_compliance_rate"] == 1.0
    assert res["pasteurization_compliant"] is True
    assert res["pasteurization_elec_overhead_kwh"] > 0.0
    # Verify bottom node genuinely reached >= 62 C during disinfection
    assert max(res["stratified"]["bottom_temp_c_series"]) >= 62.0 - 1e-6
    assert res["stratified_scop"] > res["mixed_scop"]


def test_legionella_top_scope_hp_only_and_tight_ceiling() -> None:
    """Covers top-only pasteurization, HP-only boost (no aux), and tight t_max_c."""
    load_168h = [0.8] * 168

    # Top-only scope with aux heater
    res_top = evaluate_stratified_tes_hp_system(
        {
            "num_nodes": 6,
            "volume_l": 400.0,
            "q_discharge_kw": load_168h,
            "pasteurization_enabled": True,
            "pasteurization_interval_hours": 168.0,
            "pasteurization_temp_c": 60.0,
            "pasteurization_hold_hours": 1.0,
            "pasteurization_scope": "top",
        }
    )
    assert res_top["energy_reconciled"] is True
    assert res_top["pasteurization_compliant"] is True
    assert res_top["pasteurization_cycles_completed"] == 1
    assert max(res_top["stratified"]["top_temp_c_series"]) >= 60.0 - 1e-6

    # HP-only pasteurization (p_aux_max_kw == 0.0) with tight t_max_c == 60.0
    res_hp_only = evaluate_stratified_tes_hp_system(
        {
            "num_nodes": 4,
            "volume_l": 300.0,
            "t_max_c": 60.0,
            "t_hp_max_supply_c": 60.0,
            "p_hp_elec_max_kw": 8.0,
            "p_aux_max_kw": 0.0,
            "q_discharge_kw": load_168h,
            "pasteurization_enabled": True,
            "pasteurization_interval_hours": 168.0,
            "pasteurization_temp_c": 60.0,
            "pasteurization_hold_hours": 1.0,
            "pasteurization_scope": "all",
        }
    )
    assert res_hp_only["energy_reconciled"] is True
    assert res_hp_only["pasteurization_compliant"] is True
    assert res_hp_only["pasteurization_elec_overhead_kwh"] > 0.0
    assert res_hp_only["stratified"]["total_aux_elec_kwh"] == 0.0


def test_legionella_top_scope_high_node_conduction_regression() -> None:
    """Regression: top-scope pasteurization stays 100% compliant at N=10, 12, 20.

    Guards against vertical conduction + end-cap ambient loss cooling node 0
    below pasteurization_temp_c and locking in runaway resistance heating.
    """
    # Repro 1: N=12, 8,760h at 65 C, scope="top" -> 52/52 compliant, modest overhead
    res_annual = evaluate_stratified_tes_hp_system(
        {
            "num_nodes": 12,
            "volume_l": 400.0,
            "q_discharge_kw": [0.8] * 8760,
            "pasteurization_enabled": True,
            "pasteurization_temp_c": 65.0,
            "pasteurization_scope": "top",
        }
    )
    assert res_annual["energy_reconciled"] is True
    assert res_annual["pasteurization_cycles_scheduled"] == 52
    assert res_annual["pasteurization_cycles_completed"] == 52
    assert res_annual["pasteurization_compliant"] is True
    assert 0.0 < res_annual["pasteurization_elec_overhead_kwh"] < 100.0
    assert res_annual["stratified_total_elec_kwh"] < res_annual["mixed_total_elec_kwh"]
    assert res_annual["stratified_scop"] > res_annual["mixed_scop"]

    # Repro 2: N=12, 336h at 60 C with t_charge_target_c=52 C, scope="top"
    res_two_week = evaluate_stratified_tes_hp_system(
        {
            "num_nodes": 12,
            "volume_l": 400.0,
            "t_charge_target_c": 52.0,
            "q_discharge_kw": [0.8] * 336,
            "p_hp_elec_max_kw": 5.0,
            "p_aux_max_kw": 6.0,
            "pasteurization_enabled": True,
            "pasteurization_temp_c": 60.0,
            "pasteurization_scope": "top",
        }
    )
    assert res_two_week["energy_reconciled"] is True
    assert res_two_week["pasteurization_cycles_completed"] == 2
    assert res_two_week["pasteurization_compliant"] is True
    assert 0.0 < res_two_week["pasteurization_elec_overhead_kwh"] < 10.0
    assert (
        res_two_week["stratified_total_elec_kwh"] < res_two_week["mixed_total_elec_kwh"]
    )

    # Repro 3 + N=20 (aux and HP-only): 168h at 65 C with t_charge_target_c=55 C
    for n_nodes, p_aux in ((10, 6.0), (20, 6.0), (20, 0.0)):
        res_hi_n = evaluate_stratified_tes_hp_system(
            {
                "num_nodes": n_nodes,
                "volume_l": 400.0,
                "t_charge_target_c": 55.0,
                "p_aux_max_kw": p_aux,
                "q_discharge_kw": [0.8] * 168,
                "pasteurization_enabled": True,
                "pasteurization_temp_c": 65.0,
                "pasteurization_scope": "top",
            }
        )
        assert res_hi_n["energy_reconciled"] is True
        assert res_hi_n["pasteurization_cycles_completed"] == 1
        assert res_hi_n["pasteurization_compliant"] is True
        assert max(res_hi_n["stratified"]["top_temp_c_series"]) >= 65.0 - 1e-6
        assert 0.0 < res_hi_n["pasteurization_elec_overhead_kwh"] < 10.0
        assert res_hi_n["stratified_total_elec_kwh"] < res_hi_n["mixed_total_elec_kwh"]

    # Underpowered aux in top scope fails compliance cleanly without runaway heating
    res_under = evaluate_stratified_tes_hp_system(
        {
            "num_nodes": 12,
            "volume_l": 400.0,
            "p_aux_max_kw": 0.05,
            "q_discharge_kw": [0.8] * 168,
            "pasteurization_enabled": True,
            "pasteurization_temp_c": 65.0,
            "pasteurization_scope": "top",
        }
    )
    assert res_under["energy_reconciled"] is True
    assert res_under["pasteurization_compliant"] is False
    assert res_under["pasteurization_cycles_completed"] == 0
    assert res_under["pasteurization_elec_overhead_kwh"] < 1.0


def test_legionella_short_horizon_and_underpowered_noncompliance() -> None:
    """Short horizon has 0 due cycles (compliant); underpowered aux fails compliance."""
    res_short = evaluate_stratified_tes_hp_system(
        {
            "num_nodes": 6,
            "volume_l": 300.0,
            "q_discharge_kw": [1.0] * 24,
            "pasteurization_enabled": True,
            "pasteurization_interval_hours": 168.0,
        }
    )
    assert res_short["pasteurization_cycles_scheduled"] == 0
    assert res_short["pasteurization_compliant"] is True
    assert res_short["pasteurization_compliance_rate"] == 1.0

    # Tiny aux heater + low HP cap cannot reach 65 C during 24h cycle
    res_fail = evaluate_stratified_tes_hp_system(
        {
            "num_nodes": 6,
            "volume_l": 1000.0,
            "initial_temp_c": 45.0,
            "t_charge_target_c": 50.0,
            "t_hp_max_supply_c": 50.0,
            "p_aux_max_kw": 0.05,  # Way too small to heat 1000 L by 15 K
            "q_discharge_kw": [1.5] * 24,
            "pasteurization_enabled": True,
            "pasteurization_interval_hours": 24.0,
            "pasteurization_temp_c": 65.0,
            "pasteurization_hold_hours": 1.0,
        }
    )
    assert res_fail["energy_reconciled"] is True
    assert res_fail["pasteurization_cycles_scheduled"] == 1
    assert res_fail["pasteurization_cycles_completed"] == 0
    assert res_fail["pasteurization_compliant"] is False
    assert res_fail["pasteurization_compliance_rate"] == 0.0


@pytest.mark.parametrize("scope", ["all", "top"])
def test_hp_max_supply_cap_enforced_when_aux_zero_and_defaulted_when_omitted(
    scope: str,
) -> None:
    """Explicit t_hp_max_supply_c is enforced without aux; omitted defaults to t_max_c."""
    base: dict[str, Any] = {
        "num_nodes": 6,
        "volume_l": 300.0,
        "initial_temp_c": 45.0,
        "t_min_c": 15.0,
        "t_return_c": 15.0,
        "t_max_c": 85.0,
        "t_charge_target_c": 50.0,
        "t_charge_trigger_c": 45.0,
        "p_hp_elec_max_kw": 8.0,
        "p_aux_max_kw": 0.0,
        "q_discharge_kw": [0.5] * 24,
        "pasteurization_enabled": True,
        "pasteurization_interval_hours": 24.0,
        "pasteurization_temp_c": 65.0,
        "pasteurization_hold_hours": 1.0,
        "pasteurization_scope": scope,
    }

    # Explicit cap at 50 C with no aux must never exceed 50 C and must fail 65 C cycle
    res_capped = evaluate_stratified_tes_hp_system({**base, "t_hp_max_supply_c": 50.0})
    assert res_capped["energy_reconciled"] is True
    assert max(res_capped["stratified"]["top_temp_c_series"]) <= 50.0 + 1e-9
    assert max(res_capped["mixed_baseline"]["top_temp_c_series"]) <= 50.0 + 1e-9
    assert res_capped["stratified"]["total_aux_elec_kwh"] == 0.0
    assert res_capped["pasteurization_cycles_scheduled"] == 1
    assert res_capped["pasteurization_cycles_completed"] == 0
    assert res_capped["pasteurization_compliant"] is False

    # Omitting t_hp_max_supply_c with p_aux_max_kw == 0.0 keeps backward-compatible
    # HP-only pasteurization up to t_max_c.
    res_omitted = evaluate_stratified_tes_hp_system(base)
    assert res_omitted["energy_reconciled"] is True
    assert res_omitted["stratified"]["total_aux_elec_kwh"] == 0.0
    assert res_omitted["pasteurization_cycles_completed"] == 1
    assert res_omitted["pasteurization_compliant"] is True
    assert max(res_omitted["stratified"]["top_temp_c_series"]) >= 65.0 - 1e-6


def test_legionella_hold_requires_contiguous_duration() -> None:
    """EN 806 / ISSO 55.1 hold resets on dip below target; non-contiguous spikes fail."""
    common: dict[str, Any] = {
        "num_nodes": 4,
        "volume_l": 500.0,
        "initial_temp_c": 55.0,
        "t_min_c": 15.0,
        "t_return_c": 15.0,
        "t_charge_target_c": 55.0,
        "t_charge_trigger_c": 50.0,
        "p_hp_elec_max_kw": 2.0,
        "p_aux_max_kw": 6.0,
        "pasteurization_enabled": True,
        "pasteurization_interval_hours": 24.0,
        "pasteurization_temp_c": 60.0,
        "pasteurization_hold_hours": 2.0,
        "pasteurization_scope": "all",
    }

    # Window spans t=19..23 (elapsed 20..24h). Two isolated 1h spikes >= 60 C at
    # t=19 and t=21 separated by a heavy draw at t=20 dropping bottom below 40 C.
    interrupted_load = [0.2] * 24
    interrupted_load[19] = 0.0
    interrupted_load[20] = 30.0
    interrupted_load[21] = 0.0
    interrupted_load[22] = 30.0
    interrupted_load[23] = 30.0

    res_noncontig = evaluate_stratified_tes_hp_system(
        {**common, "q_discharge_kw": interrupted_load}
    )
    window_bottom = res_noncontig["stratified"]["bottom_temp_c_series"][19:]
    assert window_bottom[0] >= 60.0 - 1e-6
    assert window_bottom[1] < 40.0
    assert window_bottom[2] >= 60.0 - 1e-6
    assert res_noncontig["energy_reconciled"] is True
    assert res_noncontig["pasteurization_cycles_scheduled"] == 1
    assert res_noncontig["pasteurization_cycles_completed"] == 0
    assert res_noncontig["pasteurization_compliant"] is False

    # Contiguous 2h hold after an earlier mid-window dip succeeds
    recovered_load = [0.2] * 24
    recovered_load[19] = 0.0
    recovered_load[20] = 30.0
    recovered_load[21] = 0.0
    recovered_load[22] = 0.0
    recovered_load[23] = 30.0

    res_contig = evaluate_stratified_tes_hp_system(
        {**common, "q_discharge_kw": recovered_load}
    )
    rec_bottom = res_contig["stratified"]["bottom_temp_c_series"][19:]
    assert rec_bottom[0] >= 60.0 - 1e-6
    assert rec_bottom[1] < 40.0
    assert rec_bottom[2] >= 60.0 - 1e-6
    assert rec_bottom[3] >= 60.0 - 1e-6
    assert res_contig["energy_reconciled"] is True
    assert res_contig["pasteurization_cycles_completed"] == 1
    assert res_contig["pasteurization_compliant"] is True


# ---------------------------------------------------------------------------
# 7. Full-Year 8,760h & 15-Minute MTU 35,040-Step Conservation Tests
# ---------------------------------------------------------------------------
def test_full_year_8760h_conservation_and_hp_system() -> None:
    """8,760-hour annual run conserves energy to < 1e-8 and proves seasonal COP uplift."""
    q_charge = [5.0 if 10 <= (h % 24) <= 15 else 0.0 for h in range(8760)]
    q_discharge = [
        2.5 if (6 <= (h % 24) <= 9 or 17 <= (h % 24) <= 21) else 0.4
        for h in range(8760)
    ]

    tank_res = simulate_stratified_tes_tank(
        {
            "num_nodes": 6,
            "volume_l": 600.0,
            "t_charge_c": 65.0,
            "t_return_c": 15.0,
            "q_charge_kw": q_charge,
            "q_discharge_kw": q_discharge,
            "dt_hours": 1.0,
        }
    )
    assert tank_res["num_steps"] == 8760
    assert tank_res["energy_reconciled"] is True
    assert tank_res["energy_balance_error_kwh"] < 1e-8

    hp_res = evaluate_stratified_tes_hp_system(
        {
            "num_nodes": 6,
            "volume_l": 600.0,
            "t_return_c": 15.0,
            "t_source_c": 8.0,
            "p_hp_elec_max_kw": 4.0,
            "p_aux_max_kw": 6.0,
            "q_discharge_kw": q_discharge,
            "pasteurization_enabled": True,
            "pasteurization_interval_hours": 168.0,
            "pasteurization_temp_c": 60.0,
            "pasteurization_hold_hours": 1.0,
        }
    )
    assert hp_res["num_steps"] == 8760
    assert hp_res["energy_reconciled"] is True
    assert hp_res["stratified_scop"] > hp_res["mixed_scop"]
    assert hp_res["electricity_savings_kwh"] > 0.0
    assert hp_res["pasteurization_cycles_scheduled"] == 52
    assert hp_res["pasteurization_compliant"] is True


def test_quarter_hourly_35040_step_exact_conservation() -> None:
    """35,040-step (15-min MTU full year) preserves exact First-Law conservation."""
    n_steps = 35_040
    q_charge = [6.0 if 40 <= (k % 96) < 60 else 0.0 for k in range(n_steps)]
    q_discharge = [
        3.0 if (24 <= (k % 96) < 36 or 72 <= (k % 96) < 88) else 0.3
        for k in range(n_steps)
    ]

    res = simulate_stratified_tes_tank(
        {
            "num_nodes": 6,
            "volume_l": 500.0,
            "t_charge_c": 60.0,
            "t_return_c": 15.0,
            "dt_hours": 0.25,
            "q_charge_kw": q_charge,
            "q_discharge_kw": q_discharge,
        }
    )
    assert res["num_steps"] == n_steps
    assert res["energy_reconciled"] is True
    assert res["energy_balance_error_kwh"] < 1e-8
    assert len(res["top_temp_c_series"]) == n_steps
    assert len(res["bottom_temp_c_series"]) == n_steps


# ---------------------------------------------------------------------------
# 8. Adversarial & Boundary Input Validation Tests
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "bad_params",
    [
        "not_a_dict",
        {"num_nodes": 0, "num_steps": 1},
        {"num_nodes": -3, "num_steps": 1},
        {"num_nodes": True, "num_steps": 1},
        {"num_nodes": 2.5, "num_steps": 1},
        {"volume_l": 0.0, "num_steps": 1},
        {"volume_l": -100.0, "num_steps": 1},
        {"volume_l": float("nan"), "num_steps": 1},
        {"volume_l": float("inf"), "num_steps": 1},
        {"volume_l": float("-inf"), "num_steps": 1},
        {"volume_l": True, "num_steps": 1},
        {"volume_m3": 0.5, "volume_l": 600.0, "num_steps": 1},
        {
            "volume_m3": 0.5,
            "height_m": 2.0,
            "height_to_diameter_ratio": 1.0,
            "num_steps": 1,
        },
        {"height_m": 0.0, "num_steps": 1},
        {"height_to_diameter_ratio": -1.0, "num_steps": 1},
        {"rho_kg_m3": 0.0, "num_steps": 1},
        {"cp_kj_kg_k": -4.18, "num_steps": 1},
        {"lambda_eff_w_m_k": -0.1, "num_steps": 1},
        {"u_loss_w_m2_k": -0.2, "num_steps": 1},
        {"dt_hours": 0.0, "num_steps": 1},
        {"t_min_c": 50.0, "t_max_c": 50.0, "num_steps": 1},
        {"t_min_c": 60.0, "t_max_c": 40.0, "num_steps": 1},
        {"t_dead_c": -273.15, "num_steps": 1},
        {"initial_temp_c": 45.0, "initial_node_temps_c": [45.0] * 6, "num_steps": 1},
        {"num_nodes": 4, "initial_node_temps_c": [45.0, 40.0], "num_steps": 1},
        {"q_charge_kw": []},
        {"q_charge_kw": "123"},
        {"q_charge_kw": [1.0, -0.5]},
        {"q_charge_kw": [1.0, float("nan")]},
        {"q_charge_kw": [1.0, True]},
        {"q_charge_kw": [1.0, 2.0], "q_discharge_kw": [1.0]},
        {"q_charge_kw": [1.0, 2.0], "num_steps": 5},
        {"q_charge_kw": [1.0, 2.0], "ambient_temp_c": [20.0]},
        {},  # Missing q_charge_kw, q_discharge_kw, and num_steps
    ],
)
def test_simulate_tank_rejects_invalid_inputs(bad_params: Any) -> None:
    with pytest.raises(ValueError):
        simulate_stratified_tes_tank(bad_params)


@pytest.mark.parametrize(
    "bad_params",
    [
        {},  # Missing load
        {"q_discharge_kw": [1.0], "load_kw": [1.0]},
        {"q_discharge_kw": [1.0], "eta_lorentz": 0.0},
        {"q_discharge_kw": [1.0], "eta_lorentz": 1.2},
        {"q_discharge_kw": [1.0], "eta_lorentz": True},
        {"q_discharge_kw": [1.0], "eta_aux": 0.0},
        {"q_discharge_kw": [1.0], "eta_aux": 1.05},
        {"q_discharge_kw": [1.0], "p_hp_elec_max_kw": 0.0},
        {"q_discharge_kw": [1.0], "p_aux_max_kw": -1.0},
        {"q_discharge_kw": [1.0], "t_return_c": 55.0, "t_charge_target_c": 55.0},
        {
            "q_discharge_kw": [1.0],
            "t_charge_trigger_c": 60.0,
            "t_charge_target_c": 55.0,
        },
        {"q_discharge_kw": [1.0], "cop_min": 0.5},
        {"q_discharge_kw": [1.0], "cop_min": 4.0, "cop_max": 3.0},
        {"q_discharge_kw": [1.0], "pasteurization_enabled": 1},
        {
            "q_discharge_kw": [1.0],
            "pasteurization_enabled": True,
            "pasteurization_temp_c": 55.0,
        },
        {
            "q_discharge_kw": [1.0],
            "pasteurization_enabled": True,
            "t_max_c": 65.0,
            "pasteurization_temp_c": 70.0,
        },
        {
            "q_discharge_kw": [1.0],
            "pasteurization_enabled": True,
            "pasteurization_interval_hours": 2.0,
            "pasteurization_hold_hours": 3.0,
        },
        {"q_discharge_kw": [1.0], "pasteurization_scope": "middle"},
    ],
)
def test_evaluate_hp_system_rejects_invalid_inputs(bad_params: Any) -> None:
    with pytest.raises(ValueError):
        evaluate_stratified_tes_hp_system(bad_params)


def test_consistent_dual_volume_and_height_inputs_and_zero_load_branches() -> None:
    """Validates consistent volume_m3+volume_l, height_m+HDR, and zero-load edge cases."""
    vol_m3 = 0.5
    hdr = 2.5
    diam = ((4.0 * vol_m3) / (math.pi * hdr)) ** (1.0 / 3.0)
    height_m = hdr * diam

    res = simulate_stratified_tes_tank(
        {
            "num_nodes": 4,
            "volume_m3": vol_m3,
            "volume_l": 500.0,
            "height_m": height_m,
            "height_to_diameter_ratio": hdr,
            "initial_temp_c": [50.0, 45.0, 40.0, 35.0],
            "ambient_temp_c": [20.0, 21.0, 19.0, 20.0],
            "t_ref_c": 10.0,
            "t_charge_c": [60.0, 60.0, 60.0, 60.0],
            "q_charge_kw": [0.0, 2.0, 0.0, 0.0],
            "num_steps": 4,
        }
    )
    assert res["energy_reconciled"] is True
    assert math.isclose(res["height_m"], height_m, rel_tol=1e-9)

    # Pure idle tank colder than ambient gains heat cleanly and reconciles
    res_cold_idle = simulate_stratified_tes_tank(
        {
            "num_nodes": 3,
            "initial_temp_c": 10.0,
            "ambient_temp_c": 25.0,
            "num_steps": 5,
        }
    )
    assert res_cold_idle["energy_reconciled"] is True
    assert res_cold_idle["total_ambient_loss_kwh"] < 0.0

    # Zero-load HP system where tank stays above trigger (SCOP == 0.0, reconciled)
    res_hp_idle = evaluate_stratified_tes_hp_system(
        {
            "num_nodes": 4,
            "initial_temp_c": 55.0,
            "u_loss_w_m2_k": 0.0,
            "q_discharge_kw": [0.0, 0.0, 0.0],
            "pasteurization_enabled": False,
        }
    )
    assert res_hp_idle["energy_reconciled"] is True
    assert res_hp_idle["stratified_scop"] == 0.0
    assert res_hp_idle["cop_uplift_pct"] == 0.0
