"""Comprehensive unit, physics, LP-oracle, fuzz, and purity tests for HRS engine."""

from __future__ import annotations

import ast
import copy
import math
import pathlib
import random
from typing import Any

import pytest
from scipy.optimize import linprog  # type: ignore[import-untyped]

from app.services.calculations import hydrogen_refueling_station as hrs
from app.services.calculations.hydrogen_refueling_station import (
    AFIR_ART6_MIN_DAILY_CAPACITY_KG,
    AFIR_ART6_REQUIRED_PRESSURE_BAR,
    H2_ABEL_NOBLE_COVOLUME_M3_PER_KG,
    H2_CP_J_PER_KG_K,
    RFNBO_MAX_CARBON_INTENSITY_KG_CO2E_PER_KG_H2,
    SAE_J2601_T20_PRECOOL_TEMP_C,
    SAE_J2601_T40_PRECOOL_TEMP_C,
    calculate_hydrogen_refueling_station,
    compute_compression_work_kwh_per_kg,
    compute_precooling_energy_kwh_per_kg,
    hydrogen_compressibility_z,
    hydrogen_density_kg_per_m3,
    hydrogen_joule_thomson_delta_t_k,
    hydrogen_pressure_bar,
    optimize_electrolyser_dispatch,
    simulate_cascade_dispensing,
)

# ---------------------------------------------------------------------------
# Independent Dense SciPy HiGHS LP Oracle for Dispatch Cross-Checking
# ---------------------------------------------------------------------------


def _solve_dispatch_lp_oracle(params: dict[str, Any]) -> tuple[float, list[float]]:
    """Build and solve the exact dispatch LP independently with SciPy HiGHS.

    Variables per step t in {0..T-1} (8 per step, ordered by merit-order sources a <= b):
        0: m_nom_a_t    in [0, m1_a_cap_t]
        1: m_nom_b_t    in [0, m1_b_cap_t]
        2: m_ov_a_t     in [0, m2_a_cap_t]
        3: m_ov_b_t     in [0, m2_b_cap_t]
        4: e_a_t        in [0, e_a_cap_t]
        5: e_b_t        in [0, e_b_cap_t]
        6: u_t          in [0, demand_t]
        7: s_{t+1}      in [s_min, s_max] (terminal step in [s_term_min, s_term_max])
    """
    demand: list[float] = [float(x) for x in params["demand_kg"]]
    n_steps = len(demand)
    grid_prices: list[float] = [
        float(x) for x in params["electricity_price_eur_per_kwh"]
    ]
    pv_kw_raw = params.get("pv_generation_kw")
    pv_kw: list[float] = (
        [0.0] * n_steps if pv_kw_raw is None else [float(x) for x in pv_kw_raw]
    )
    pv_price_raw = params.get("pv_opportunity_price_eur_per_kwh", 0.0)
    pv_prices: list[float] = (
        [float(pv_price_raw)] * n_steps
        if isinstance(pv_price_raw, (int, float))
        else [float(x) for x in pv_price_raw]
    )
    dt_raw = params.get("dt_hours", 1.0)
    dt_series: list[float] = (
        [float(dt_raw)] * n_steps
        if isinstance(dt_raw, (int, float))
        else [float(x) for x in dt_raw]
    )

    el_max_kw = float(params["electrolyser_max_power_kw"])
    el_min_frac = float(params.get("electrolyser_min_load_fraction", 0.0))
    el_sec_nom = float(params.get("electrolyser_sec_nominal_kwh_per_kg", 52.0))
    el_sec_ov = float(params.get("electrolyser_sec_overload_kwh_per_kg", el_sec_nom))
    ov_thresh = float(params.get("overload_threshold_fraction", 0.75))
    ov_deg = float(params.get("overload_degradation_eur_per_kg", 0.0))
    comp_sec = float(params.get("compression_sec_kwh_per_kg", 0.0))
    var_cost = float(params.get("variable_om_and_water_eur_per_kg", 0.0))
    grid_cap_kw = params.get("grid_import_cap_kw")

    s_min = float(params.get("storage_min_kg", 0.0))
    s_max = float(params["storage_max_kg"])
    s_init = float(params.get("storage_initial_kg", s_min))
    s_term_min = (
        s_min
        if params.get("storage_terminal_min_kg") is None
        else float(params["storage_terminal_min_kg"])
    )
    s_term_max = (
        s_max
        if params.get("storage_terminal_max_kg") is None
        else float(params["storage_terminal_max_kg"])
    )
    eta_chg = float(params.get("charge_efficiency", 1.0))
    eta_dis = float(params.get("discharge_efficiency", 1.0))
    ret_per_h = float(params.get("storage_retention_per_hour", 1.0))
    short_pen = float(params.get("shortage_penalty_eur_per_kg", 100.0))

    sec_nom = el_sec_nom + comp_sec
    sec_ov = el_sec_ov + comp_sec

    stride = 8
    n_vars = stride * n_steps
    c = [0.0] * n_vars
    bounds: list[tuple[float, float]] = []

    a_eq: list[list[float]] = []
    b_eq: list[float] = []
    a_ub: list[list[float]] = []
    b_ub: list[float] = []

    for t in range(n_steps):
        base = stride * t
        dt = dt_series[t]
        max_el_kwh = el_max_kw * dt
        m_nom_cap = (max_el_kwh * ov_thresh) / el_sec_nom
        m_ov_cap = (max_el_kwh * (1.0 - ov_thresh)) / el_sec_ov
        m_min = (m_nom_cap + m_ov_cap) * el_min_frac
        pv_kwh = pv_kw[t] * dt
        max_need = m_nom_cap * sec_nom + m_ov_cap * sec_ov
        g_cap_kwh = max_need + 1.0 if grid_cap_kw is None else float(grid_cap_kw) * dt

        if pv_prices[t] <= grid_prices[t]:
            p_a, e_a_cap = pv_prices[t], pv_kwh
            p_b, e_b_cap = grid_prices[t], g_cap_kwh
        else:
            p_a, e_a_cap = grid_prices[t], g_cap_kwh
            p_b, e_b_cap = pv_prices[t], pv_kwh

        sec_ov_a = sec_ov if p_a >= 0.0 else sec_nom
        sec_ov_b = sec_ov if p_b >= 0.0 else sec_nom

        m1_a_cap = min(m_nom_cap, e_a_cap / sec_nom)
        m1_b_cap = max(0.0, m_nom_cap - m1_a_cap)
        rem_a_after_m1 = max(0.0, e_a_cap - m1_a_cap * sec_nom)
        m2_a_cap = min(m_ov_cap, rem_a_after_m1 / sec_ov_a)
        m2_b_cap = max(0.0, m_ov_cap - m2_a_cap)

        # Objective coefficients
        c[base + 0] = var_cost
        c[base + 1] = var_cost
        c[base + 2] = var_cost + ov_deg
        c[base + 3] = var_cost + ov_deg
        c[base + 4] = p_a
        c[base + 5] = p_b
        c[base + 6] = short_pen
        c[base + 7] = 0.0

        s_lo_t = s_term_min if t == n_steps - 1 else s_min
        s_hi_t = s_term_max if t == n_steps - 1 else s_max

        bounds.extend(
            [
                (0.0, m1_a_cap),
                (0.0, m1_b_cap),
                (0.0, m2_a_cap),
                (0.0, m2_b_cap),
                (0.0, e_a_cap),
                (0.0, e_b_cap),
                (0.0, demand[t]),
                (s_lo_t, s_hi_t),
            ]
        )

        # Equality 1a & 1b: per-source energy balances
        row_ea = [0.0] * n_vars
        row_ea[base + 0] = -sec_nom
        row_ea[base + 2] = -sec_ov_a
        row_ea[base + 4] = 1.0
        a_eq.append(row_ea)
        b_eq.append(0.0)

        row_eb = [0.0] * n_vars
        row_eb[base + 1] = -sec_nom
        row_eb[base + 3] = -sec_ov_b
        row_eb[base + 5] = 1.0
        a_eq.append(row_eb)
        b_eq.append(0.0)

        # Equality 2: storage mass balance s_{t+1} - gamma_t * s_t - eta_chg*(m1+m2) - u/eta_dis = -d/eta_dis
        gamma_t = ret_per_h**dt
        row_s = [0.0] * n_vars
        row_s[base + 7] = 1.0
        row_s[base + 0] = -eta_chg
        row_s[base + 1] = -eta_chg
        row_s[base + 2] = -eta_chg
        row_s[base + 3] = -eta_chg
        row_s[base + 6] = -1.0 / eta_dis
        rhs_s = -demand[t] / eta_dis
        if t == 0:
            rhs_s += gamma_t * s_init
        else:
            row_s[stride * (t - 1) + 7] = -gamma_t
        a_eq.append(row_s)
        b_eq.append(rhs_s)

        # Inequality: -(m_nom + m_ov) <= -m_min
        if m_min > 0.0:
            row_min = [0.0] * n_vars
            row_min[base + 0] = -1.0
            row_min[base + 1] = -1.0
            row_min[base + 2] = -1.0
            row_min[base + 3] = -1.0
            a_ub.append(row_min)
            b_ub.append(-m_min)

    res = linprog(
        c,
        A_ub=a_ub if a_ub else None,
        b_ub=b_ub if b_ub else None,
        A_eq=a_eq,
        b_eq=b_eq,
        bounds=bounds,
        method="highs",
        options={
            "primal_feasibility_tolerance": 1e-10,
            "dual_feasibility_tolerance": 1e-10,
        },
    )
    assert res.success, f"SciPy HiGHS oracle failed: {res.message}"
    soc = [s_init] + [float(res.x[stride * t + 7]) for t in range(n_steps)]
    return float(res.fun), soc


# ---------------------------------------------------------------------------
# 1. Real-Gas Hydrogen Thermodynamics, Compression & SAE J2601 Pre-Cooling
# ---------------------------------------------------------------------------


def test_real_gas_compressibility_accuracy_and_monotonicity() -> None:
    """Verify Abel-Noble Z(P, T) matches reference H2 values and monotonicity."""
    z_1 = hydrogen_compressibility_z(1.0, 298.15)
    z_700 = hydrogen_compressibility_z(700.0, 298.15)
    assert math.isclose(z_1, 1.000625, rel_tol=1e-3)
    assert 1.42 <= z_700 <= 1.46  # ~1.438 at 700 bar, 298.15 K

    # Monotonically increasing with pressure across 1..1000 bar for all T in 220..360 K
    for temp_k in (220.0, 233.15, 273.15, 298.15, 330.0, 360.0):
        pressures = [1.0, 30.0, 100.0, 300.0, 500.0, 700.0, 900.0, 1000.0]
        zs = [hydrogen_compressibility_z(p, temp_k) for p in pressures]
        assert all(z > 1.0 for z in zs)
        assert all(zs[i] < zs[i + 1] for i in range(len(zs) - 1))

    # Monotonically decreasing with temperature at fixed positive pressure
    for p_bar in (30.0, 350.0, 700.0, 950.0):
        temps = [220.0, 250.0, 298.15, 330.0, 360.0]
        zs = [hydrogen_compressibility_z(p_bar, t) for t in temps]
        assert all(zs[i] > zs[i + 1] for i in range(len(zs) - 1))


def test_eos_density_and_pressure_exact_roundtrip() -> None:
    """Verify closed-form Abel-Noble pressure <-> density inversion to machine precision."""
    assert hydrogen_density_kg_per_m3(0.0, 298.15) == 0.0
    volume_m3 = 12.5
    for temp_k in (233.15, 298.15, 340.0):
        for p_bar in (1.0, 30.0, 300.0, 500.0, 700.0, 950.0, 1000.0):
            rho = hydrogen_density_kg_per_m3(p_bar, temp_k)
            mass_kg = rho * volume_m3
            p_rec = hydrogen_pressure_bar(mass_kg, volume_m3, temp_k)
            assert math.isclose(p_rec, p_bar, rel_tol=1e-12, abs_tol=1e-12)

    # Mass exceeding excluded-volume packing limit V / b must raise
    with pytest.raises(ValueError, match="excluded-volume"):
        hydrogen_pressure_bar(
            volume_m3 / H2_ABEL_NOBLE_COVOLUME_M3_PER_KG, volume_m3, 298.15
        )


def test_joule_thomson_inversion_heating() -> None:
    """Verify positive JT heating during H2 throttling and rejection of compression."""
    assert hydrogen_joule_thomson_delta_t_k(300.0, 300.0) == 0.0
    dt_k = hydrogen_joule_thomson_delta_t_k(900.0, 350.0)
    expected = (H2_ABEL_NOBLE_COVOLUME_M3_PER_KG * 550.0 * 100_000.0) / H2_CP_J_PER_KG_K
    assert math.isclose(dt_k, expected, rel_tol=1e-12)
    assert 25.0 <= dt_k <= 35.0

    with pytest.raises(ValueError, match="must be <="):
        hydrogen_joule_thomson_delta_t_k(300.0, 700.0)


def test_multistage_compression_physics_and_intercooling_benefit() -> None:
    """Verify multi-stage compression work realism, monotonicity, and intercooling savings."""
    zero = compute_compression_work_kwh_per_kg(30.0, 30.0, stages=3)
    assert zero["specific_electrical_work_kwh_per_kg"] == 0.0
    assert zero["intercooling_heat_rejected_kwh_per_kg"] == 0.0

    lp = compute_compression_work_kwh_per_kg(30.0, 300.0, stages=2)
    mp = compute_compression_work_kwh_per_kg(30.0, 500.0, stages=3)
    hp = compute_compression_work_kwh_per_kg(30.0, 900.0, stages=4)

    assert 1.1 <= lp["specific_electrical_work_kwh_per_kg"] <= 1.8
    assert 1.5 <= mp["specific_electrical_work_kwh_per_kg"] <= 2.3
    assert 2.0 <= hp["specific_electrical_work_kwh_per_kg"] <= 3.1
    assert (
        lp["specific_electrical_work_kwh_per_kg"]
        < mp["specific_electrical_work_kwh_per_kg"]
        < hp["specific_electrical_work_kwh_per_kg"]
    )
    assert hp["intercooling_heat_rejected_kwh_per_kg"] > 0.0

    # Multi-stage intercooled compression uses strictly less work than single-stage
    one_stage = compute_compression_work_kwh_per_kg(30.0, 900.0, stages=1)
    two_stage = compute_compression_work_kwh_per_kg(30.0, 900.0, stages=2)
    four_stage = compute_compression_work_kwh_per_kg(30.0, 900.0, stages=4)
    assert one_stage["intercooling_heat_rejected_kwh_per_kg"] == 0.0
    assert (
        four_stage["specific_electrical_work_kwh_per_kg"]
        < two_stage["specific_electrical_work_kwh_per_kg"]
        < one_stage["specific_electrical_work_kwh_per_kg"]
    )

    # Higher efficiency reduces electrical work; custom intercooler temp works
    eff_hi = compute_compression_work_kwh_per_kg(
        30.0,
        900.0,
        stages=4,
        isentropic_efficiency=0.85,
        mechanical_efficiency=0.95,
        intercooler_outlet_temp_k=305.0,
    )
    assert (
        eff_hi["specific_electrical_work_kwh_per_kg"]
        < four_stage["specific_electrical_work_kwh_per_kg"]
    )

    with pytest.raises(ValueError, match="must be >="):
        compute_compression_work_kwh_per_kg(500.0, 300.0)


def test_sae_j2601_precooling_chiller_and_ambient_cop() -> None:
    """Verify SAE J2601 T40/T20/ambient precooling, JT enthalpy, and COP behavior."""
    h70_mild = compute_precooling_energy_kwh_per_kg(
        900.0, 500.0, ambient_temp_c=20.0, precool_temp_c=SAE_J2601_T40_PRECOOL_TEMP_C
    )
    h70_hot = compute_precooling_energy_kwh_per_kg(
        900.0, 500.0, ambient_temp_c=40.0, precool_temp_c=SAE_J2601_T40_PRECOOL_TEMP_C
    )
    h35_t20 = compute_precooling_energy_kwh_per_kg(
        500.0, 250.0, ambient_temp_c=20.0, precool_temp_c=SAE_J2601_T20_PRECOOL_TEMP_C
    )
    h35_amb = compute_precooling_energy_kwh_per_kg(
        500.0, 250.0, ambient_temp_c=20.0, precool_temp_c=None
    )

    assert h70_mild["jt_heating_kwh_th_per_kg"] > 0.0
    assert h70_mild["sensible_cooling_kwh_th_per_kg"] > 0.0
    assert math.isclose(
        h70_mild["total_cooling_kwh_th_per_kg"],
        h70_mild["sensible_cooling_kwh_th_per_kg"]
        + h70_mild["jt_heating_kwh_th_per_kg"],
        rel_tol=1e-12,
    )
    assert 0.2 <= h70_mild["electrical_energy_kwh_per_kg"] <= 0.6

    # Hotter ambient reduces COP and increases electrical chiller demand
    assert h70_hot["chiller_cop"] < h70_mild["chiller_cop"]
    assert (
        h70_hot["electrical_energy_kwh_per_kg"]
        > h70_mild["electrical_energy_kwh_per_kg"]
    )

    # H35 T20 requires less chiller electricity than H70 T40
    assert (
        h35_t20["electrical_energy_kwh_per_kg"]
        < h70_mild["electrical_energy_kwh_per_kg"]
    )
    # Uncooled ambient dispensing uses zero electrical chiller work but reports JT delta-T
    assert h35_amb["electrical_energy_kwh_per_kg"] == 0.0
    assert h35_amb["jt_temperature_rise_k"] > 0.0

    # Sub-zero ambient colder than target with zero pressure drop -> zero electrical load
    cold = compute_precooling_energy_kwh_per_kg(
        300.0,
        300.0,
        ambient_temp_c=-30.0,
        precool_temp_c=-20.0,
        evaporator_approach_k=0.0,
        condenser_approach_k=0.0,
    )
    assert cold["electrical_energy_kwh_per_kg"] == 0.0
    assert cold["chiller_cop"] == 6.0  # hits max_cop when lift <= 1 K


# ---------------------------------------------------------------------------
# 2. Multi-Bank Cascade Dispensing (LP -> MP -> HP)
# ---------------------------------------------------------------------------


def test_cascade_sequential_lp_mp_hp_switching_and_mass_conservation() -> None:
    """Verify H35 draws from LP/MP while H70 cascades LP -> MP -> HP with exact mass balance."""
    banks = [
        {
            "name": "lp",
            "min_pressure_bar": 50.0,
            "max_pressure_bar": 300.0,
            "volume_m3": 20.0,
            "initial_pressure_bar": 290.0,
            "compression_stages": 2,
        },
        {
            "name": "mp",
            "min_pressure_bar": 100.0,
            "max_pressure_bar": 500.0,
            "volume_m3": 14.0,
            "initial_pressure_bar": 490.0,
            "compression_stages": 3,
        },
        {
            "name": "hp",
            "min_pressure_bar": 200.0,
            "max_pressure_bar": 900.0,
            "volume_m3": 10.0,
            "initial_pressure_bar": 890.0,
            "compression_stages": 4,
        },
    ]

    # Pure H35 fill should be fully served by LP + MP without touching HP
    res_h35 = simulate_cascade_dispensing(
        {
            "h35_demand_kg": [40.0],
            "h70_demand_kg": [0.0],
            "h2_supply_kg": [0.0],
            "cascade_banks": banks,
            "delta_p_min_bar": 20.0,
        }
    )
    assert math.isclose(
        res_h35["summary"]["total_dispensed_h35_kg"], 40.0, abs_tol=1e-9
    )
    assert res_h35["bank_dispensed_kg"]["lp"] > 0.0
    assert res_h35["bank_dispensed_kg"]["mp"] > 0.0
    assert res_h35["bank_dispensed_kg"]["hp"] == 0.0
    assert abs(res_h35["summary"]["mass_balance_residual_kg"]) < 1e-11

    # Pure H70 fill should cascade LP -> MP -> HP sequentially
    res_h70 = simulate_cascade_dispensing(
        {
            "h35_demand_kg": [0.0],
            "h70_demand_kg": [60.0],
            "h2_supply_kg": [0.0],
            "cascade_banks": banks,
            "delta_p_min_bar": 20.0,
        }
    )
    assert math.isclose(
        res_h70["summary"]["total_dispensed_h70_kg"], 60.0, abs_tol=1e-9
    )
    assert res_h70["bank_dispensed_kg"]["lp"] > 0.0
    assert res_h70["bank_dispensed_kg"]["mp"] > 0.0
    assert res_h70["bank_dispensed_kg"]["hp"] > 0.0
    assert math.isclose(
        math.fsum(res_h70["bank_dispensed_share"].values()), 1.0, abs_tol=1e-12
    )
    assert abs(res_h70["summary"]["mass_balance_residual_kg"]) < 1e-11


def test_cascade_refill_priorities_dispenser_caps_and_retention() -> None:
    """Verify dispenser caps, unserved demand, hp_first vs lp_first, and curtailment."""
    banks = [
        {
            "name": "lp",
            "min_pressure_bar": 50.0,
            "max_pressure_bar": 300.0,
            "usable_capacity_kg": 100.0,
            "initial_fill_fraction": 0.2,
        },
        {
            "name": "mp",
            "min_pressure_bar": 100.0,
            "max_pressure_bar": 500.0,
            "usable_capacity_kg": 100.0,
            "initial_fill_fraction": 0.2,
        },
        {
            "name": "hp",
            "min_pressure_bar": 200.0,
            "max_pressure_bar": 900.0,
            "usable_capacity_kg": 100.0,
            "initial_fill_fraction": 0.2,
        },
    ]

    # Compare hp_first vs lp_first on back-to-back H70 burst with limited supply
    common: dict[str, Any] = {
        "h35_demand_kg": [0.0, 0.0, 0.0],
        "h70_demand_kg": [45.0, 45.0, 45.0],
        "h2_supply_kg": [50.0, 50.0, 300.0],
        "cascade_banks": banks,
        "h70_dispenser_capacity_kg_per_h": 40.0,
        "charge_efficiency": 0.98,
        "discharge_efficiency": 0.99,
        "storage_retention_per_hour": 0.999,
    }
    res_hp = simulate_cascade_dispensing({**common, "refill_priority": "hp_first"})
    res_lp = simulate_cascade_dispensing({**common, "refill_priority": "lp_first"})

    # Dispenser cap of 40 kg/h leaves >= 5 kg/h unserved each step
    assert res_hp["summary"]["total_unserved_h70_kg"] >= 15.0 - 1e-9
    # hp_first protects HP pressure better than lp_first
    assert res_hp["bank_pressure_bar"]["hp"][1] > res_lp["bank_pressure_bar"]["hp"][1]
    assert res_hp["summary"]["total_curtailed_supply_kg"] > 0.0
    assert res_hp["summary"]["total_retention_loss_kg"] > 0.0
    assert abs(res_hp["summary"]["mass_balance_residual_kg"]) < 1e-10
    assert abs(res_lp["summary"]["mass_balance_residual_kg"]) < 1e-10


def test_cascade_h35_only_and_zero_dispenser_cap() -> None:
    """Verify H35-only invocation (omitting h70_demand_kg) and zero dispenser cap."""
    res = simulate_cascade_dispensing(
        {
            "h35_demand_kg": [25.0, 0.0],
            "h2_supply_kg": [10.0, 10.0],
            "h35_dispenser_capacity_kg_per_h": 0.0,
            "h35_precool_temp_c": None,
            "h70_precool_temp_c": None,
        }
    )
    assert res["summary"]["total_dispensed_kg"] == 0.0
    assert res["summary"]["total_unserved_h35_kg"] == 25.0
    assert res["summary"]["average_h35_dispenser_utilization"] == 0.0
    assert abs(res["summary"]["mass_balance_residual_kg"]) < 1e-11


# ---------------------------------------------------------------------------
# 3. Exact Optimal Electrolyser Dispatch vs Independent SciPy HiGHS LP Oracle
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("trial_seed", list(range(80)))
def test_dispatch_matches_scipy_highs_lp_oracle_across_80_randomized_trials(
    trial_seed: int,
) -> None:
    """Cross-check exact O(T log T) Slope Trick DP vs dense SciPy HiGHS LP to < 1e-9 EUR."""
    rng = random.Random(289_000 + trial_seed)
    n_steps = rng.randint(4, 36)

    # Mix variable dt_hours, constant prices (ties), negative EPEX prices, PV, caps, retention
    variable_dt = (trial_seed % 3) == 0
    dt_hours: float | list[float] = (
        [rng.choice([0.25, 0.5, 1.0, 1.5]) for _ in range(n_steps)]
        if variable_dt
        else rng.choice([0.25, 0.5, 1.0])
    )
    dt_list = [dt_hours] * n_steps if isinstance(dt_hours, float) else dt_hours

    # Include negative prices in half the trials, tied/flat prices in 1/4 of trials
    price_mode = trial_seed % 4
    if price_mode == 0:
        grid_prices = [rng.uniform(-0.12, 0.30) for _ in range(n_steps)]
    elif price_mode == 1:
        palette = [-0.04, 0.0, 0.08, 0.08, 0.20]
        grid_prices = [rng.choice(palette) for _ in range(n_steps)]
    elif price_mode == 2:
        grid_prices = [0.12] * n_steps  # pure flat-slope tie stress test
    else:
        grid_prices = [rng.uniform(0.01, 0.35) for _ in range(n_steps)]

    pv_kw = [
        0.0 if rng.random() < 0.35 else rng.uniform(50.0, 1_800.0)
        for _ in range(n_steps)
    ]
    pv_opp: float | list[float] = (
        0.0 if (trial_seed % 2 == 0) else rng.uniform(0.0, 0.06)
    )

    el_max_kw = rng.uniform(1_000.0, 4_000.0)
    el_sec_nom = rng.uniform(48.0, 55.0)
    el_sec_ov = el_sec_nom + rng.uniform(0.0, 8.0)
    ov_thresh = rng.uniform(0.4, 0.95)
    ov_deg = 0.0 if (trial_seed % 2 == 0) else rng.uniform(0.05, 0.8)
    comp_sec = rng.uniform(0.0, 3.0)
    var_cost = rng.uniform(0.0, 0.5)

    # Occasional non-zero minimum load (kept safely below grid/storage bounds)
    el_min_frac = 0.0 if (trial_seed % 5 != 0) else rng.uniform(0.02, 0.08)

    # Occasional tight grid cap (always sufficient for min load)
    sec_max_est = el_sec_ov + comp_sec
    min_req_kw = el_max_kw * (sec_max_est / el_sec_nom) * el_min_frac + 10.0
    grid_cap_kw: float | None = (
        None
        if (trial_seed % 3 == 0)
        else max(min_req_kw, rng.uniform(0.5, 1.3) * el_max_kw)
    )

    eta_chg = 1.0 if (trial_seed % 3 == 0) else rng.uniform(0.92, 0.995)
    eta_dis = 1.0 if (trial_seed % 4 == 0) else rng.uniform(0.93, 0.995)
    ret_per_h = 1.0 if (trial_seed % 3 != 1) else rng.uniform(0.985, 0.999)

    s_min = rng.uniform(0.0, 40.0)
    s_span = rng.uniform(120.0, 900.0)
    s_max = s_min + s_span
    s_init = rng.uniform(s_min + 0.1 * s_span, s_max - 0.1 * s_span)

    # Demand scaled to be mostly servable, with occasional bursts triggering shortage slack
    burst = trial_seed % 7 == 0
    max_prod_rate_kg_h = el_max_kw / el_sec_nom
    demand = [
        rng.uniform(0.0, (1.6 if burst else 0.9) * max_prod_rate_kg_h * dt_list[t])
        for t in range(n_steps)
    ]

    # Terminal storage constraints (none / lower / upper / narrow window)
    # Keep feasible when min_load is active by testing terminal bounds when el_min_frac == 0
    term_mode = trial_seed % 5
    s_term_min: float | None = None
    s_term_max: float | None = None
    if el_min_frac == 0.0 and not burst and ret_per_h == 1.0:
        if term_mode == 1:
            s_term_min = s_init
        elif term_mode == 2:
            s_term_max = s_init
        elif term_mode == 3:
            s_term_min = s_min + 0.25 * s_span
            s_term_max = s_min + 0.75 * s_span
        elif term_mode == 4:
            # Equality terminal constraint (achievable since demand has shortage slack and
            # storage can reach s_min + 0.3 * s_span whenever total prod capacity permits)
            total_prod_cap = math.fsum(
                (el_max_kw * dt_list[t] / el_sec_nom) * eta_chg for t in range(n_steps)
            )
            if grid_cap_kw is None and total_prod_cap > s_span:
                target = s_min + 0.35 * s_span
                s_term_min = target
                s_term_max = target

    params: dict[str, Any] = {
        "demand_kg": demand,
        "electricity_price_eur_per_kwh": grid_prices,
        "pv_generation_kw": pv_kw,
        "pv_opportunity_price_eur_per_kwh": pv_opp,
        "dt_hours": dt_hours,
        "electrolyser_max_power_kw": el_max_kw,
        "electrolyser_min_load_fraction": el_min_frac,
        "electrolyser_sec_nominal_kwh_per_kg": el_sec_nom,
        "electrolyser_sec_overload_kwh_per_kg": el_sec_ov,
        "overload_threshold_fraction": ov_thresh,
        "overload_degradation_eur_per_kg": ov_deg,
        "compression_sec_kwh_per_kg": comp_sec,
        "variable_om_and_water_eur_per_kg": var_cost,
        "grid_import_cap_kw": grid_cap_kw,
        "storage_min_kg": s_min,
        "storage_max_kg": s_max,
        "storage_initial_kg": s_init,
        "storage_terminal_min_kg": s_term_min,
        "storage_terminal_max_kg": s_term_max,
        "charge_efficiency": eta_chg,
        "discharge_efficiency": eta_dis,
        "storage_retention_per_hour": ret_per_h,
        "shortage_penalty_eur_per_kg": rng.uniform(40.0, 200.0),
    }

    dp_res = optimize_electrolyser_dispatch(params)
    lp_cost, _ = _solve_dispatch_lp_oracle(params)

    assert abs(dp_res["total_cost_eur"] - lp_cost) < 1e-9, (
        f"seed={trial_seed}: DP={dp_res['total_cost_eur']:.12f} vs "
        f"LP={lp_cost:.12f}, diff={abs(dp_res['total_cost_eur'] - lp_cost):.3e}"
    )

    # Verify exact primal feasibility of the DP trajectory
    soc = dp_res["storage_soc_kg"]
    assert len(soc) == n_steps + 1
    assert math.isclose(soc[0], s_init, abs_tol=1e-12)
    for t in range(n_steps):
        assert s_min - 1e-9 <= soc[t + 1] <= s_max + 1e-9
        gamma_t = ret_per_h ** dt_list[t]
        expected_s = (
            gamma_t * soc[t]
            + eta_chg * dp_res["h2_produced_kg"][t]
            - (demand[t] - dp_res["unserved_h2_kg"][t]) / eta_dis
        )
        assert math.isclose(soc[t + 1], expected_s, abs_tol=1e-8)
        assert dp_res["pv_used_kwh"][t] <= pv_kw[t] * dt_list[t] + 1e-8
        if grid_cap_kw is not None:
            assert dp_res["grid_import_kwh"][t] <= grid_cap_kw * dt_list[t] + 1e-8
    if s_term_min is not None:
        assert soc[-1] >= s_term_min - 1e-8
    if s_term_max is not None:
        assert soc[-1] <= s_term_max + 1e-8


def test_dispatch_negative_price_charges_storage_and_earns_revenue() -> None:
    """Verify negative EPEX prices trigger full-rate storage charging and net negative cost."""
    res = optimize_electrolyser_dispatch(
        {
            "demand_kg": [0.0, 0.0, 40.0, 40.0],
            "electricity_price_eur_per_kwh": [-0.10, -0.05, 0.25, 0.30],
            "electrolyser_max_power_kw": 3_000.0,
            "electrolyser_sec_nominal_kwh_per_kg": 50.0,
            "electrolyser_sec_overload_kwh_per_kg": 55.0,
            "storage_min_kg": 0.0,
            "storage_max_kg": 200.0,
            "storage_initial_kg": 0.0,
        }
    )
    assert res["total_cost_eur"] < 0.0
    assert res["h2_produced_kg"][0] > 50.0
    assert res["h2_produced_kg"][2] == 0.0
    assert res["h2_produced_kg"][3] == 0.0
    assert res["summary"]["total_unserved_h2_kg"] == 0.0


def test_dispatch_infeasible_storage_and_terminal_constraints_raise() -> None:
    """Verify infeasible minimum load or terminal bounds raise ValueError."""
    # Minimum load forces overflow above storage_max_kg
    with pytest.raises(ValueError, match="Infeasible storage dispatch"):
        optimize_electrolyser_dispatch(
            {
                "demand_kg": [0.0, 0.0],
                "electricity_price_eur_per_kwh": [0.10, 0.10],
                "electrolyser_max_power_kw": 5_000.0,
                "electrolyser_min_load_fraction": 0.8,
                "storage_min_kg": 0.0,
                "storage_max_kg": 10.0,
                "storage_initial_kg": 5.0,
            }
        )

    # Unreachable terminal inventory target
    with pytest.raises(ValueError, match="Infeasible terminal storage"):
        optimize_electrolyser_dispatch(
            {
                "demand_kg": [0.0],
                "electricity_price_eur_per_kwh": [0.10],
                "electrolyser_max_power_kw": 500.0,
                "storage_min_kg": 0.0,
                "storage_max_kg": 1_000.0,
                "storage_initial_kg": 0.0,
                "storage_terminal_min_kg": 500.0,
            }
        )

    # Grid cap below electrolyser minimum load power
    with pytest.raises(ValueError, match="insufficient for minimum"):
        optimize_electrolyser_dispatch(
            {
                "demand_kg": [0.0],
                "electricity_price_eur_per_kwh": [0.10],
                "electrolyser_max_power_kw": 2_000.0,
                "electrolyser_min_load_fraction": 0.5,
                "grid_import_cap_kw": 100.0,
                "storage_max_kg": 500.0,
            }
        )


# ---------------------------------------------------------------------------
# 4. Integrated HRS Station Engine: AFIR Art. 6, RFNBO, LCOH & Baseline Delta
# ---------------------------------------------------------------------------


def _make_standard_station_params(n_hours: int = 24) -> dict[str, Any]:
    """Create a realistic 24h European corridor HRS scenario."""
    h35: list[float] = []
    h70: list[float] = []
    prices: list[float] = []
    pv: list[float] = []
    amb: list[float] = []
    for h in range(n_hours):
        hod = h % 24
        # Heavy-duty daytime fleet peak
        h35.append(18.0 if 7 <= hod <= 18 else 4.0)
        h70.append(35.0 if 7 <= hod <= 19 else 8.0)
        # Duck-curve EPEX spot prices with midday negative-price trough
        if 11 <= hod <= 14:
            prices.append(-0.02)
        elif 17 <= hod <= 21:
            prices.append(0.24)
        else:
            prices.append(0.08)
        # Midday PV bell curve (3 MWp on-site array)
        pv.append(
            max(0.0, 3_000.0 * math.sin(math.pi * (hod - 6) / 12.0))
            if 6 <= hod <= 18
            else 0.0
        )
        amb.append(15.0 + 10.0 * math.sin(math.pi * (hod - 6) / 12.0))

    return {
        "h35_demand_kg": h35,
        "h70_demand_kg": h70,
        "electricity_price_eur_per_kwh": prices,
        "pv_generation_kw": pv,
        "ambient_temp_c": amb,
        "electrolyser_max_power_kw": 3_000.0,
        "grid_emission_factor_kg_co2e_per_kwh": 0.15,
        "total_capex_eur": 6_500_000.0,
        "discount_rate": 0.06,
        "lifetime_years": 15.0,
    }


def test_integrated_station_afir_rfnbo_lcoh_and_baseline_delta() -> None:
    """Verify full HRS calculation, exact LCOH decomposition, AFIR/RFNBO, and savings."""
    params = _make_standard_station_params(48)
    snapshot = copy.deepcopy(params)
    res = calculate_hydrogen_refueling_station(params)

    # Caller input immutability
    assert params == snapshot

    # AFIR Art. 6 compliance: 3 MW electrolyser (~1,320 kg/day) + 900 bar HP bank + 120 kg/h H70 dispenser
    comp = res["compliance"]
    assert comp["afir_art6_min_daily_capacity_kg"] == AFIR_ART6_MIN_DAILY_CAPACITY_KG
    assert comp["afir_rated_h70_capacity_kg_per_day"] >= AFIR_ART6_MIN_DAILY_CAPACITY_KG
    assert comp["afir_compliant"] is True

    # LCOH exact decomposition identity
    econ = res["economics"]
    parts_sum = math.fsum(
        [
            econ["lcoh_electrolyser_electricity_eur_per_kg"],
            econ["lcoh_compression_electricity_eur_per_kg"],
            econ["lcoh_precooling_electricity_eur_per_kg"],
            econ["lcoh_water_eur_per_kg"],
            econ["lcoh_capex_eur_per_kg"],
            econ["lcoh_fixed_om_eur_per_kg"],
            econ["lcoh_variable_om_eur_per_kg"],
        ]
    )
    assert math.isclose(
        econ["lcoh_total_eur_per_kg"], parts_sum, rel_tol=1e-12, abs_tol=1e-12
    )
    assert econ["lcoh_total_eur_per_kg"] > 0.0

    # Baseline delta: PV + tariff arbitrage dispatch beats naive grid-only baseline
    delta = res["baseline_delta"]
    assert delta["cost_savings_eur"] > 0.0
    assert delta["cost_savings_pct"] > 0.0
    assert delta["lcoh_reduction_eur_per_kg"] > 0.0
    assert delta["co2e_reduction_kg"] > 0.0
    assert delta["grid_import_reduction_kwh"] > 0.0
    assert 0.0 < delta["pv_self_consumption_rate"] <= 1.0

    # Mass conservation across cascade banks
    assert abs(res["cascade"]["summary"]["mass_balance_residual_kg"]) < 1e-9


def test_afir_and_rfnbo_non_compliance_and_zero_discount_rate() -> None:
    """Verify non-compliant AFIR/RFNBO flags, zero-demand LCOH, and 0% discount CRF."""
    # Undersized electrolyser (500 kW -> ~220 kg/day < 1,000 kg/day) and dirty grid (0.45 kg/kWh)
    small = _make_standard_station_params(24)
    small["electrolyser_max_power_kw"] = 500.0
    small["pv_generation_kw"] = [0.0] * 24
    small["grid_emission_factor_kg_co2e_per_kwh"] = 0.45
    small["discount_rate"] = 0.0
    res_small = calculate_hydrogen_refueling_station(small)

    assert res_small["compliance"]["afir_compliant"] is False
    assert res_small["compliance"]["rfnbo_compliant"] is False
    assert (
        res_small["compliance"]["rfnbo_carbon_intensity_kg_co2e_per_kg_h2"]
        > RFNBO_MAX_CARBON_INTENSITY_KG_CO2E_PER_KG_H2
    )

    # High-PV clean station passes RFNBO <= 3.38 kg CO2e/kg H2
    clean = _make_standard_station_params(24)
    clean["grid_emission_factor_kg_co2e_per_kwh"] = 0.03
    res_clean = calculate_hydrogen_refueling_station(clean)
    assert res_clean["compliance"]["rfnbo_compliant"] is True
    assert res_clean["compliance"]["rfnbo_ghg_savings_pct"] >= 70.0

    # Zero-demand horizon handles zero division cleanly (LCOH = 0, RFNBO = False)
    zero_d = {
        "h35_demand_kg": [0.0, 0.0, 0.0, 0.0],
        "electricity_price_eur_per_kwh": [0.10, 0.12, 0.08, 0.15],
        "electrolyser_max_power_kw": 3_000.0,
    }
    res_zero = calculate_hydrogen_refueling_station(zero_d)
    assert res_zero["economics"]["lcoh_total_eur_per_kg"] == 0.0
    assert res_zero["compliance"]["rfnbo_compliant"] is False


def test_r1_defect1_baseline_terminal_bounds_tight_grid_caps_and_min_load() -> None:
    """Regression tests for R1 Defect 1: terminal bounds (1A), tight grid caps (1B), m_min."""
    # Repro 1A: terminal storage floor 820 kg, no PV, flat price (both with/without overload spread)
    for sec_ov in (56.0, 52.0):
        res_1a = calculate_hydrogen_refueling_station(
            {
                "h35_demand_kg": [10.0] * 12,
                "h70_demand_kg": [15.0] * 12,
                "electricity_price_eur_per_kwh": [0.12] * 12,
                "pv_generation_kw": [0.0] * 12,
                "electrolyser_sec_nominal_kwh_per_kg": 52.0,
                "electrolyser_sec_overload_kwh_per_kg": sec_ov,
                "storage_terminal_min_kg": 820.0,
            }
        )
        assert res_1a["baseline_grid_only"]["final_storage_kg"] >= 820.0 - 1e-6
        assert (
            res_1a["economics"]["total_cost_eur"]
            <= res_1a["baseline_grid_only"]["economics"]["total_cost_eur"] + 1e-6
        )
        assert res_1a["baseline_delta"]["cost_savings_eur"] >= -1e-6

    # Terminal storage ceiling under negative electricity prices prevents disallowed harvesting
    res_ceil = calculate_hydrogen_refueling_station(
        {
            "h35_demand_kg": [5.0] * 6,
            "h70_demand_kg": [5.0] * 6,
            "electricity_price_eur_per_kwh": [-0.08] * 6,
            "pv_generation_kw": [0.0] * 6,
            "storage_terminal_max_kg": 600.0,
        }
    )
    assert res_ceil["baseline_grid_only"]["final_storage_kg"] <= 600.0 + 1e-6
    assert res_ceil["baseline_delta"]["cost_savings_eur"] >= -1e-6

    # Repro 1B: tight grid cap (2,500 kW) + demand burst from low 10% initial fill
    low_banks = [
        {
            "name": "lp",
            "min_pressure_bar": 50.0,
            "max_pressure_bar": 300.0,
            "volume_m3": 20.0,
            "initial_fill_fraction": 0.1,
        },
        {
            "name": "mp",
            "min_pressure_bar": 100.0,
            "max_pressure_bar": 500.0,
            "volume_m3": 14.0,
            "initial_fill_fraction": 0.1,
        },
        {
            "name": "hp",
            "min_pressure_bar": 200.0,
            "max_pressure_bar": 900.0,
            "volume_m3": 10.0,
            "initial_fill_fraction": 0.1,
        },
    ]
    res_1b = calculate_hydrogen_refueling_station(
        {
            "h35_demand_kg": [0.0] * 4 + [40.0] * 4,
            "h70_demand_kg": [0.0] * 4 + [60.0] * 4,
            "electricity_price_eur_per_kwh": [0.10] * 8,
            "grid_import_cap_kw": 2_500.0,
            "cascade_banks": low_banks,
        }
    )
    assert res_1b["baseline_grid_only"]["economics"]["shortage_cost_eur"] > 0.0
    assert (
        res_1b["economics"]["shortage_cost_eur"]
        < res_1b["baseline_grid_only"]["economics"]["shortage_cost_eur"]
    )
    assert (
        res_1b["economics"]["total_cost_eur"]
        < res_1b["baseline_grid_only"]["economics"]["total_cost_eur"]
    )
    assert res_1b["baseline_delta"]["cost_savings_eur"] > 0.0

    # Minimum load consistency: baseline must never undercut optimizer via sub-m_min output
    res_mmin = calculate_hydrogen_refueling_station(
        {
            "h35_demand_kg": [0.0, 0.0],
            "h70_demand_kg": [0.0, 0.0],
            "electricity_price_eur_per_kwh": [0.10, 0.10],
            "pv_generation_kw": [3_000.0, 3_000.0],
            "pv_opportunity_price_eur_per_kwh": 0.20,
            "electrolyser_max_power_kw": 3_000.0,
            "electrolyser_min_load_fraction": 0.4,
            "grid_import_cap_kw": 500.0,
        }
    )
    assert res_mmin["baseline_delta"]["cost_savings_eur"] >= -1e-6


def test_r1_defect2_grid_cap_enforced_under_negative_price_and_pv_parity() -> None:
    """Regression test for R1 Defect 2: grid_import_cap_kw enforced when p_grid < p_pv."""
    res = calculate_hydrogen_refueling_station(
        {
            "h35_demand_kg": [10.0, 10.0],
            "h70_demand_kg": [20.0, 20.0],
            "electricity_price_eur_per_kwh": [-0.10, 0.30],
            "pv_generation_kw": [3_000.0, 0.0],
            "pv_opportunity_price_eur_per_kwh": 0.01,
            "grid_import_cap_kw": 500.0,
            "storage_terminal_min_kg": 621.69,
            "grid_emission_factor_kg_co2e_per_kwh": 0.40,
        }
    )
    disp = res["dispatch"]
    econ = res["economics"]

    # Production grid import respects the 500 kW cap and matches dispatch exactly
    assert disp["grid_import_kwh"][0] <= 500.0 + 1e-9
    assert math.isclose(
        econ["production_grid_import_kwh"],
        disp["summary"]["total_grid_import_kwh"],
        abs_tol=1e-9,
    )
    assert math.isclose(
        econ["production_pv_self_consumed_kwh"],
        disp["summary"]["total_pv_used_kwh"],
        abs_tol=1e-9,
    )
    assert econ["total_pv_self_consumed_kwh"] >= 2_547.0
    assert (
        abs(
            disp["electricity_cost_eur"]
            - (
                econ["electrolyser_electricity_cost_eur"]
                + econ["compression_electricity_cost_eur"]
            )
        )
        < 1e-9
    )
    # CO2e reflects actual grid kWh only (PV emission factor is 0.0)
    assert math.isclose(
        econ["total_co2e_kg"], econ["total_grid_import_kwh"] * 0.40, rel_tol=1e-12
    )


def test_r1_defect3_negative_price_overload_billing_parity() -> None:
    """Regression test for R1 Defect 3: dispatch vs economics overload billing parity."""
    res = calculate_hydrogen_refueling_station(
        {
            "h35_demand_kg": [15.0, 15.0, 15.0, 15.0],
            "h70_demand_kg": [25.0, 25.0, 25.0, 25.0],
            "electricity_price_eur_per_kwh": [-0.10, -0.10, 0.20, 0.20],
            "electrolyser_sec_nominal_kwh_per_kg": 50.0,
            "electrolyser_sec_overload_kwh_per_kg": 60.0,
            "overload_threshold_fraction": 0.5,
        }
    )
    disp = res["dispatch"]
    econ = res["economics"]
    assert disp["summary"]["total_h2_overload_kg"] > 0.0
    assert (
        abs(
            disp["electricity_cost_eur"]
            - (
                econ["electrolyser_electricity_cost_eur"]
                + econ["compression_electricity_cost_eur"]
            )
        )
        < 1e-9
    )


def test_randomized_dispatch_economics_parity_and_baseline_dominance() -> None:
    """Randomized invariant suite: dispatch==economics parity and opt_cost <= base_cost."""
    rng = random.Random(289_2026)
    checked = 0
    for trial in range(120):
        n_steps = rng.randint(2, 16)
        flat = (trial % 5) == 0
        flat_p = rng.choice([-0.05, 0.0, 0.08, 0.18])
        prices = (
            [flat_p] * n_steps
            if flat
            else [rng.uniform(-0.10, 0.35) for _ in range(n_steps)]
        )
        pv = (
            [0.0] * n_steps
            if (trial % 4) == 0
            else [
                rng.uniform(0.0, 3_000.0) if rng.random() > 0.3 else 0.0
                for _ in range(n_steps)
            ]
        )
        s_term_min = rng.choice([None, 200.0, 600.0, 820.0])
        s_term_max = rng.choice([None, 900.0])
        if (
            s_term_min is not None
            and s_term_max is not None
            and s_term_min > s_term_max
        ):
            s_term_max = None

        payload: dict[str, Any] = {
            "h35_demand_kg": [rng.uniform(0.0, 25.0) for _ in range(n_steps)],
            "h70_demand_kg": [rng.uniform(0.0, 35.0) for _ in range(n_steps)],
            "electricity_price_eur_per_kwh": prices,
            "pv_generation_kw": pv,
            "pv_opportunity_price_eur_per_kwh": rng.choice([0.0, 0.01, 0.05]),
            "electrolyser_max_power_kw": rng.uniform(2_000.0, 4_000.0),
            "electrolyser_min_load_fraction": rng.choice([0.0, 0.05]),
            "electrolyser_sec_nominal_kwh_per_kg": 50.0,
            "electrolyser_sec_overload_kwh_per_kg": rng.choice([50.0, 56.0, 62.0]),
            "overload_threshold_fraction": rng.choice([0.5, 0.75]),
            "grid_import_cap_kw": rng.choice([None, 1_500.0, 2_500.0, 4_000.0]),
            "storage_terminal_min_kg": s_term_min,
            "storage_terminal_max_kg": s_term_max,
        }
        try:
            res = calculate_hydrogen_refueling_station(payload)
        except ValueError:
            continue
        checked += 1

        disp = res["dispatch"]
        econ = res["economics"]
        base_econ = res["baseline_grid_only"]["economics"]

        # Exact electricity cost, grid import, PV, and total dispatch parity
        econ_prod_elec = (
            econ["electrolyser_electricity_cost_eur"]
            + econ["compression_electricity_cost_eur"]
        )
        assert abs(disp["electricity_cost_eur"] - econ_prod_elec) < 1e-9
        assert (
            abs(
                disp["summary"]["total_grid_import_kwh"]
                - econ["production_grid_import_kwh"]
            )
            < 1e-9
        )
        assert (
            abs(
                disp["summary"]["total_pv_used_kwh"]
                - econ["production_pv_self_consumed_kwh"]
            )
            < 1e-9
        )
        econ_dispatch_total = math.fsum(
            [
                econ_prod_elec,
                econ["water_cost_eur"],
                econ["variable_om_cost_eur"],
                econ["shortage_cost_eur"],
            ]
        )
        assert abs(disp["total_cost_eur"] - econ_dispatch_total) < 1e-9

        # Optimized station never costs more than feasible grid-only baseline
        assert econ["total_cost_eur"] <= base_econ["total_cost_eur"] + 1e-6
        assert res["baseline_delta"]["cost_savings_eur"] >= -1e-6

    assert checked >= 100


def test_r16_defect1_overflow_billing_symmetry_and_zero_pv_isolation() -> None:
    """Regression test for R16 Defect 1: zero-PV isolation & symmetric overflow billing."""
    # 1A: Zero-PV station must never suffer phantom pv_opportunity_price surcharges
    common_zero_pv: dict[str, Any] = {
        "h35_demand_kg": [10.0, 10.0],
        "h70_demand_kg": [20.0, 20.0],
        "electricity_price_eur_per_kwh": [0.10, 0.10],
        "pv_generation_kw": [0.0, 0.0],
        "electrolyser_max_power_kw": 3_000.0,
        "grid_import_cap_kw": 500.0,
        "precooler_standby_power_kw": 10.0,
    }
    res_pv_zero = calculate_hydrogen_refueling_station(
        {**common_zero_pv, "pv_opportunity_price_eur_per_kwh": 0.0}
    )
    res_pv_high = calculate_hydrogen_refueling_station(
        {**common_zero_pv, "pv_opportunity_price_eur_per_kwh": 5.0}
    )
    assert math.isclose(
        res_pv_zero["economics"]["precooling_electricity_cost_eur"],
        res_pv_high["economics"]["precooling_electricity_cost_eur"],
        abs_tol=1e-12,
    )
    assert math.isclose(
        res_pv_zero["economics"]["total_cost_eur"],
        res_pv_high["economics"]["total_cost_eur"],
        abs_tol=1e-12,
    )
    assert math.isclose(
        res_pv_zero["baseline_grid_only"]["economics"]["total_cost_eur"],
        res_pv_high["baseline_grid_only"]["economics"]["total_cost_eur"],
        abs_tol=1e-12,
    )

    # 1B: grid_import_cap_kw=0 or forced m_min overflow never earns negative-price windfall
    # in EITHER p_pv <= p_grid OR p_pv > p_grid branches for both production & precooling
    for p_pv in (-0.20, -0.10, 0.0, 0.15):
        res_zero_cap = calculate_hydrogen_refueling_station(
            {
                "h35_demand_kg": [5.0, 5.0],
                "h70_demand_kg": [5.0, 5.0],
                "electricity_price_eur_per_kwh": [-0.10, -0.10],
                "pv_generation_kw": [0.0, 0.0],
                "pv_opportunity_price_eur_per_kwh": p_pv,
                "grid_import_cap_kw": 0.0,
                "precooler_standby_power_kw": 8.0,
            }
        )
        assert res_zero_cap["economics"]["precooling_electricity_cost_eur"] >= 0.0
        assert (
            res_zero_cap["baseline_grid_only"]["economics"][
                "precooling_electricity_cost_eur"
            ]
            >= 0.0
        )

    # Forced m_min baseline overflow under p_pv <= p_grid < 0 must not earn windfall
    res_mmin_neg = calculate_hydrogen_refueling_station(
        {
            "h35_demand_kg": [0.0, 0.0],
            "h70_demand_kg": [0.0, 0.0],
            "electricity_price_eur_per_kwh": [-0.10, -0.10],
            "pv_generation_kw": [3_000.0, 3_000.0],
            "pv_opportunity_price_eur_per_kwh": -0.20,
            "electrolyser_max_power_kw": 3_000.0,
            "electrolyser_min_load_fraction": 0.4,
            "grid_import_cap_kw": 0.0,
        }
    )
    base_neg_econ = res_mmin_neg["baseline_grid_only"]["economics"]
    assert base_neg_econ["electrolyser_electricity_cost_eur"] >= 0.0
    assert base_neg_econ["compression_electricity_cost_eur"] >= 0.0
    assert base_neg_econ["precooling_electricity_cost_eur"] >= 0.0
    assert (
        res_mmin_neg["economics"]["total_cost_eur"]
        <= base_neg_econ["total_cost_eur"] + 1e-6
    )


def test_r16_defect2_per_source_overload_sec_under_mixed_sign_prices() -> None:
    """Regression test for R16 Defect 2: positive-priced overload keeps sec_ov when other source < 0."""
    # 2A: Negative grid price (-0.10) with tight cap + positive PV (+0.05) supplying overload
    dp_params: dict[str, Any] = {
        "demand_kg": [55.0],
        "electricity_price_eur_per_kwh": [-0.10],
        "pv_generation_kw": [4_000.0],
        "pv_opportunity_price_eur_per_kwh": 0.05,
        "electrolyser_max_power_kw": 3_000.0,
        "electrolyser_sec_nominal_kwh_per_kg": 50.0,
        "electrolyser_sec_overload_kwh_per_kg": 60.0,
        "overload_threshold_fraction": 0.5,
        "grid_import_cap_kw": 500.0,
        "storage_min_kg": 0.0,
        "storage_max_kg": 200.0,
        "storage_initial_kg": 0.0,
    }
    dp_res = optimize_electrolyser_dispatch(dp_params)
    lp_cost, _ = _solve_dispatch_lp_oracle(dp_params)

    # 10 kg nominal on grid (500 kWh @ -0.10 = -50 EUR)
    # 20 kg nominal on PV (1,000 kWh @ 0.05 = +50 EUR)
    # 25 kg overload on PV at sec_ov=60 (1,500 kWh @ 0.05 = +75 EUR) -> total +75 EUR
    assert math.isclose(dp_res["grid_import_kwh"][0], 500.0, abs_tol=1e-9)
    assert math.isclose(dp_res["pv_used_kwh"][0], 2_500.0, abs_tol=1e-9)
    assert math.isclose(dp_res["total_cost_eur"], 75.0, abs_tol=1e-9)
    assert abs(dp_res["total_cost_eur"] - lp_cost) < 1e-9

    # 2B: Minimum load extending into overload split across negative grid and positive PV
    dp_mmin_params: dict[str, Any] = {
        **dp_params,
        "demand_kg": [0.0],
        "electrolyser_min_load_fraction": 0.8,  # 44 kg = 30 nom + 14 ov
        "grid_import_cap_kw": 2_000.0,  # 1500 kWh nom + 500 kWh (10 kg) ov @ sec_ov_a=50
    }
    dp_mmin = optimize_electrolyser_dispatch(dp_mmin_params)
    lp_mmin_cost, _ = _solve_dispatch_lp_oracle(dp_mmin_params)
    # Remaining 4 kg overload on PV @ sec_ov_b=60 -> 240 kWh PV
    assert math.isclose(dp_mmin["grid_import_kwh"][0], 2_000.0, abs_tol=1e-9)
    assert math.isclose(dp_mmin["pv_used_kwh"][0], 240.0, abs_tol=1e-9)
    assert abs(dp_mmin["total_cost_eur"] - lp_mmin_cost) < 1e-9

    # 2C: Integrated HRS parity when negative PV (-0.08) + positive grid (+0.20) overload
    res_hrs = calculate_hydrogen_refueling_station(
        {
            "h35_demand_kg": [20.0, 20.0],
            "h70_demand_kg": [35.0, 35.0],
            "electricity_price_eur_per_kwh": [0.20, 0.20],
            "pv_generation_kw": [500.0, 500.0],
            "pv_opportunity_price_eur_per_kwh": -0.08,
            "electrolyser_max_power_kw": 3_000.0,
            "electrolyser_sec_nominal_kwh_per_kg": 50.0,
            "electrolyser_sec_overload_kwh_per_kg": 60.0,
            "overload_threshold_fraction": 0.5,
            "storage_terminal_min_kg": 621.69,
        }
    )
    disp = res_hrs["dispatch"]
    econ = res_hrs["economics"]
    assert disp["summary"]["total_h2_overload_kg"] > 0.0
    econ_prod_elec = (
        econ["electrolyser_electricity_cost_eur"]
        + econ["compression_electricity_cost_eur"]
    )
    assert abs(disp["electricity_cost_eur"] - econ_prod_elec) < 1e-9
    assert (
        abs(
            disp["summary"]["total_grid_import_kwh"]
            - econ["production_grid_import_kwh"]
        )
        < 1e-9
    )
    assert (
        abs(
            disp["summary"]["total_pv_used_kwh"]
            - econ["production_pv_self_consumed_kwh"]
        )
        < 1e-9
    )


def test_r16_defect3_baseline_terminal_deficit_exposed_and_penalized() -> None:
    """Regression test for R16 Defect 3: infeasible grid-only baseline terminal deficit."""
    # Grid cap (200 kW) alone cannot reach storage_terminal_min_kg=750 kg, while PV+grid can
    res = calculate_hydrogen_refueling_station(
        {
            "h35_demand_kg": [5.0] * 4,
            "h70_demand_kg": [5.0] * 4,
            "electricity_price_eur_per_kwh": [0.10] * 4,
            "pv_generation_kw": [3_000.0] * 4,
            "electrolyser_max_power_kw": 3_000.0,
            "grid_import_cap_kw": 200.0,
            "storage_terminal_min_kg": 750.0,
        }
    )
    base_info = res["baseline_grid_only"]
    expected_deficit = 750.0 - base_info["final_storage_kg"]

    assert res["dispatch"]["summary"]["final_storage_kg"] >= 750.0 - 1e-6
    assert expected_deficit > 50.0
    assert math.isclose(
        base_info["terminal_storage_deficit_kg"], expected_deficit, abs_tol=1e-9
    )
    assert base_info["economics"]["terminal_deficit_cost_eur"] > 0.0
    assert res["economics"]["terminal_deficit_cost_eur"] == 0.0
    assert res["economics"]["total_cost_eur"] < base_info["economics"]["total_cost_eur"]
    assert res["baseline_delta"]["cost_savings_eur"] > 0.0

    # Even with very small shortage_penalty and zero demand, infeasible baseline never beats opt
    res_low_pen = calculate_hydrogen_refueling_station(
        {
            "h35_demand_kg": [0.0] * 4,
            "h70_demand_kg": [0.0] * 4,
            "electricity_price_eur_per_kwh": [0.50] * 4,
            "pv_generation_kw": [3_000.0] * 4,
            "pv_opportunity_price_eur_per_kwh": 0.50,
            "electrolyser_max_power_kw": 3_000.0,
            "grid_import_cap_kw": 0.0,
            "storage_terminal_min_kg": 750.0,
            "shortage_penalty_eur_per_kg": 1.0,
        }
    )
    assert res_low_pen["baseline_grid_only"]["terminal_storage_deficit_kg"] > 100.0
    assert res_low_pen["baseline_delta"]["cost_savings_eur"] >= -1e-6


def test_r16_defect4_retention_underflow_guard_and_crf_numerical_stability() -> None:
    """Regression test for R16 Defect 4: DP retention underflow guard & CRF stability."""
    # Extreme retention underflow raises clear ValueError instead of ZeroDivisionError
    for ret_h, dt_h in ((1e-20, 1.0), (0.5, 100.0), (0.5, 2_000.0)):
        with pytest.raises(ValueError, match="Per-step storage retention factor"):
            optimize_electrolyser_dispatch(
                {
                    "demand_kg": [10.0],
                    "electricity_price_eur_per_kwh": [0.10],
                    "dt_hours": dt_h,
                    "electrolyser_max_power_kw": 1_000.0,
                    "storage_max_kg": 100.0,
                    "storage_retention_per_hour": ret_h,
                }
            )

    with pytest.raises(ValueError, match="Per-step storage retention factor"):
        calculate_hydrogen_refueling_station(
            {
                "h35_demand_kg": [10.0],
                "electricity_price_eur_per_kwh": [0.10],
                "dt_hours": 500.0,
                "storage_retention_per_hour": 0.9,
            }
        )

    # _capital_recovery_factor avoids ZeroDivisionError at 1e-16 and cancellation at 1e-15
    lifetime = 15.0
    for r in (0.0, 1e-320, 1e-16, 1e-15, 1e-12, 1e-8):
        crf = hrs._capital_recovery_factor(r, lifetime)
        expected = (1.0 / lifetime) + 0.5 * ((lifetime + 1.0) / lifetime) * r
        assert math.isfinite(crf)
        assert math.isclose(crf, expected, rel_tol=1e-13, abs_tol=1e-15)

    # End-to-end station run with tiny discount rates matches r=0 without ZeroDivisionError
    base_station = _make_standard_station_params(4)
    res_zero = calculate_hydrogen_refueling_station(
        {**base_station, "discount_rate": 0.0}
    )
    for tiny_r in (1e-16, 1e-15):
        res_tiny = calculate_hydrogen_refueling_station(
            {**base_station, "discount_rate": tiny_r}
        )
        assert math.isfinite(res_tiny["economics"]["lcoh_capex_eur_per_kg"])
        assert math.isclose(
            res_tiny["economics"]["capex_horizon_eur"],
            res_zero["economics"]["capex_horizon_eur"],
            rel_tol=1e-12,
        )


def test_r16_defect5_afir_art6_enforces_700_bar_pressure_requirement() -> None:
    """Regression test for R16 Defect 5: AFIR Art. 6 enforces AFIR_ART6_REQUIRED_PRESSURE_BAR."""
    assert AFIR_ART6_REQUIRED_PRESSURE_BAR == 700.0
    base = _make_standard_station_params(24)
    base["electrolyser_max_power_kw"] = 3_000.0
    base["h70_dispenser_capacity_kg_per_h"] = 120.0
    base["delta_p_min_bar"] = 20.0

    low_pressure_banks = [
        {
            "name": "lp",
            "min_pressure_bar": 50.0,
            "max_pressure_bar": 250.0,
            "volume_m3": 20.0,
        },
        {
            "name": "mp",
            "min_pressure_bar": 100.0,
            "max_pressure_bar": 500.0,
            "volume_m3": 14.0,
        },
    ]

    # 5A: Spoofed low h70_target_pressure_bar=350 with 500-bar bank must NOT pass AFIR Art. 6
    res_spoof_bank = calculate_hydrogen_refueling_station(
        {
            **base,
            "h70_target_pressure_bar": 350.0,
            "cascade_banks": low_pressure_banks,
        }
    )
    assert res_spoof_bank["compliance"]["afir_has_h70_pressure_bank"] is False
    assert res_spoof_bank["compliance"]["afir_rated_h70_capacity_kg_per_day"] == 0.0
    assert res_spoof_bank["compliance"]["afir_compliant"] is False

    # 5B: h70_target_pressure_bar=350 even with 900-bar HP bank must NOT pass AFIR Art. 6
    res_spoof_target = calculate_hydrogen_refueling_station(
        {**base, "h70_target_pressure_bar": 350.0}
    )
    assert res_spoof_target["compliance"]["afir_has_h70_pressure_bank"] is False
    assert res_spoof_target["compliance"]["afir_compliant"] is False

    # 5C: 700-bar target with HP bank max 710 bar (< 700 + 20) fails; 720 bar passes
    banks_710 = [
        {
            "name": "lp",
            "min_pressure_bar": 50.0,
            "max_pressure_bar": 300.0,
            "volume_m3": 20.0,
        },
        {
            "name": "hp",
            "min_pressure_bar": 150.0,
            "max_pressure_bar": 710.0,
            "volume_m3": 15.0,
        },
    ]
    res_710 = calculate_hydrogen_refueling_station(
        {**base, "h70_target_pressure_bar": 700.0, "cascade_banks": banks_710}
    )
    assert res_710["compliance"]["afir_has_h70_pressure_bank"] is False
    assert res_710["compliance"]["afir_compliant"] is False

    banks_720 = [
        {
            "name": "lp",
            "min_pressure_bar": 50.0,
            "max_pressure_bar": 300.0,
            "volume_m3": 20.0,
        },
        {
            "name": "hp",
            "min_pressure_bar": 150.0,
            "max_pressure_bar": 720.0,
            "volume_m3": 15.0,
        },
    ]
    res_720 = calculate_hydrogen_refueling_station(
        {**base, "h70_target_pressure_bar": 700.0, "cascade_banks": banks_720}
    )
    assert res_720["compliance"]["afir_has_h70_pressure_bank"] is True
    assert res_720["compliance"]["afir_compliant"] is True

    # 5D: 750-bar target with 760-bar bank (< max(700, 750) + 20 = 770) fails
    banks_760 = [
        {
            "name": "lp",
            "min_pressure_bar": 50.0,
            "max_pressure_bar": 300.0,
            "volume_m3": 20.0,
        },
        {
            "name": "hp",
            "min_pressure_bar": 150.0,
            "max_pressure_bar": 760.0,
            "volume_m3": 15.0,
        },
    ]
    res_760 = calculate_hydrogen_refueling_station(
        {**base, "h70_target_pressure_bar": 750.0, "cascade_banks": banks_760}
    )
    assert res_760["compliance"]["afir_has_h70_pressure_bank"] is False
    assert res_760["compliance"]["afir_compliant"] is False


# ---------------------------------------------------------------------------
# 5. Long-Horizon 8,760h & 35,040-Step (15-min MTU) Zero-Drift Stress Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("n_steps", "dt_hours", "retention_per_h"),
    [
        (8_760, 1.0, 1.0),
        (35_040, 0.25, 0.9999),  # 15-min MTU full year with retention triggering renorm
    ],
)
def test_full_year_zero_drift_8760h_and_35040_15min_mtu(
    n_steps: int,
    dt_hours: float,
    retention_per_h: float,
) -> None:
    """Verify zero numerical drift over 8,760h and 35,040-step (15-min MTU) runs."""
    h35: list[float] = []
    h70: list[float] = []
    prices: list[float] = []
    pv: list[float] = []
    for t in range(n_steps):
        hour = (t * dt_hours) % 24.0
        day = int((t * dt_hours) // 24.0)
        seasonal = 1.0 + 0.25 * math.sin(2.0 * math.pi * day / 365.0)
        h35.append((12.0 if 6.0 <= hour < 18.0 else 3.0) * dt_hours)
        h70.append((24.0 if 6.0 <= hour < 20.0 else 6.0) * dt_hours)
        prices.append(
            0.09
            + 0.07 * math.sin(2.0 * math.pi * (hour - 14.0) / 24.0)
            - (0.12 if (11.5 <= hour <= 13.5 and day % 5 == 0) else 0.0)
        )
        pv.append(
            max(0.0, 2_500.0 * seasonal * math.sin(math.pi * (hour - 6.0) / 12.0))
            if 6.0 <= hour <= 18.0
            else 0.0
        )

    res = calculate_hydrogen_refueling_station(
        {
            "h35_demand_kg": h35,
            "h70_demand_kg": h70,
            "electricity_price_eur_per_kwh": prices,
            "pv_generation_kw": pv,
            "dt_hours": dt_hours,
            "electrolyser_max_power_kw": 3_000.0,
            "storage_retention_per_hour": retention_per_h,
        }
    )

    assert math.isfinite(res["dispatch"]["total_cost_eur"])
    assert math.isfinite(res["economics"]["lcoh_total_eur_per_kg"])
    assert abs(res["cascade"]["summary"]["mass_balance_residual_kg"]) < 1e-6
    assert res["cascade"]["summary"]["fulfillment_rate"] > 0.99
    assert len(res["dispatch"]["storage_soc_kg"]) == n_steps + 1
    assert res["baseline_delta"]["cost_savings_eur"] > 0.0


# ---------------------------------------------------------------------------
# 6. Randomized Fuzz Suite (>= 200 Trials)
# ---------------------------------------------------------------------------


def test_randomized_fuzz_220_trials_invariants() -> None:
    """Run 220 randomized end-to-end station trials verifying physical and numeric invariants."""
    rng = random.Random(289_999)
    for trial in range(220):
        n_steps = rng.randint(1, 24)
        dt = rng.choice([0.25, 0.5, 1.0])
        h35 = [rng.uniform(0.0, 25.0) * dt for _ in range(n_steps)]
        h70 = [rng.uniform(0.0, 35.0) * dt for _ in range(n_steps)]
        prices = [rng.uniform(-0.10, 0.40) for _ in range(n_steps)]
        pv = [rng.uniform(0.0, 3_500.0) for _ in range(n_steps)]
        amb = [rng.uniform(-25.0, 45.0) for _ in range(n_steps)]

        lp_max = rng.uniform(220.0, 340.0)
        mp_max = rng.uniform(lp_max + 60.0, 580.0)
        hp_max = rng.uniform(max(mp_max + 80.0, 740.0), 960.0)
        banks: list[dict[str, Any]] = [
            {
                "name": "lp",
                "min_pressure_bar": rng.uniform(30.0, 70.0),
                "max_pressure_bar": lp_max,
                "volume_m3": rng.uniform(8.0, 25.0),
                "initial_fill_fraction": rng.uniform(0.1, 0.9),
            },
            {
                "name": "mp",
                "min_pressure_bar": rng.uniform(80.0, 140.0),
                "max_pressure_bar": mp_max,
                "volume_m3": rng.uniform(6.0, 20.0),
                "initial_fill_fraction": rng.uniform(0.1, 0.9),
            },
            {
                "name": "hp",
                "min_pressure_bar": rng.uniform(150.0, 250.0),
                "max_pressure_bar": hp_max,
                "volume_m3": rng.uniform(5.0, 16.0),
                "initial_fill_fraction": rng.uniform(0.1, 0.9),
            },
        ]

        payload: dict[str, Any] = {
            "h35_demand_kg": h35,
            "h70_demand_kg": h70,
            "electricity_price_eur_per_kwh": prices,
            "pv_generation_kw": pv,
            "ambient_temp_c": amb,
            "dt_hours": dt,
            "cascade_banks": banks,
            "electrolyser_max_power_kw": rng.uniform(1_000.0, 5_000.0),
            "charge_efficiency": rng.uniform(0.94, 1.0),
            "discharge_efficiency": rng.uniform(0.94, 1.0),
            "storage_retention_per_hour": rng.choice([1.0, rng.uniform(0.995, 0.9999)]),
            "refill_priority": rng.choice(["hp_first", "lp_first"]),
            "grid_emission_factor_kg_co2e_per_kwh": rng.uniform(0.0, 0.5),
            "discount_rate": rng.choice([0.0, rng.uniform(0.02, 0.12)]),
        }

        res = calculate_hydrogen_refueling_station(payload)
        cs = res["cascade"]["summary"]
        econ = res["economics"]

        assert math.isfinite(res["dispatch"]["total_cost_eur"]), f"trial={trial}"
        assert math.isfinite(econ["lcoh_total_eur_per_kg"]), f"trial={trial}"
        assert abs(cs["mass_balance_residual_kg"]) < 1e-8, f"trial={trial}"
        assert 0.0 <= cs["fulfillment_rate"] <= 1.0 + 1e-12
        assert 0.0 <= cs["back_to_back_queue_adequacy"] <= 1.0 + 1e-12
        assert cs["total_compression_kwh"] >= 0.0
        assert cs["total_precooling_kwh"] >= 0.0
        for b in banks:
            p_series = res["cascade"]["bank_pressure_bar"][str(b["name"])]
            assert all(
                float(b["min_pressure_bar"]) - 1e-6
                <= p
                <= float(b["max_pressure_bar"]) + 1e-6
                for p in p_series
            )


# ---------------------------------------------------------------------------
# 7. Exhaustive Input Validation & Edge-Case Rejection
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_val", [math.nan, math.inf, -math.inf, True, False, "10"])
def test_validation_rejects_nan_inf_bool_and_strings(bad_val: Any) -> None:
    """Verify NaN, ±Inf, bool, and non-numeric values are rejected across public APIs."""
    with pytest.raises(ValueError):
        hydrogen_compressibility_z(bad_val, 298.15)
    with pytest.raises(ValueError):
        hydrogen_compressibility_z(100.0, bad_val)
    with pytest.raises(ValueError):
        compute_compression_work_kwh_per_kg(30.0, 300.0, isentropic_efficiency=bad_val)
    with pytest.raises(ValueError):
        compute_precooling_energy_kwh_per_kg(900.0, 500.0, ambient_temp_c=bad_val)
    with pytest.raises(ValueError):
        optimize_electrolyser_dispatch(
            {
                "demand_kg": [10.0],
                "electricity_price_eur_per_kwh": [bad_val],
                "electrolyser_max_power_kw": 1_000.0,
                "storage_max_kg": 100.0,
            }
        )


def test_validation_rejects_invalid_domains_bank_ordering_and_lengths() -> None:
    """Verify domain bounds, bank ordering, duplicate names, and series length mismatches."""
    # Non-mapping params
    with pytest.raises(ValueError, match="mapping"):
        calculate_hydrogen_refueling_station(["not", "a", "dict"])  # type: ignore[arg-type]

    # Missing demand
    with pytest.raises(ValueError, match="At least one"):
        calculate_hydrogen_refueling_station({"electricity_price_eur_per_kwh": [0.1]})
    with pytest.raises(ValueError, match="At least one"):
        simulate_cascade_dispensing({"h2_supply_kg": [10.0]})

    # Empty demand / non-sequence demand / mismatched lengths
    with pytest.raises(ValueError, match="must not be empty"):
        optimize_electrolyser_dispatch(
            {
                "demand_kg": [],
                "electricity_price_eur_per_kwh": [],
                "electrolyser_max_power_kw": 1_000.0,
                "storage_max_kg": 100.0,
            }
        )
    with pytest.raises(ValueError, match="sequence"):
        optimize_electrolyser_dispatch(
            {
                "demand_kg": "123",
                "electricity_price_eur_per_kwh": [0.1],
                "electrolyser_max_power_kw": 1_000.0,
                "storage_max_kg": 100.0,
            }
        )
    with pytest.raises(ValueError, match="does not match expected length"):
        calculate_hydrogen_refueling_station(
            {
                "h35_demand_kg": [10.0, 20.0],
                "h70_demand_kg": [10.0],
                "electricity_price_eur_per_kwh": [0.1, 0.1],
            }
        )

    # Invalid stages (bool, float, 0)
    for bad_stage in (True, 0, 2.5):
        with pytest.raises(ValueError):
            compute_compression_work_kwh_per_kg(30.0, 300.0, stages=bad_stage)  # type: ignore[arg-type]

    # Negative pressure / efficiency out of (0, 1]
    with pytest.raises(ValueError):
        hydrogen_compressibility_z(-1.0, 298.15)
    with pytest.raises(ValueError):
        compute_compression_work_kwh_per_kg(30.0, 300.0, isentropic_efficiency=1.2)
    with pytest.raises(ValueError):
        compute_compression_work_kwh_per_kg(30.0, 300.0, mechanical_efficiency=0.0)

    # Invalid cascade bank configurations
    base_sim: dict[str, Any] = {
        "h70_demand_kg": [10.0],
        "h2_supply_kg": [10.0],
    }
    # Non-ascending bank pressures
    with pytest.raises(ValueError, match="strictly ordered"):
        simulate_cascade_dispensing(
            {
                **base_sim,
                "cascade_banks": [
                    {
                        "name": "hp",
                        "min_pressure_bar": 100.0,
                        "max_pressure_bar": 900.0,
                        "volume_m3": 10.0,
                    },
                    {
                        "name": "lp",
                        "min_pressure_bar": 50.0,
                        "max_pressure_bar": 300.0,
                        "volume_m3": 10.0,
                    },
                ],
            }
        )
    # Duplicate bank names
    with pytest.raises(ValueError, match="Duplicate"):
        simulate_cascade_dispensing(
            {
                **base_sim,
                "cascade_banks": [
                    {
                        "name": "b1",
                        "min_pressure_bar": 50.0,
                        "max_pressure_bar": 300.0,
                        "volume_m3": 10.0,
                    },
                    {
                        "name": "b1",
                        "min_pressure_bar": 100.0,
                        "max_pressure_bar": 500.0,
                        "volume_m3": 10.0,
                    },
                ],
            }
        )
    # Empty bank list / non-sequence banks / empty bank name / missing size / below outlet P
    with pytest.raises(ValueError, match="at least one bank"):
        simulate_cascade_dispensing({**base_sim, "cascade_banks": []})
    with pytest.raises(ValueError, match="non-empty sequence"):
        simulate_cascade_dispensing({**base_sim, "cascade_banks": "invalid"})
    with pytest.raises(ValueError, match="non-empty string"):
        simulate_cascade_dispensing(
            {
                **base_sim,
                "cascade_banks": [
                    {
                        "name": "  ",
                        "min_pressure_bar": 50.0,
                        "max_pressure_bar": 300.0,
                        "volume_m3": 10.0,
                    }
                ],
            }
        )
    with pytest.raises(ValueError, match="volume_m3 or usable_capacity_kg"):
        simulate_cascade_dispensing(
            {
                **base_sim,
                "cascade_banks": [
                    {"name": "lp", "min_pressure_bar": 50.0, "max_pressure_bar": 300.0}
                ],
            }
        )
    with pytest.raises(ValueError, match="electrolyser_outlet_pressure_bar"):
        simulate_cascade_dispensing(
            {
                **base_sim,
                "electrolyser_outlet_pressure_bar": 50.0,
                "cascade_banks": [
                    {
                        "name": "lp",
                        "min_pressure_bar": 10.0,
                        "max_pressure_bar": 40.0,
                        "volume_m3": 10.0,
                    }
                ],
            }
        )
    with pytest.raises(ValueError, match="refill_priority"):
        simulate_cascade_dispensing({**base_sim, "refill_priority": "random"})


# ---------------------------------------------------------------------------
# 8. AST Purity & Static Hygiene Audit
# ---------------------------------------------------------------------------


def test_module_ast_purity_stdlib_only_and_no_bare_sum() -> None:
    """Verify module uses only whitelisted stdlib imports, zero bare sum(), zero side effects."""
    module_path = pathlib.Path(hrs.__file__).resolve()
    tree = ast.parse(module_path.read_text(encoding="utf-8"))

    allowed_imports = {
        "__future__",
        "collections.abc",
        "dataclasses",
        "heapq",
        "math",
        "typing",
    }
    forbidden_calls = {"sum", "open", "eval", "exec", "compile", "print", "__import__"}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name in allowed_imports, f"Disallowed import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            assert node.module in allowed_imports, (
                f"Disallowed from-import: {node.module}"
            )
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                assert node.func.id not in forbidden_calls, (
                    f"Forbidden builtin call {node.func.id!r} at line {node.lineno}"
                )
