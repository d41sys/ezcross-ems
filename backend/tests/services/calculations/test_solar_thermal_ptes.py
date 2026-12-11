"""Unit, physics-ODE, HiGHS-LP parity, and fuzz tests for solar_thermal_ptes."""

from __future__ import annotations

import ast
import copy
import math
import random
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from scipy.integrate import solve_ivp  # type: ignore[import-untyped]
from scipy.optimize import linprog  # type: ignore[import-untyped]
from scipy.sparse import csc_matrix  # type: ignore[import-untyped]

from app.services.calculations import solar_thermal_ptes as stp

_MODULE_PATH = Path(stp.__file__).resolve()


# ---------------------------------------------------------------------------
# Independent HiGHS LP reference solver for exact dispatch parity verification
# ---------------------------------------------------------------------------
def _solve_dispatch_highs_lp(params: dict[str, Any]) -> tuple[float, Any]:
    """Build and solve the exact continuous LP in scipy HiGHS independently."""
    demand_kw = [float(x) for x in params["demand_kw"]]
    n_steps = len(demand_kw)
    dt = float(params.get("dt_hours", 1.0))

    raw_sol = params.get("solar_available_kw", 0.0)
    sol_kw = (
        [float(raw_sol)] * n_steps
        if isinstance(raw_sol, (int, float))
        else [float(x) for x in raw_sol]
    )
    raw_elec = params["electricity_price_eur_per_kwh"]
    elec_p = (
        [float(raw_elec)] * n_steps
        if isinstance(raw_elec, (int, float))
        else [float(x) for x in raw_elec]
    )
    if "backup_heat_price_eur_per_kwh" in params:
        raw_bk = params["backup_heat_price_eur_per_kwh"]
        bk_p = (
            [float(raw_bk)] * n_steps
            if isinstance(raw_bk, (int, float))
            else [float(x) for x in raw_bk]
        )
    else:
        raw_fuel = params.get("fuel_price_eur_per_kwh", 0.07)
        eta_b = float(params.get("backup_boiler_efficiency", 0.90))
        bk_p = (
            [float(raw_fuel) / eta_b] * n_steps
            if isinstance(raw_fuel, (int, float))
            else [float(x) / eta_b for x in raw_fuel]
        )

    e_max = float(params["ptes_capacity_kwh"])
    e_min = float(params.get("ptes_min_soc_kwh", 0.0))
    e0 = float(params.get("ptes_initial_soc_kwh", e_min + 0.5 * (e_max - e_min)))
    ch_max = float(params["ptes_max_charge_kw"]) * dt
    dis_max = float(params["ptes_max_discharge_kw"]) * dt
    eta_c = float(params.get("eta_charge", 0.98))
    eta_d = float(params.get("eta_discharge", 0.98))
    alpha_raw = float(params.get("alpha", 0.9999))
    alpha = 0.0 if alpha_raw < 1e-300 else alpha_raw

    tp = float(params.get("throughput_cost_eur_per_kwh", 0.0))
    c_ch = float(params.get("charge_cost_eur_per_kwh", tp))
    c_dis = float(params.get("discharge_cost_eur_per_kwh", tp))

    hp_max = float(params.get("hp_max_thermal_kw", 0.0)) * dt
    raw_cop = params.get("hp_cop", 3.5)
    hp_cop = (
        [float(raw_cop)] * n_steps
        if isinstance(raw_cop, (int, float))
        else [float(x) for x in raw_cop]
    )
    hp_om = float(params.get("hp_om_eur_per_kwh", 0.0))
    bk_max_raw = params.get("backup_max_power_kw")
    bk_max = None if bk_max_raw is None else float(bk_max_raw) * dt
    bk_om = float(params.get("backup_om_eur_per_kwh", 0.0))
    pump_frac = float(params.get("solar_pump_electric_fraction", 0.015))
    sol_om = float(params.get("solar_om_eur_per_kwh", 0.0))
    allow_curt = bool(params.get("allow_solar_curtailment", True))
    raw_off = params.get("standby_offset_loss_kw", 0.0)
    offset = (
        [float(raw_off) * dt] * n_steps
        if isinstance(raw_off, (int, float))
        else [float(x) * dt for x in raw_off]
    )

    # Variables:
    # For t = 0..T-1:
    #   5*t + 0: q_sol_t (kWh_th)
    #   5*t + 1: q_hp_t  (kWh_th)
    #   5*t + 2: q_bk_t  (kWh_th)
    #   5*t + 3: q_ch_t  (kWh_th)
    #   5*t + 4: q_dis_t (kWh_th)
    #   5*T + k: E_k     (kWh_th)
    # For t = 0..T-1:
    #   6*T + 1 + t: f_t waived standby offset loss, between 0 and d_t (penalised)
    n_vars = 5 * n_steps + (n_steps + 1) + n_steps
    c = np.zeros(n_vars, dtype=np.float64)
    bounds: list[tuple[float, float | None]] = []

    for t in range(n_steps):
        c[5 * t + 0] = pump_frac * elec_p[t] + sol_om
        c[5 * t + 1] = elec_p[t] / hp_cop[t] + hp_om
        c[5 * t + 2] = bk_p[t] + bk_om
        c[5 * t + 3] = c_ch
        c[5 * t + 4] = c_dis

        s_max_t = sol_kw[t] * dt
        s_min_t = 0.0 if allow_curt else s_max_t
        bounds.append((s_min_t, s_max_t))
        bounds.append((0.0, hp_max))
        bounds.append((0.0, bk_max))
        bounds.append((0.0, ch_max))
        bounds.append((0.0, dis_max))

    mode = str(params.get("terminal_mode", "free")).lower().strip()
    if mode == "free":
        t_lo, t_hi = e_min, e_max
    elif mode in ("cyclic_ge", "cyclic_at_least"):
        t_lo, t_hi = e0, e_max
    elif mode in ("cyclic_eq", "cyclic"):
        t_lo, t_hi = e0, e0
    elif mode == "fixed":
        tgt = float(params["terminal_target_kwh"])
        t_lo, t_hi = tgt, tgt
    elif mode == "range":
        t_lo = float(params.get("terminal_min_kwh", e_min))
        t_hi = float(params.get("terminal_max_kwh", e_max))
    else:
        raise ValueError(mode)

    bounds.append((e0, e0))
    for _ in range(1, n_steps):
        bounds.append((e_min, e_max))
    bounds.append((t_lo, t_hi))
    penalty = stp._STANDBY_WAIVER_PENALTY_EUR_PER_KWH
    for t in range(n_steps):
        c[6 * n_steps + 1 + t] = penalty if offset[t] >= 0.0 else -penalty
        bounds.append((min(0.0, offset[t]), max(0.0, offset[t])))

    # Equality rows:
    # 0..T-1:       q_sol + q_hp + q_bk - q_ch + q_dis = D_t
    # T..2*T-1:     E_{t+1} - alpha * E_t - eta_c * q_ch + (1/eta_d) * q_dis - f_t = -d_t
    rows: list[int] = []
    cols: list[int] = []
    vals: list[float] = []
    b_eq = np.zeros(2 * n_steps, dtype=np.float64)

    for t in range(n_steps):
        base = 5 * t
        # Bus balance row t
        rows.extend([t, t, t, t, t])
        cols.extend([base + 0, base + 1, base + 2, base + 3, base + 4])
        vals.extend([1.0, 1.0, 1.0, -1.0, 1.0])
        b_eq[t] = demand_kw[t] * dt

        # State transition row T + t
        r = n_steps + t
        e_idx = 5 * n_steps + t
        rows.extend([r, r, r, r, r])
        cols.extend([e_idx + 1, e_idx, base + 3, base + 4, 6 * n_steps + 1 + t])
        vals.extend([1.0, -alpha, -eta_c, 1.0 / eta_d, -1.0])
        b_eq[r] = -offset[t]

    a_eq = csc_matrix((vals, (rows, cols)), shape=(2 * n_steps, n_vars))
    res = linprog(
        c,
        A_eq=a_eq,
        b_eq=b_eq,
        bounds=bounds,
        method="highs",
        options={
            "primal_feasibility_tolerance": 1e-10,
            "dual_feasibility_tolerance": 1e-10,
        },
    )
    assert res.success, f"HiGHS failed: {res.message}"
    return float(res.fun), res


# ---------------------------------------------------------------------------
# 1. Structural & Hygiene Checks (AST stdlib-only, zero bare sum(), immutability)
# ---------------------------------------------------------------------------
def test_module_uses_stdlib_only_and_zero_bare_sum() -> None:
    source = _MODULE_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source)

    allowed_stdlib = set(sys.stdlib_module_names)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                assert top in allowed_stdlib, f"Non-stdlib import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "Relative imports not allowed"
            assert node.module is not None
            top = node.module.split(".")[0]
            assert top in allowed_stdlib, f"Non-stdlib import-from: {node.module}"
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                assert node.func.id != "sum", (
                    f"Bare sum() call forbidden at line {node.lineno}; use math.fsum()"
                )


def test_caller_inputs_are_never_mutated() -> None:
    col_in: dict[str, Any] = {
        "collector_area_m2": 5000.0,
        "poa_irradiance_w_m2": [0.0, 400.0, 800.0, 200.0],
        "ambient_temp_c": [5.0, 12.0, 20.0, 15.0],
        "mean_fluid_temp_c": [50.0, 60.0, 70.0, 55.0],
        "incidence_angle_deg": [90.0, 35.0, 15.0, 50.0],
    }
    ptes_in: dict[str, Any] = {
        "volume_m3": 40_000.0,
        "depth_m": 14.0,
        "sidewall_slope_deg": 30.0,
        "n_layers": 5,
        "initial_layer_temps_c": [85.0, 75.0, 65.0, 55.0, 45.0],
        "ambient_temp_c": [5.0, 12.0, 20.0, 15.0],
    }
    full_in: dict[str, Any] = {
        "collector": copy.deepcopy(col_in),
        "ptes": {
            "volume_m3": 40_000.0,
            "depth_m": 14.0,
            "sidewall_slope_deg": 30.0,
            "n_layers": 5,
            "ptes_max_charge_kw": 3000.0,
            "ptes_max_discharge_kw": 3000.0,
        },
        "demand_kw": [1200.0, 800.0, 400.0, 1500.0],
        "electricity_price_eur_per_kwh": [0.12, 0.04, -0.02, 0.15],
        "backup_heat_price_eur_per_kwh": [0.09, 0.09, 0.09, 0.09],
        "heat_pump": {
            "max_thermal_kw": 1000.0,
            "source_temp_c": 45.0,
            "supply_temp_c": 75.0,
        },
    }

    col_snap = copy.deepcopy(col_in)
    ptes_snap = copy.deepcopy(ptes_in)
    full_snap = copy.deepcopy(full_in)

    stp.calculate_solar_collector_field(col_in)
    stp.simulate_stratified_ptes(ptes_in)
    stp.calculate_solar_thermal_ptes(full_in)

    assert col_in == col_snap
    assert ptes_in == ptes_snap
    assert full_in == full_snap


# ---------------------------------------------------------------------------
# 2. ISO 9806 Solar Thermal Collector Field Tests
# ---------------------------------------------------------------------------
def test_iam_models_ashrae_ambrosetti_biaxial() -> None:
    # Normal incidence -> 1.0 across models
    assert stp.calculate_iam(0.0, model="ashrae", b0=0.15) == pytest.approx(1.0)
    assert stp.calculate_iam(
        0.0, model="ambrosetti", ambrosetti_r=3.5
    ) == pytest.approx(1.0)
    assert stp.calculate_iam(0.0, model="biaxial", b0=0.15) == pytest.approx(1.0)

    # Grazing incidence >= 90 deg -> 0.0
    assert stp.calculate_iam(90.0, model="ashrae") == 0.0
    assert stp.calculate_iam(95.0, model="ambrosetti") == 0.0
    assert stp.calculate_iam(90.0, model="biaxial") == 0.0
    assert (
        stp.calculate_iam(
            20.0,
            model="biaxial",
            longitudinal_angle_deg=90.0,
            transversal_angle_deg=10.0,
        )
        == 0.0
    )

    # ASHRAE formula at 60 deg: 1 - 0.15 * (1/0.5 - 1) = 0.85
    assert stp.calculate_iam(60.0, model="ashrae", b0=0.15) == pytest.approx(0.85)

    # Ambrosetti formula at 60 deg: 1 - tan(30 deg)^3.5
    expected_amb = 1.0 - (math.tan(math.radians(30.0)) ** 3.5)
    assert stp.calculate_iam(
        60.0, model="ambrosetti", ambrosetti_r=3.5
    ) == pytest.approx(expected_amb)

    # Biaxial with lookup tables (evacuated tube transversal peak > 1.0 at 45 deg)
    table_l = [(0.0, 1.0), (30.0, 0.96), (60.0, 0.80), (90.0, 0.0)]
    table_t = [(0.0, 1.0), (45.0, 1.15), (60.0, 1.05), (90.0, 0.0)]
    k_biax = stp.calculate_iam(
        0.0,
        model="biaxial",
        longitudinal_angle_deg=45.0,  # midpoint 0.88
        transversal_angle_deg=45.0,  # 1.15
        iam_table_longitudinal=table_l,
        iam_table_transversal=table_t,
    )
    assert k_biax == pytest.approx(0.88 * 1.15)

    # Biaxial fallback to separate b0_L, b0_T
    k_biax_b0 = stp.calculate_iam(
        0.0,
        model="biaxial",
        longitudinal_angle_deg=60.0,
        transversal_angle_deg=60.0,
        b0_longitudinal=0.10,
        b0_transversal=0.20,
    )
    assert k_biax_b0 == pytest.approx(0.90 * 0.80)


def test_solar_collector_field_iso9806_stagnation_pumping_and_split() -> None:
    res = stp.calculate_solar_collector_field(
        {
            "collector_area_m2": 1000.0,
            "poa_irradiance_w_m2": [0.0, 800.0, 900.0, 1000.0],
            "ambient_temp_c": [10.0, 20.0, 25.0, 30.0],
            "mean_fluid_temp_c": [60.0, 60.0, 110.0, 60.0],  # step 2 stagnates >= 105 C
            "incidence_angle_deg": [85.0, 0.0, 0.0, 60.0],
            "eta0": 0.80,
            "a1_w_m2_k": 2.5,
            "a2_w_m2_k2": 0.008,
            "iam_b0": 0.15,
            "max_operating_temp_c": 105.0,
            "max_collector_power_kw": 500.0,  # caps step 1
            "pump_electric_fraction": 0.02,
            "pump_specific_power_w_m2": 2.0,
            "dt_hours": 1.0,
        }
    )

    # Step 0: G=0 => 0 kW, pump=0
    assert res["useful_thermal_power_kw"][0] == 0.0
    assert res["pump_electric_power_kw"][0] == 0.0

    # Step 1: raw = (0.80*800 - 2.5*40 - 0.008*1600) = 527.2 kW -> capped at 500 kW
    expected_raw_1 = 0.80 * 800.0 - 2.5 * 40.0 - 0.008 * 40.0 * 40.0
    assert res["useful_thermal_power_kw"][1] == pytest.approx(500.0)
    assert res["stagnation_clipped_power_kw"][1] == pytest.approx(
        expected_raw_1 - 500.0
    )
    assert res["pump_electric_power_kw"][1] == pytest.approx(2.0 + 0.02 * 500.0)

    # Step 2: T_m=110 >= 105 => stagnation shuts loop off, clips all raw heat
    expected_raw_2 = 0.80 * 900.0 - 2.5 * 85.0 - 0.008 * 85.0 * 85.0
    assert res["useful_thermal_power_kw"][2] == 0.0
    assert res["stagnation_clipped_power_kw"][2] == pytest.approx(expected_raw_2)
    assert res["pump_electric_power_kw"][2] == 0.0

    # Step 3: K(60)=0.85, G_eff=850, dT=30 => (0.80*850 - 2.5*30 - 0.008*900) = 597.8 -> capped 500
    assert res["stagnation_steps"] == 3
    assert res["specific_yield_kwh_m2"] == pytest.approx(
        res["total_useful_thermal_kwh"] / 1000.0
    )

    # Split beam + diffuse mode
    res_split = stp.calculate_solar_collector_field(
        {
            "collector_area_m2": 500.0,
            "poa_beam_w_m2": [600.0],
            "poa_diffuse_w_m2": [200.0],
            "ambient_temp_c": 20.0,
            "mean_fluid_temp_c": 50.0,
            "incidence_angle_deg": 60.0,
            "diffuse_iam": 0.90,
            "iam_b0": 0.15,
        }
    )
    g_eff_exp = 0.85 * 600.0 + 0.90 * 200.0
    assert res_split["effective_irradiance_w_m2"][0] == pytest.approx(g_eff_exp)


# ---------------------------------------------------------------------------
# 3. Stratified Multi-Layer PTES Physics & DOP853 ODE Parity (< 1e-7 degC)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("n_layers", [3, 5, 8, 10])
def test_stratified_ptes_matches_dop853_ode_idle_and_active(n_layers: int) -> None:
    """Verify exact matrix-exponential PTES integrator vs scipy DOP853 to < 1e-7 degC."""
    geom = stp.calculate_ptes_geometry(
        {
            "volume_m3": 60_000.0,
            "depth_m": 15.0,
            "sidewall_slope_deg": 30.0,
            "n_layers": n_layers,
            "u_lid_w_m2_k": 0.18,
            "u_side_w_m2_k": 0.28,
            "u_bot_w_m2_k": 0.22,
            "water_conductivity_w_m_k": 0.64,
            "eddy_conductivity_w_m_k": 1.20,  # elevated mixing to stress inter-layer coupling
            "dt_hours": 24.0,
        }
    )
    assert math.fsum(geom["layer_volumes_m3"]) == pytest.approx(60_000.0, rel=1e-12)

    init_temps = [90.0 - 45.0 * i / (n_layers - 1) for i in range(n_layers)]
    n_steps = 30  # 30 days
    dt_hours = 24.0
    dt_s = dt_hours * 3600.0

    t_amb = [8.0 + 10.0 * math.sin(2.0 * math.pi * k / 30.0) for k in range(n_steps)]
    q_ch = [400.0 if k < 10 else 0.0 for k in range(n_steps)]
    q_dis = [0.0 if k < 20 else 350.0 for k in range(n_steps)]

    # Direct heat into the top layer via layer_heat_input_kw (the plain ODE source term);
    # charge_power_kw is stratified plug flow and is covered separately.
    layer_q = [[q_ch[k] - q_dis[k]] + [0.0] * (n_layers - 1) for k in range(n_steps)]
    res = stp.simulate_stratified_ptes(
        {
            "geometry": geom,
            "n_steps": n_steps,
            "dt_hours": dt_hours,
            "initial_layer_temps_c": init_temps,
            "ambient_temp_c": t_amb,
            "ground_temp_c": 10.0,
            "layer_heat_input_kw": layer_q,
            "enable_buoyancy_mixing": False,
        }
    )

    # Independent DOP853 step-by-step ODE integration
    t_curr = np.array(init_temps, dtype=np.float64)
    max_err_c = 0.0
    for k in range(n_steps):
        q_vec = [0.0] * n_layers
        q_vec[0] = q_ch[k] - q_dis[k]
        ode = stp.build_stratified_ptes_ode_system(
            geom,
            ambient_temp_c=t_amb[k],
            ground_temp_c=10.0,
            layer_heat_input_kw=q_vec,
        )
        mat_a = np.array(ode["matrix_a"], dtype=np.float64)
        vec_b = np.array(ode["vector_b"], dtype=np.float64)

        sol = solve_ivp(
            lambda _t, y: mat_a @ y + vec_b,
            (0.0, dt_s),
            t_curr,
            method="DOP853",
            rtol=1e-12,
            atol=1e-12,
        )
        assert sol.success
        t_curr = sol.y[:, -1]
        step_err = float(
            np.max(np.abs(t_curr - np.array(res["layer_temperatures_c"][k + 1])))
        )
        max_err_c = max(max_err_c, step_err)

    assert max_err_c < 1e-7
    assert res["energy_balance_error_kwh"] < 1e-6
    assert res["total_heat_loss_kwh"] > 0.0


def test_stratified_ptes_advective_flow_dop853_parity() -> None:
    """Verify stratified charging/discharging advective mass flow ODE vs DOP853 (< 1e-7 degC)."""
    geom = stp.calculate_ptes_geometry(
        {
            "volume_m3": 30_000.0,
            "depth_m": 12.0,
            "sidewall_slope_deg": 32.0,
            "n_layers": 6,
        }
    )
    init_temps = [85.0, 76.0, 68.0, 58.0, 48.0, 40.0]
    m_ch = [40.0, 40.0, 0.0, 0.0, 25.0, 0.0]
    m_dis = [0.0, 0.0, 35.0, 35.0, 0.0, 20.0]
    dt_hours = 4.0
    dt_s = dt_hours * 3600.0

    res = stp.simulate_stratified_ptes(
        {
            "geometry": geom,
            "dt_hours": dt_hours,
            "initial_layer_temps_c": init_temps,
            "ambient_temp_c": [12.0] * len(m_ch),
            "ground_temp_c": 9.0,
            "charge_flow_kg_s": m_ch,
            "charge_inlet_temp_c": 88.0,
            "discharge_flow_kg_s": m_dis,
            "discharge_return_temp_c": 38.0,
            "enable_buoyancy_mixing": False,
        }
    )

    t_curr = np.array(init_temps, dtype=np.float64)
    max_err_c = 0.0
    for k in range(len(m_ch)):
        ode = stp.build_stratified_ptes_ode_system(
            geom,
            ambient_temp_c=12.0,
            ground_temp_c=9.0,
            charge_flow_kg_s=m_ch[k],
            charge_inlet_temp_c=88.0,
            discharge_flow_kg_s=m_dis[k],
            discharge_return_temp_c=38.0,
        )
        mat_a = np.array(ode["matrix_a"], dtype=np.float64)
        vec_b = np.array(ode["vector_b"], dtype=np.float64)
        sol = solve_ivp(
            lambda _t, y: mat_a @ y + vec_b,
            (0.0, dt_s),
            t_curr,
            method="DOP853",
            rtol=1e-12,
            atol=1e-12,
        )
        assert sol.success
        t_curr = sol.y[:, -1]
        err = float(
            np.max(np.abs(t_curr - np.array(res["layer_temperatures_c"][k + 1])))
        )
        max_err_c = max(max_err_c, err)

    assert max_err_c < 1e-7
    assert res["energy_balance_error_kwh"] < 1e-8


def test_stratified_ptes_buoyancy_mixing_and_adiabatic_limit() -> None:
    # Adiabatic vertical-wall pit (slope=90 deg, U=0 => alpha == 1.0, zero heat loss)
    geom_ad = stp.calculate_ptes_geometry(
        {
            "volume_m3": 10_000.0,
            "depth_m": 10.0,
            "sidewall_slope_deg": 90.0,
            "n_layers": 4,
            "u_lid_w_m2_k": 0.0,
            "u_side_w_m2_k": 0.0,
            "u_bot_w_m2_k": 0.0,
        }
    )
    assert geom_ad["equivalent_alpha"] == 1.0
    assert math.isinf(geom_ad["thermal_time_constant_hours"])

    # Inject heat into bottom layer to force thermal inversion -> buoyancy mixing restores T0>=T1>=T2>=T3
    res_mix = stp.simulate_stratified_ptes(
        {
            "geometry": geom_ad,
            "n_steps": 3,
            "dt_hours": 1.0,
            "initial_layer_temps_c": [50.0, 50.0, 50.0, 50.0],
            "ambient_temp_c": 10.0,
            "layer_heat_input_kw": [[0.0, 0.0, 0.0, 5000.0]] * 3,
            "enable_buoyancy_mixing": True,
        }
    )
    final_t = res_mix["layer_temperatures_c"][-1]
    for i in range(len(final_t) - 1):
        assert final_t[i] >= final_t[i + 1] - 1e-12
    assert res_mix["total_heat_loss_kwh"] == pytest.approx(0.0, abs=1e-12)
    assert res_mix["energy_balance_error_kwh"] < 1e-9


def test_stratified_plug_flow_keeps_layers_between_return_and_supply_temps() -> None:
    """Charge power enters as t_max inflow at the top with the return drawn from the bottom.

    Before the fix the whole charge was injected as heat into layer 0, which heated it far
    above the supply temperature while the rest of the pit stayed cold.
    """
    geom = stp.calculate_ptes_geometry(
        {
            "volume_m3": 60_000.0,
            "depth_m": 15.0,
            "sidewall_slope_deg": 30.0,
            "n_layers": 6,
            "u_lid_w_m2_k": 0.0,
            "u_side_w_m2_k": 0.0,
            "u_bot_w_m2_k": 0.0,
        }
    )
    t_min, t_max = geom["t_min_c"], geom["t_max_c"]
    cap_kwh = geom["total_capacitance_j_k"] / 3.6e6
    usable = geom["usable_capacity_kwh"]
    # 0.5 * usable in, 0.75 * usable out, then 0.9 * usable in again (net +0.65 usable).
    q_ch = [usable * 0.5 / 100.0] * 100 + [0.0] * 150 + [usable * 0.9 / 100.0] * 100
    q_dis = [0.0] * 100 + [usable * 0.75 / 150.0] * 150 + [0.0] * 100
    res = stp.simulate_stratified_ptes(
        {
            "geometry": geom,
            "dt_hours": 1.0,
            "initial_layer_temps_c": [t_min + 0.3 * (t_max - t_min)] * 6,
            "ambient_temp_c": 5.0,
            "charge_power_kw": q_ch,
            "discharge_power_kw": q_dis,
        }
    )
    for layer_t in res["layer_temperatures_c"]:
        assert all(t_min - 1e-6 <= t <= t_max + 1e-6 for t in layer_t)
    # Lossless pit: every requested kWh is stored/extracted, so the mean temperature is
    # exactly the energy-implied one: 0.3 + 0.5 - 0.75 + 0.9 = 0.95 of the usable range.
    assert res["total_unserved_charge_kwh"] == pytest.approx(0.0, abs=1e-6)
    assert res["total_unserved_discharge_kwh"] == pytest.approx(0.0, abs=1e-6)
    assert res["mean_temperature_c"][-1] == pytest.approx(
        t_min + 0.95 * (t_max - t_min), abs=1e-9
    )
    assert res["total_advective_heat_in_kwh"] == pytest.approx(0.65 * usable, rel=1e-12)
    assert res["energy_balance_error_kwh"] < 1e-6 * cap_kwh

    # Overcharging a full pit only fills it to the supply temperature; the excess is unserved.
    res_full = stp.simulate_stratified_ptes(
        {
            "geometry": geom,
            "dt_hours": 1.0,
            "initial_layer_temps_c": [t_max - 1.0] * 6,
            "ambient_temp_c": 5.0,
            "charge_power_kw": [cap_kwh * 3.0],
        }
    )
    assert res_full["layer_temperatures_c"][-1] == pytest.approx([t_max] * 6, abs=1e-9)
    assert res_full["total_unserved_charge_kwh"] == pytest.approx(
        cap_kwh * 2.0, rel=1e-9
    )


# ---------------------------------------------------------------------------
# 4. Booster Heat Pump COP Tests
# ---------------------------------------------------------------------------
def test_booster_hp_cop_physics_and_clamps() -> None:
    cop_low_src = stp.calculate_booster_hp_cop(10.0, 75.0, carnot_efficiency=0.50)
    cop_high_src = stp.calculate_booster_hp_cop(50.0, 75.0, carnot_efficiency=0.50)
    assert cop_high_src > cop_low_src
    assert cop_low_src == pytest.approx(0.50 * (75.0 + 273.15) / 65.0)
    # Zero/negative lift clamps to max_cop
    assert stp.calculate_booster_hp_cop(80.0, 75.0, max_cop=6.5) == 6.5
    # Extreme lift clamps to min_cop
    assert (
        stp.calculate_booster_hp_cop(-40.0, 95.0, carnot_efficiency=0.30, min_cop=1.5)
        == 1.5
    )


# ---------------------------------------------------------------------------
# 5. >= 100 Randomized HiGHS LP Parity Checks (< 1e-9 EUR)
# ---------------------------------------------------------------------------
def test_randomized_highs_lp_parity_over_120_scenarios() -> None:
    """Verify exact Backward Slope Trick DP vs scipy HiGHS LP across 120 diverse scenarios."""
    rng = random.Random(20260338)
    terminal_modes = ["free", "cyclic_ge", "cyclic_eq", "fixed", "range"]

    for trial in range(120):
        # Vary horizon, decay regimes (including alpha==0, subnormal, tiny, heavy, seasonal)
        if trial < 10:
            n_steps = rng.randint(4, 36)
            alpha = 0.0
        elif trial < 18:
            n_steps = rng.randint(4, 30)
            alpha = rng.choice([1e-315, 1e-305, 1e-250, 1e-120, 1e-12, 1e-4])
        elif trial < 35:
            n_steps = rng.randint(20, 80)
            alpha = rng.uniform(0.25, 0.88)
        elif trial < 40:
            # Long-horizon heavy decay (alpha**T << 1e-50)
            n_steps = 400
            alpha = rng.uniform(0.50, 0.85)
        else:
            n_steps = rng.randint(6, 72)
            alpha = rng.uniform(0.92, 1.0)

        dt = rng.choice([0.25, 0.5, 1.0, 2.0])
        e_min = rng.uniform(0.0, 50.0)
        e_cap = e_min + rng.uniform(200.0, 4000.0)
        e0 = rng.uniform(e_min, e_cap)

        p_ch = rng.uniform(50.0, 500.0)
        p_dis = rng.uniform(50.0, 500.0)
        eta_c = 1.0 if trial % 11 == 0 else rng.uniform(0.78, 0.99)
        eta_d = 1.0 if trial % 13 == 0 else rng.uniform(0.78, 0.99)

        hp_max = 0.0 if trial % 9 == 0 else rng.uniform(40.0, 400.0)
        hp_cop = [rng.uniform(2.0, 5.5) for _ in range(n_steps)]
        demand = [rng.uniform(10.0, 350.0) for _ in range(n_steps)]
        solar = [
            0.0 if rng.random() < 0.3 else rng.uniform(0.0, 450.0)
            for _ in range(n_steps)
        ]

        # Include negative electricity prices regularly (some strongly negative!)
        if trial % 3 == 0:
            elec_p = [rng.uniform(-0.35, 0.30) for _ in range(n_steps)]
        else:
            elec_p = [rng.uniform(-0.08, 0.25) for _ in range(n_steps)]
        bk_p = [rng.uniform(0.04, 0.22) for _ in range(n_steps)]

        c_ch = 0.0 if trial % 5 == 0 else rng.uniform(0.0, 0.03)
        c_dis = 0.0 if trial % 7 == 0 else rng.uniform(0.0, 0.03)
        pump_frac = rng.choice([0.0, 0.01, 0.025])

        # Optionally finite backup capacity (guaranteed feasible by sizing above demand + charge)
        if trial % 4 == 0:
            bk_max: float | None = max(demand) + p_ch + 100.0
        else:
            bk_max = None

        allow_curt = True
        if trial % 17 == 0 and all(s <= d for s, d in zip(solar, demand)):
            allow_curt = False

        # Determine forward reachability to pick guaranteed-feasible terminal constraints
        alpha_eff = 0.0 if alpha < 1e-300 else alpha
        f_lo, f_hi = e0, e0
        for _ in range(n_steps):
            f_lo = max(e_min, alpha_eff * f_lo - p_dis * dt / eta_d)
            f_hi = min(e_cap, alpha_eff * f_hi + eta_c * p_ch * dt)

        mode = terminal_modes[trial % len(terminal_modes)]
        term_kwargs: dict[str, Any] = {"terminal_mode": mode}
        # Avoid HiGHS simplex basis singularity when alpha**T < 1e-8 on exact boundary
        highs_ill_cond_boundary = alpha_eff > 0.0 and (
            alpha_eff < 1e-4 or (alpha_eff**n_steps) < 1e-8
        )
        if mode == "cyclic_ge" and e0 > f_hi - 1e-6:
            mode = "fixed"
            tgt_fb = f_lo + 0.9 * (f_hi - f_lo) if highs_ill_cond_boundary else f_hi
            term_kwargs = {"terminal_mode": "fixed", "terminal_target_kwh": tgt_fb}
        elif mode == "cyclic_eq" and not (f_lo + 1e-6 <= e0 <= f_hi - 1e-6):
            mode = "fixed"
            term_kwargs = {
                "terminal_mode": "fixed",
                "terminal_target_kwh": 0.5 * (f_lo + f_hi),
            }
        elif mode == "fixed":
            if highs_ill_cond_boundary:
                hi_safe = (
                    min(f_hi, eta_c * p_ch * dt)
                    if alpha_eff < 1e-4
                    else f_lo + 0.95 * (f_hi - f_lo)
                )
                lo_safe = (
                    min(f_lo, hi_safe)
                    if alpha_eff < 1e-4
                    else f_lo + 0.05 * (f_hi - f_lo)
                )
                tgt = rng.uniform(lo_safe, hi_safe)
            elif trial % 10 == 3:
                tgt = f_hi
            elif trial % 10 == 8:
                tgt = f_lo
            else:
                tgt = rng.uniform(f_lo, f_hi)
            term_kwargs["terminal_target_kwh"] = tgt
        elif mode == "range":
            a_r = rng.uniform(f_lo, f_hi)
            b_r = rng.uniform(f_lo, f_hi)
            term_kwargs["terminal_min_kwh"] = min(a_r, b_r)
            term_kwargs["terminal_max_kwh"] = max(a_r, b_r)

        params: dict[str, Any] = {
            "demand_kw": demand,
            "solar_available_kw": solar,
            "electricity_price_eur_per_kwh": elec_p,
            "backup_heat_price_eur_per_kwh": bk_p,
            "dt_hours": dt,
            "ptes_capacity_kwh": e_cap,
            "ptes_min_soc_kwh": e_min,
            "ptes_initial_soc_kwh": e0,
            "ptes_max_charge_kw": p_ch,
            "ptes_max_discharge_kw": p_dis,
            "eta_charge": eta_c,
            "eta_discharge": eta_d,
            "alpha": alpha,
            "charge_cost_eur_per_kwh": c_ch,
            "discharge_cost_eur_per_kwh": c_dis,
            "hp_max_thermal_kw": hp_max,
            "hp_cop": hp_cop,
            "backup_max_power_kw": bk_max,
            "solar_pump_electric_fraction": pump_frac,
            "allow_solar_curtailment": allow_curt,
            **term_kwargs,
        }

        dp_res = stp.optimize_seasonal_ptes_dispatch(params)
        highs_obj, _ = _solve_dispatch_highs_lp(params)

        assert math.isfinite(dp_res["optimized_cost_eur"])
        assert abs(dp_res["optimized_cost_eur"] - highs_obj) < 1e-9, (
            f"Trial {trial} (T={n_steps}, alpha={alpha}, mode={mode}): "
            f"DP={dp_res['optimized_cost_eur']} vs HiGHS={highs_obj}"
        )
        assert dp_res["optimized_cost_eur"] <= dp_res["baseline_cost_eur"] + 1e-9
        assert dp_res["max_bus_balance_error_kwh"] < 1e-9
        assert dp_res["storage_balance_error_kwh"] < 1e-8
        assert dp_res["system_energy_balance_error_kwh"] < 1e-8


def test_equilibrium_boundary_terminal_targets_exact_highs_parity() -> None:
    """Stress exact reachable equilibrium boundaries E_T == fwd_max[T] and fwd_min[T]."""
    n_steps = 80
    alpha = 0.90
    e_min, e_max, e0 = 50.0, 2000.0, 400.0
    p_ch, p_dis = 120.0, 100.0
    eta_c, eta_d = 0.95, 0.92

    # Compute exact forward boundaries
    f_lo, f_hi = e0, e0
    for _ in range(n_steps):
        f_lo = max(e_min, alpha * f_lo - p_dis / eta_d)
        f_hi = min(e_max, alpha * f_hi + eta_c * p_ch)

    for tgt in (f_lo, f_hi):
        params: dict[str, Any] = {
            "demand_kw": [150.0 + 30.0 * math.sin(t * 0.2) for t in range(n_steps)],
            "solar_available_kw": [
                max(0.0, 200.0 * math.cos(t * 0.15)) for t in range(n_steps)
            ],
            "electricity_price_eur_per_kwh": [
                0.05 + 0.10 * math.sin(t * 0.3) for t in range(n_steps)
            ],
            "backup_heat_price_eur_per_kwh": [0.085] * n_steps,
            "ptes_capacity_kwh": e_max,
            "ptes_min_soc_kwh": e_min,
            "ptes_initial_soc_kwh": e0,
            "ptes_max_charge_kw": p_ch,
            "ptes_max_discharge_kw": p_dis,
            "eta_charge": eta_c,
            "eta_discharge": eta_d,
            "alpha": alpha,
            "hp_max_thermal_kw": 200.0,
            "hp_cop": 3.2,
            "terminal_mode": "fixed",
            "terminal_target_kwh": tgt,
        }
        dp_res = stp.optimize_seasonal_ptes_dispatch(params)
        highs_obj, _ = _solve_dispatch_highs_lp(params)
        assert abs(dp_res["optimized_cost_eur"] - highs_obj) < 1e-9
        assert abs(dp_res["soc_kwh"][-1] - tgt) < 1e-7
        assert dp_res["optimized_cost_eur"] <= dp_res["baseline_cost_eur"] + 1e-9


# ---------------------------------------------------------------------------
# 6. >= 200 Baseline-Dominance & Edge-Case Fuzz Trials
# ---------------------------------------------------------------------------
def test_baseline_dominance_and_edge_case_fuzz_220_trials() -> None:
    """Fuzz 220 diverse seasonal/edge scenarios verifying optimized <= baseline unconditionally."""
    rng = random.Random(3382026)

    for trial in range(220):
        n_steps = rng.choice([1, 2, 3, 5, 12, 24, 48, 96])
        alpha = rng.choice([0.0, 1e-320, 1e-180, 0.1, 0.5, 0.85, 0.99, 0.9999, 1.0])
        dt = rng.choice([0.25, 1.0, 4.0])
        e_min = rng.uniform(0.0, 100.0)
        e_max = e_min + rng.choice([0.0, 10.0, 500.0, 5000.0])
        e0 = rng.uniform(e_min, e_max)
        p_ch = rng.choice([0.0, 50.0, 300.0])
        p_dis = rng.choice([0.0, 50.0, 300.0])
        eta_c = rng.uniform(0.70, 1.0)
        eta_d = rng.uniform(0.70, 1.0)

        demand = [rng.uniform(0.0, 250.0) for _ in range(n_steps)]
        solar = [rng.uniform(0.0, 350.0) for _ in range(n_steps)]
        elec_p = [rng.uniform(-0.25, 0.35) for _ in range(n_steps)]
        bk_p = [rng.uniform(0.02, 0.25) for _ in range(n_steps)]
        hp_max = rng.choice([0.0, 100.0, 400.0])
        hp_cop = rng.uniform(1.8, 6.0)
        tp_cost = rng.choice([0.0, 0.005, 0.02])

        # Compute feasible forward trajectory; skip mathematically infeasible combos
        a_eff = 0.0 if alpha < 1e-300 else alpha
        if a_eff * e_max + eta_c * p_ch * dt < e_min:
            e_min = 0.0
            e0 = min(e0, e_max)
        f_lo, f_hi = e0, e0
        for _ in range(n_steps):
            f_lo = max(e_min, a_eff * f_lo - p_dis * dt / eta_d)
            f_hi = min(e_max, a_eff * f_hi + eta_c * p_ch * dt)
        if f_lo > f_hi:
            e_min = 0.0
            e0 = min(e0, e_max)
            f_lo, f_hi = e0, e0
            for _ in range(n_steps):
                f_lo = max(e_min, a_eff * f_lo - p_dis * dt / eta_d)
                f_hi = min(e_max, a_eff * f_hi + eta_c * p_ch * dt)

        mode = rng.choice(["free", "fixed", "range", "cyclic_ge", "cyclic_eq"])
        term_args: dict[str, Any] = {"terminal_mode": mode}
        if mode == "fixed":
            term_args["terminal_target_kwh"] = rng.uniform(f_lo, f_hi)
        elif mode == "range":
            r1 = rng.uniform(f_lo, f_hi)
            r2 = rng.uniform(f_lo, f_hi)
            term_args["terminal_min_kwh"] = min(r1, r2)
            term_args["terminal_max_kwh"] = max(r1, r2)
        elif mode == "cyclic_ge" and e0 > f_hi:
            term_args = {"terminal_mode": "free"}
        elif mode == "cyclic_eq" and not (f_lo <= e0 <= f_hi):
            term_args = {"terminal_mode": "free"}

        res = stp.optimize_seasonal_ptes_dispatch(
            {
                "demand_kw": demand,
                "solar_available_kw": solar,
                "electricity_price_eur_per_kwh": elec_p,
                "backup_heat_price_eur_per_kwh": bk_p,
                "dt_hours": dt,
                "ptes_capacity_kwh": e_max,
                "ptes_min_soc_kwh": e_min,
                "ptes_initial_soc_kwh": e0,
                "ptes_max_charge_kw": p_ch,
                "ptes_max_discharge_kw": p_dis,
                "eta_charge": eta_c,
                "eta_discharge": eta_d,
                "alpha": alpha,
                "throughput_cost_eur_per_kwh": tp_cost,
                "hp_max_thermal_kw": hp_max,
                "hp_cop": hp_cop,
                **term_args,
            }
        )

        assert math.isfinite(res["optimized_cost_eur"])
        assert math.isfinite(res["baseline_cost_eur"])
        assert res["optimized_cost_eur"] <= res["baseline_cost_eur"] + 1e-9, (
            f"Dominance violated on trial {trial}: opt={res['optimized_cost_eur']} > base={res['baseline_cost_eur']}"
        )
        assert res["max_bus_balance_error_kwh"] < 1e-8
        assert res["storage_balance_error_kwh"] < 1e-7
        assert res["system_energy_balance_error_kwh"] < 1e-7
        for s_val in res["soc_kwh"]:
            assert e_min - 1e-7 <= s_val <= e_max + 1e-7
        for s_val in res["baseline_soc_kwh"]:
            assert e_min - 1e-7 <= s_val <= e_max + 1e-7


# ---------------------------------------------------------------------------
# 7. Annual 8,760h & 35,040-Step Runs (Realistic SDH + Heavy-Decay Stability)
# ---------------------------------------------------------------------------
def _make_seasonal_sdh_profiles(
    n_steps: int, dt_hours: float
) -> tuple[
    list[float], list[float], list[float], list[float], list[float], list[float]
]:
    """Generate synthetic Northern European annual SDH profiles."""
    demand: list[float] = []
    irrad: list[float] = []
    t_amb: list[float] = []
    inc_ang: list[float] = []
    elec_p: list[float] = []
    src_t: list[float] = []

    for step in range(n_steps):
        hour = step * dt_hours
        day_frac = (hour % 24.0) / 24.0
        year_frac = (hour / 8760.0) % 1.0
        season_cos = math.cos(2.0 * math.pi * (year_frac - 0.5))  # +1 summer, -1 winter

        # Heating demand peaks in winter, low DHW baseline in summer
        d_kw = 1800.0 - 1300.0 * season_cos + 250.0 * math.sin(2.0 * math.pi * day_frac)
        demand.append(max(250.0, d_kw))

        # Ambient temp: 2 degC winter to 22 degC summer
        t_a = 12.0 + 10.0 * season_cos - 3.0 * math.cos(2.0 * math.pi * day_frac)
        t_amb.append(t_a)

        # Solar POA irradiance (daytime bell curve, higher in summer)
        sun_elev = math.sin(math.pi * max(0.0, min(1.0, (day_frac - 0.25) / 0.5)))
        if 0.25 < day_frac < 0.75:
            g_peak = 300.0 + 600.0 * max(0.0, 0.5 * (season_cos + 1.0))
            g_t = g_peak * sun_elev
            theta = 15.0 + 55.0 * (1.0 - sun_elev)
        else:
            g_t = 0.0
            theta = 90.0
        irrad.append(g_t)
        inc_ang.append(theta)

        # ToU electricity price with occasional negative wind/solar surplus hours
        p_e = (
            0.09
            + 0.06 * math.sin(2.0 * math.pi * day_frac - 1.0)
            - 0.04 * season_cos
            - (0.11 if (step % 37 == 0 and season_cos > 0.2) else 0.0)
        )
        elec_p.append(p_e)

        # PTES/source temperature higher in late summer, lower in late winter
        src_t.append(55.0 + 20.0 * math.cos(2.0 * math.pi * (year_frac - 0.62)))

    return demand, irrad, t_amb, inc_ang, elec_p, src_t


def test_annual_8760h_integrated_sdh_ptes_and_highs_parity() -> None:
    """Full 8,760h Northern European SDH+PTES run + exact HiGHS LP parity."""
    n_steps = 8760
    dt_hours = 1.0
    demand, irrad, t_amb, inc_ang, elec_p, src_t = _make_seasonal_sdh_profiles(
        n_steps, dt_hours
    )

    params: dict[str, Any] = {
        "dt_hours": dt_hours,
        "collector": {
            "collector_area_m2": 35_000.0,
            "poa_irradiance_w_m2": irrad,
            "ambient_temp_c": t_amb,
            "mean_fluid_temp_c": 65.0,
            "incidence_angle_deg": inc_ang,
            "eta0": 0.81,
            "a1_w_m2_k": 2.4,
            "a2_w_m2_k2": 0.008,
            "iam_model": "ashrae",
            "iam_b0": 0.14,
            "pump_electric_fraction": 0.015,
        },
        "ptes": {
            "volume_m3": 60_000.0,
            "depth_m": 15.0,
            "sidewall_slope_deg": 30.0,
            "n_layers": 6,
            "ptes_max_charge_kw": 25_000.0,
            "ptes_max_discharge_kw": 5_000.0,
            "eta_charge": 0.98,
            "eta_discharge": 0.98,
            "initial_soc_fraction": 0.35,
            "throughput_cost_eur_per_kwh": 0.001,
        },
        "demand_kw": demand,
        "electricity_price_eur_per_kwh": elec_p,
        "fuel_price_eur_per_kwh": 0.075,
        "heat_pump": {
            "max_thermal_kw": 2500.0,
            "source_temp_c": src_t,
            "supply_temp_c": 75.0,
            "carnot_efficiency": 0.50,
            "om_eur_per_kwh": 0.002,
        },
        "backup": {
            "max_power_kw": 5000.0,
            "efficiency": 0.92,
            "emission_factor_kg_per_kwh_fuel": 0.202,
        },
        "economics": {
            "collector_capex_eur_per_m2": 240.0,
            "ptes_capex_eur_per_m3": 42.0,
            "hp_capex_eur_per_kw": 650.0,
            "discount_rate": 0.05,
            "project_lifetime_years": 25,
            "grid_emission_factor_kg_per_kwh": 0.22,
        },
        "terminal_mode": "cyclic_ge",
        "run_stratified_simulation": True,
    }

    res = stp.calculate_solar_thermal_ptes(params)
    disp = res["dispatch"]
    kpis = res["kpis"]
    strat = res["stratified_ptes"]

    assert disp["n_steps"] == 8760
    assert disp["optimized_cost_eur"] < disp["baseline_cost_eur"]
    assert disp["soc_kwh"][-1] >= disp["soc_kwh"][0] - 1e-7
    assert 10.0 < kpis["solar_fraction_pct"] <= 100.0
    assert 0.0 < kpis["ptes_utilization_efficiency"] <= 1.0
    assert kpis["lcoh_eur_per_mwh"] > 0.0
    assert kpis["lcoh_eur_per_mwh"] < kpis["baseline_lcoh_eur_per_mwh"]
    assert kpis["co2_savings_tonnes"] > 0.0
    assert kpis["co2_reduction_pct"] > 0.0
    assert kpis["max_bus_balance_error_kwh"] < 1e-8
    assert kpis["storage_balance_error_kwh"] < 1e-7
    assert kpis["system_energy_balance_error_kwh"] < 1e-7
    assert strat is not None
    assert strat["energy_balance_error_kwh"] < 1e-4
    # Stratified run is driven by plug flow at t_max: no layer ever exceeds the supply
    # temperature (the old top-layer heat injection reached ~190 degC here).
    geo = res["ptes_geometry"]
    t_min, t_max = geo["t_min_c"], geo["t_max_c"]
    assert max(max(row) for row in strat["layer_temperatures_c"]) <= t_max + 1e-6
    # Same stored heat at start, and the end-state gap to the dispatch SoC is exactly the
    # difference between pit and lumped dispatch losses plus heat the pit could not deliver.
    cap_kwh = geo["total_capacitance_j_k"] / 3.6e6
    soc0 = 0.35 * geo["usable_capacity_kwh"]
    assert cap_kwh * (strat["mean_temperature_c"][0] - t_min) == pytest.approx(
        soc0, rel=1e-12
    )
    gap_kwh = cap_kwh * (strat["mean_temperature_c"][-1] - t_min) - disp["soc_kwh"][-1]
    expected_gap_kwh = (
        disp["total_standby_loss_kwh"]
        - strat["total_heat_loss_kwh"]
        - strat["total_unserved_charge_kwh"]
        + strat["total_unserved_discharge_kwh"]
    )
    assert gap_kwh == pytest.approx(expected_gap_kwh, abs=1e-2)
    # The dispatch loses the T_min-to-surroundings part of UA (T - T_env) as a constant
    # standby offset, so both models lose about the same heat and end at the same state.
    assert disp["total_standby_loss_waived_kwh"] == pytest.approx(0.0, abs=1e-9)
    assert disp["total_baseline_standby_loss_waived_kwh"] == pytest.approx(
        0.0, abs=1e-9
    )
    assert disp["baseline_cost_eur"] >= disp["optimized_cost_eur"]
    assert strat["total_heat_loss_kwh"] == pytest.approx(
        disp["total_standby_loss_kwh"], rel=0.02
    )
    assert strat["total_unserved_charge_kwh"] == pytest.approx(0.0, abs=1e-6)
    assert strat["total_unserved_discharge_kwh"] == pytest.approx(0.0, abs=1e-6)
    t_end_dispatch = t_min + disp["soc_kwh"][-1] / cap_kwh
    assert abs(strat["mean_temperature_c"][-1] - t_end_dispatch) < 0.5
    # The mean never drops below T_min, but a stratified pit near empty keeps its bottom
    # water below T_min and ground losses cool it further (1.7 K at worst in spring);
    # real PTES bottoms also run below the return temperature. Ground (10 degC) is the
    # physical floor; T_min - 2 K is the regression bound.
    min_layer_t = min(min(row) for row in strat["layer_temperatures_c"])
    assert min_layer_t >= 10.0
    assert min_layer_t >= t_min - 2.0

    # Independent 8,760h HiGHS LP parity check (< 1e-9 EUR)
    lp_in: dict[str, Any] = {
        "demand_kw": demand,
        "solar_available_kw": res["collector"]["useful_thermal_power_kw"],
        "electricity_price_eur_per_kwh": elec_p,
        "fuel_price_eur_per_kwh": 0.075,
        "backup_boiler_efficiency": 0.92,
        "dt_hours": 1.0,
        "ptes_capacity_kwh": res["ptes_geometry"]["usable_capacity_kwh"],
        "ptes_min_soc_kwh": 0.0,
        "ptes_initial_soc_kwh": 0.35 * res["ptes_geometry"]["usable_capacity_kwh"],
        "ptes_max_charge_kw": 25_000.0,
        "ptes_max_discharge_kw": 5_000.0,
        "eta_charge": 0.98,
        "eta_discharge": 0.98,
        "alpha": res["ptes_geometry"]["equivalent_alpha"],
        # Lumped loss to surroundings (lid -> air, sides/bottom -> 10 degC ground)
        # relative to T_min: E' = alpha E - (1 - alpha) C (T_min - T_env).
        "standby_offset_loss_kw": [
            (1.0 - geo["equivalent_alpha"])
            * cap_kwh
            * (
                t_min
                - (
                    geo["ua_lid_w_k"] * t_amb[k]
                    + (geo["ua_total_w_k"] - geo["ua_lid_w_k"]) * 10.0
                )
                / geo["ua_total_w_k"]
            )
            for k in range(n_steps)
        ],
        "throughput_cost_eur_per_kwh": 0.001,
        "hp_max_thermal_kw": 2500.0,
        "hp_cop": res["hp_cop_series"],
        "hp_om_eur_per_kwh": 0.002,
        "backup_max_power_kw": 5000.0,
        "solar_pump_electric_fraction": 0.015,
        "terminal_mode": "cyclic_ge",
    }
    highs_obj, _ = _solve_dispatch_highs_lp(lp_in)
    # 8,760h cyclic 3.76 GWh LP: relative agreement < 1e-12 (float64 ULP floor over 8,760 steps)
    assert disp["optimized_cost_eur"] == pytest.approx(highs_obj, rel=1e-12, abs=1e-9)


def test_standby_offset_loss_is_covered_or_waived_at_the_soc_bounds() -> None:
    """Constant standby loss d: E' = alpha E + u - d, waived only when no u can cover it."""
    base: dict[str, Any] = {
        "demand_kw": [50.0] * 4,
        "solar_available_kw": 0.0,
        "electricity_price_eur_per_kwh": 0.2,
        "backup_heat_price_eur_per_kwh": 0.08,
        "ptes_capacity_kwh": 100.0,
        "ptes_initial_soc_kwh": 10.0,
        "ptes_max_charge_kw": 0.0,
        "ptes_max_discharge_kw": 0.0,
        "alpha": 0.99,
        "standby_offset_loss_kw": 5.0,
    }
    penalty = stp._STANDBY_WAIVER_PENALTY_EUR_PER_KWH

    # No charging possible: 10 -> 4.9, then the floor holds and the rest is waived:
    # (5 - 0.99 * 4.9) + 5 + 5 = 10.149 kWh. Previously this would be infeasible.
    res = stp.optimize_seasonal_ptes_dispatch(base)
    assert res["soc_kwh"] == pytest.approx([10.0, 4.9, 0.0, 0.0, 0.0], abs=1e-12)
    assert res["total_standby_loss_waived_kwh"] == pytest.approx(10.149, abs=1e-12)
    assert res["optimized_cost_eur"] == pytest.approx(4 * 50.0 * 0.08, abs=1e-12)
    highs_obj, _ = _solve_dispatch_highs_lp(base)
    assert res["optimized_cost_eur"] + penalty * 10.149 == pytest.approx(
        highs_obj, rel=1e-9
    )

    # With charging available the boiler keeps the store at its floor: nothing waived.
    with_charge = {**base, "ptes_max_charge_kw": 20.0, "eta_charge": 1.0}
    res_ch = stp.optimize_seasonal_ptes_dispatch(with_charge)
    assert res_ch["total_standby_loss_waived_kwh"] == pytest.approx(0.0, abs=1e-12)
    assert min(res_ch["soc_kwh"]) >= -1e-12
    highs_ch, _ = _solve_dispatch_highs_lp(with_charge)
    assert res_ch["optimized_cost_eur"] == pytest.approx(highs_ch, rel=1e-12)

    # A heat gain (d < 0) into a full store that cannot discharge is waived at the ceiling.
    full_gain = {
        **base,
        "ptes_initial_soc_kwh": 100.0,
        "alpha": 1.0,
        "standby_offset_loss_kw": -5.0,
    }
    res_gain = stp.optimize_seasonal_ptes_dispatch(full_gain)
    assert res_gain["soc_kwh"] == pytest.approx([100.0] * 5, abs=1e-12)
    assert res_gain["total_standby_loss_waived_kwh"] == pytest.approx(-20.0, abs=1e-12)
    highs_gain, _ = _solve_dispatch_highs_lp(full_gain)
    assert res_gain["optimized_cost_eur"] + penalty * 20.0 == pytest.approx(
        highs_gain, rel=1e-9
    )


def test_baseline_pays_standby_offset_loss_and_never_beats_the_optimum() -> None:
    """The greedy baseline covers the standby offset like the optimizer, so it cannot win.

    Fuzz case seed 11 / trial 243: the baseline used to drain the store to E_min and then
    waive 0.59 kWh of standby loss for free, costing 7.866 EUR against the optimum's 7.978.
    """
    params: dict[str, Any] = {
        "demand_kw": [0.0, 0.0],
        "solar_available_kw": [38.06177445926193, 0.0],
        "electricity_price_eur_per_kwh": [0.2996451650458278, 0.2514855538948734],
        "backup_heat_price_eur_per_kwh": [0.06614203466117674, 0.020312754881907518],
        "dt_hours": 0.25,
        "ptes_capacity_kwh": 1000.0,
        "ptes_min_soc_kwh": 200.0,
        "ptes_initial_soc_kwh": 324.88151021791293,
        "ptes_max_charge_kw": 500.0,
        "ptes_max_discharge_kw": 5.0,
        "eta_charge": 0.7,
        "eta_discharge": 0.7,
        "alpha": 0.5,
        "hp_max_thermal_kw": 0.0,
        "backup_max_power_kw": 1000.0,
        "standby_offset_loss_kw": [0.11523887653871656, 2.370739709854754],
    }
    res = stp.optimize_seasonal_ptes_dispatch(params)
    assert res["total_standby_loss_waived_kwh"] == pytest.approx(0.0, abs=1e-12)
    assert res["total_baseline_standby_loss_waived_kwh"] == pytest.approx(
        0.0, abs=1e-12
    )
    assert res["baseline_cost_eur"] >= res["optimized_cost_eur"] - 1e-12
    # Baseline SoC obeys the same physics: E' = alpha E + eta_c q_ch - q_dis / eta_d - d.
    for k in range(2):
        e_next = (
            0.5 * res["baseline_soc_kwh"][k]
            + 0.7 * res["baseline_ptes_charge_kw"][k] * 0.25
            - res["baseline_ptes_discharge_kw"][k] * 0.25 / 0.7
            - params["standby_offset_loss_kw"][k] * 0.25
        )
        assert res["baseline_soc_kwh"][k + 1] == pytest.approx(e_next, abs=1e-9)


def test_35040_step_annual_and_heavy_decay_underflow_stability() -> None:
    """Verify 35,040-step (15-min) runs under realistic alpha AND heavy decay (alpha**T < 1e-308)."""
    n_steps = 35_040
    dt_hours = 0.25
    demand, irrad, _t_amb, _inc_ang, elec_p, _src_t = _make_seasonal_sdh_profiles(
        n_steps, dt_hours
    )
    # Approximate solar thermal power directly for fast 35,040-step dispatch stress test
    sol_kw = [max(0.0, 0.72 * g * 25.0) for g in irrad]

    # Case A: Realistic 15-min seasonal PTES retention
    res_realistic = stp.optimize_seasonal_ptes_dispatch(
        {
            "demand_kw": demand,
            "solar_available_kw": sol_kw,
            "electricity_price_eur_per_kwh": elec_p,
            "backup_heat_price_eur_per_kwh": 0.085,
            "dt_hours": dt_hours,
            "ptes_capacity_kwh": 3_000_000.0,
            "ptes_initial_soc_kwh": 1_000_000.0,
            "ptes_max_charge_kw": 20_000.0,
            "ptes_max_discharge_kw": 5_000.0,
            "eta_charge": 0.98,
            "eta_discharge": 0.98,
            "alpha": 0.999985,
            "hp_max_thermal_kw": 2000.0,
            "hp_cop": 3.5,
            "terminal_mode": "cyclic_ge",
        }
    )
    assert res_realistic["n_steps"] == 35_040
    assert math.isfinite(res_realistic["optimized_cost_eur"])
    assert (
        res_realistic["optimized_cost_eur"] <= res_realistic["baseline_cost_eur"] + 1e-9
    )
    assert res_realistic["max_bus_balance_error_kwh"] < 1e-8
    assert res_realistic["storage_balance_error_kwh"] < 1e-6

    # Case B: Extreme heavy decay where alpha**T == 0.0 (< 1e-308) in IEEE 754 float64!
    heavy_alpha = 0.90
    assert heavy_alpha**n_steps == 0.0  # confirms extreme float64 underflow regime
    res_heavy = stp.optimize_seasonal_ptes_dispatch(
        {
            "demand_kw": demand,
            "solar_available_kw": sol_kw,
            "electricity_price_eur_per_kwh": elec_p,
            "backup_heat_price_eur_per_kwh": 0.085,
            "dt_hours": dt_hours,
            "ptes_capacity_kwh": 100_000.0,
            "ptes_initial_soc_kwh": 20_000.0,
            "ptes_max_charge_kw": 10_000.0,
            "ptes_max_discharge_kw": 5_000.0,
            "eta_charge": 0.95,
            "eta_discharge": 0.95,
            "alpha": heavy_alpha,
            "hp_max_thermal_kw": 2000.0,
            "hp_cop": 3.2,
            "terminal_mode": "free",
        }
    )
    assert math.isfinite(res_heavy["optimized_cost_eur"])
    assert math.isfinite(res_heavy["baseline_cost_eur"])
    assert all(math.isfinite(v) for v in res_heavy["soc_kwh"])
    assert res_heavy["optimized_cost_eur"] <= res_heavy["baseline_cost_eur"] + 1e-9
    assert res_heavy["max_bus_balance_error_kwh"] < 1e-8
    assert res_heavy["storage_balance_error_kwh"] < 1e-6

    # Also verify exact HiGHS parity on 8,760h heavy decay (0.90**8760 == 0.0 < 1e-308!)
    n_8760 = 8760
    assert 0.90**n_8760 == 0.0
    d_8760, irr_8760, _, _, ep_8760, _ = _make_seasonal_sdh_profiles(n_8760, 1.0)
    sol_8760 = [max(0.0, 0.72 * g * 25.0) for g in irr_8760]
    params_8760_heavy: dict[str, Any] = {
        "demand_kw": d_8760,
        "solar_available_kw": sol_8760,
        "electricity_price_eur_per_kwh": ep_8760,
        "backup_heat_price_eur_per_kwh": 0.085,
        "dt_hours": 1.0,
        "ptes_capacity_kwh": 50_000.0,
        "ptes_initial_soc_kwh": 10_000.0,
        "ptes_max_charge_kw": 8_000.0,
        "ptes_max_discharge_kw": 4_000.0,
        "eta_charge": 0.95,
        "eta_discharge": 0.95,
        "alpha": 0.90,
        "hp_max_thermal_kw": 2000.0,
        "hp_cop": 3.2,
        "terminal_mode": "free",
    }
    res_8760_heavy = stp.optimize_seasonal_ptes_dispatch(params_8760_heavy)
    highs_8760_heavy, _ = _solve_dispatch_highs_lp(params_8760_heavy)
    assert abs(res_8760_heavy["optimized_cost_eur"] - highs_8760_heavy) < 1e-9
    assert (
        res_8760_heavy["optimized_cost_eur"]
        <= res_8760_heavy["baseline_cost_eur"] + 1e-9
    )


# ---------------------------------------------------------------------------
# 8. Edge Cases & Input Validation Coverage
# ---------------------------------------------------------------------------
def test_zero_demand_and_zero_discount_rate_economics() -> None:
    res = stp.calculate_solar_thermal_ptes(
        {
            "collector": {
                "collector_area_m2": 0.0,
                "poa_irradiance_w_m2": [0.0, 0.0, 0.0],
                "ambient_temp_c": 10.0,
                "mean_fluid_temp_c": 50.0,
            },
            "ptes": {
                "volume_m3": 10_000.0,
                "depth_m": 10.0,
                "sidewall_slope_deg": 45.0,
                "n_layers": 1,
                "ptes_max_charge_kw": 100.0,
                "ptes_max_discharge_kw": 100.0,
                "ptes_initial_soc_kwh": 0.0,
            },
            "demand_kw": [0.0, 0.0, 0.0],
            "electricity_price_eur_per_kwh": 0.10,
            "backup_heat_price_eur_per_kwh": 0.08,
            "heat_pump": {"max_thermal_kw": 0.0, "cop": 3.0},
            "economics": {"discount_rate": 0.0, "project_lifetime_years": 20},
            "run_stratified_simulation": False,
        }
    )
    assert res["stratified_ptes"] is None
    assert res["kpis"]["lcoh_eur_per_mwh"] == 0.0
    assert res["kpis"]["solar_fraction_pct"] == 0.0
    assert res["kpis"]["co2_reduction_pct"] == 0.0


def test_validation_errors() -> None:
    with pytest.raises(ValueError, match="Unsupported iam_model"):
        stp.calculate_iam(30.0, model="unknown")
    with pytest.raises(ValueError, match="b0 must be >= 0"):
        stp.calculate_iam(30.0, model="ashrae", b0=-0.1)
    with pytest.raises(ValueError, match="ambrosetti_r must be > 0"):
        stp.calculate_iam(30.0, model="ambrosetti", ambrosetti_r=0.0)
    with pytest.raises(ValueError, match="finite"):
        stp.calculate_iam(float("nan"))
    with pytest.raises(ValueError, match="finite"):
        stp.calculate_iam(True)

    with pytest.raises(ValueError, match="collector_area_m2"):
        stp.calculate_solar_collector_field(
            {
                "collector_area_m2": -1.0,
                "poa_irradiance_w_m2": [100.0],
                "ambient_temp_c": 10.0,
                "mean_fluid_temp_c": 50.0,
            }
        )
    with pytest.raises(ValueError, match="must not be empty"):
        stp.calculate_solar_collector_field(
            {
                "collector_area_m2": 100.0,
                "poa_irradiance_w_m2": [],
                "ambient_temp_c": [],
                "mean_fluid_temp_c": [],
            }
        )
    with pytest.raises(ValueError, match="length"):
        stp.calculate_solar_collector_field(
            {
                "collector_area_m2": 100.0,
                "poa_irradiance_w_m2": [100.0, 200.0],
                "ambient_temp_c": [10.0],
                "mean_fluid_temp_c": 50.0,
            }
        )

    # Infeasible PTES geometry (tiny volume, huge depth, shallow slope)
    with pytest.raises(ValueError, match="Infeasible PTES geometry"):
        stp.calculate_ptes_geometry(
            {"volume_m3": 100.0, "depth_m": 20.0, "sidewall_slope_deg": 20.0}
        )
    with pytest.raises(ValueError, match="n_layers"):
        stp.calculate_ptes_geometry({"volume_m3": 10_000.0, "n_layers": 0})
    with pytest.raises(ValueError, match="t_max_c"):
        stp.calculate_ptes_geometry(
            {"volume_m3": 10_000.0, "t_min_c": 80.0, "t_max_c": 70.0}
        )

    # Booster HP validation
    with pytest.raises(ValueError, match="carnot_efficiency"):
        stp.calculate_booster_hp_cop(40.0, 75.0, carnot_efficiency=0.0)
    with pytest.raises(ValueError, match="min_cop"):
        stp.calculate_booster_hp_cop(40.0, 75.0, min_cop=0.5)

    # Unreachable terminal SoC
    with pytest.raises(ValueError, match="unreachable"):
        stp.optimize_seasonal_ptes_dispatch(
            {
                "demand_kw": [100.0, 100.0],
                "solar_available_kw": [0.0, 0.0],
                "electricity_price_eur_per_kwh": [0.1, 0.1],
                "backup_heat_price_eur_per_kwh": [0.08, 0.08],
                "ptes_capacity_kwh": 1000.0,
                "ptes_initial_soc_kwh": 0.0,
                "ptes_max_charge_kw": 50.0,
                "ptes_max_discharge_kw": 50.0,
                "terminal_mode": "fixed",
                "terminal_target_kwh": 900.0,
            }
        )

    # Infeasible single-step (backup + hp + solar + discharge < demand)
    with pytest.raises(ValueError, match="Infeasible"):
        stp.optimize_seasonal_ptes_dispatch(
            {
                "demand_kw": [1000.0],
                "solar_available_kw": [0.0],
                "electricity_price_eur_per_kwh": [0.1],
                "backup_heat_price_eur_per_kwh": [0.08],
                "ptes_capacity_kwh": 500.0,
                "ptes_initial_soc_kwh": 200.0,
                "ptes_max_charge_kw": 100.0,
                "ptes_max_discharge_kw": 100.0,
                "hp_max_thermal_kw": 100.0,
                "backup_max_power_kw": 100.0,
            }
        )

    # Unbounded backup boiler with strongly negative price is still a bounded LP:
    # bus balance caps q_boiler <= D + ch_max = 200 kWh, so the optimum burns
    # 100 kWh for demand + 100 kWh into the PTES at -1 EUR/kWh (HiGHS: -200.0).
    res_neg = stp.optimize_seasonal_ptes_dispatch(
        {
            "demand_kw": [100.0],
            "solar_available_kw": [0.0],
            "electricity_price_eur_per_kwh": [0.1],
            "backup_heat_price_eur_per_kwh": [-1.0],
            "ptes_capacity_kwh": 500.0,
            "ptes_max_charge_kw": 100.0,
            "ptes_max_discharge_kw": 100.0,
            "eta_charge": 0.9,
            "eta_discharge": 0.9,
        }
    )
    assert res_neg["optimized_cost_eur"] == pytest.approx(-200.0, abs=1e-9)
    assert res_neg["total_backup_thermal_kwh"] == pytest.approx(200.0, abs=1e-9)
    assert res_neg["total_ptes_charged_kwh"] == pytest.approx(100.0, abs=1e-9)

    # Invalid alpha / terminal_mode
    with pytest.raises(ValueError, match="alpha"):
        stp.optimize_seasonal_ptes_dispatch(
            {
                "demand_kw": [100.0],
                "electricity_price_eur_per_kwh": [0.1],
                "backup_heat_price_eur_per_kwh": [0.08],
                "ptes_capacity_kwh": 500.0,
                "ptes_max_charge_kw": 100.0,
                "ptes_max_discharge_kw": 100.0,
                "alpha": 1.05,
            }
        )
    with pytest.raises(ValueError, match="Unsupported terminal_mode"):
        stp.optimize_seasonal_ptes_dispatch(
            {
                "demand_kw": [100.0],
                "electricity_price_eur_per_kwh": [0.1],
                "backup_heat_price_eur_per_kwh": [0.08],
                "ptes_capacity_kwh": 500.0,
                "ptes_max_charge_kw": 100.0,
                "ptes_max_discharge_kw": 100.0,
                "terminal_mode": "bogus",
            }
        )


def test_disabled_solar_curtailment_surplus_and_extra_branches() -> None:
    """Test non-curtailable solar forcing PTES charging/burning and HiGHS parity."""
    # Surplus solar > demand with allow_solar_curtailment=False forces PTES charge/burn
    params: dict[str, Any] = {
        "demand_kw": [50.0, 50.0, 180.0],
        "solar_available_kw": [140.0, 110.0, 0.0],
        "electricity_price_eur_per_kwh": [0.08, 0.08, 0.12],
        "backup_heat_price_eur_per_kwh": [0.10, 0.10, 0.10],
        "ptes_capacity_kwh": 500.0,
        "ptes_initial_soc_kwh": 50.0,
        "ptes_max_charge_kw": 120.0,
        "ptes_max_discharge_kw": 120.0,
        "eta_charge": 0.90,
        "eta_discharge": 0.90,
        "alpha": 0.99,
        "hp_max_thermal_kw": 80.0,
        "hp_cop": 3.5,
        "allow_solar_curtailment": False,
        "terminal_mode": "free",
    }
    dp_res = stp.optimize_seasonal_ptes_dispatch(params)
    hi_obj, _ = _solve_dispatch_highs_lp(params)
    assert abs(dp_res["optimized_cost_eur"] - hi_obj) < 1e-9
    assert dp_res["total_solar_curtailed_kwh"] == pytest.approx(0.0, abs=1e-12)
    assert dp_res["optimized_cost_eur"] <= dp_res["baseline_cost_eur"] + 1e-9

    # Also test exact equilibrium boundary at heavy decay (alpha**T < 1e-20) where DP stays finite
    n_eq = 75
    a_eq = 0.54
    f_hi = 100.0
    for _ in range(n_eq):
        f_hi = min(1000.0, a_eq * f_hi + 0.95 * 200.0)
    res_eq = stp.optimize_seasonal_ptes_dispatch(
        {
            "demand_kw": [100.0] * n_eq,
            "solar_available_kw": [50.0] * n_eq,
            "electricity_price_eur_per_kwh": [0.05] * n_eq,
            "backup_heat_price_eur_per_kwh": [0.09] * n_eq,
            "ptes_capacity_kwh": 1000.0,
            "ptes_initial_soc_kwh": 100.0,
            "ptes_max_charge_kw": 200.0,
            "ptes_max_discharge_kw": 200.0,
            "eta_charge": 0.95,
            "eta_discharge": 0.95,
            "alpha": a_eq,
            "terminal_mode": "fixed",
            "terminal_target_kwh": f_hi,
        }
    )
    assert math.isfinite(res_eq["optimized_cost_eur"])
    assert abs(res_eq["soc_kwh"][-1] - f_hi) < 1e-6
    assert res_eq["optimized_cost_eur"] <= res_eq["baseline_cost_eur"] + 1e-9

    # Integrated engine with 1-layer stratified sim, explicit initial_layer_temps_c, split costs
    res_1l = stp.calculate_solar_thermal_ptes(
        {
            "collector": {
                "collector_area_m2": 500.0,
                "poa_irradiance_w_m2": [300.0, 600.0],
                "ambient_temp_c": [15.0, 18.0],
                "mean_fluid_temp_c": 55.0,
            },
            "ptes": {
                "volume_m3": 10_000.0,
                "depth_m": 10.0,
                "sidewall_slope_deg": 45.0,
                "n_layers": 1,
                "ptes_max_charge_kw": 500.0,
                "ptes_max_discharge_kw": 500.0,
                "charge_cost_eur_per_kwh": 0.002,
                "discharge_cost_eur_per_kwh": 0.003,
            },
            "demand_kw": [200.0, 200.0],
            "electricity_price_eur_per_kwh": [0.10, 0.10],
            "backup_heat_price_eur_per_kwh": [0.08, 0.08],
            "run_stratified_simulation": True,
        }
    )
    assert res_1l["stratified_ptes"] is not None
    assert len(res_1l["stratified_ptes"]["layer_temperatures_c"][0]) == 1

    # Explicit initial_layer_temps_c and pit at ambient equilibrium (e0_above_env <= 0 branch)
    res_eq_pit = stp.simulate_stratified_ptes(
        {
            "volume_m3": 10_000.0,
            "depth_m": 10.0,
            "sidewall_slope_deg": 45.0,
            "n_layers": 3,
            "n_steps": 2,
            "initial_layer_temps_c": [10.0, 10.0, 10.0],
            "ambient_temp_c": 10.0,
            "ground_temp_c": 10.0,
        }
    )
    assert res_eq_pit["stratified_alpha_effective"] == pytest.approx(
        res_eq_pit["equivalent_alpha"]
    )

    # IAM lookup table boundary clamping & duplicate-angle point
    tbl = [(10.0, 0.98), (10.0, 0.98), (60.0, 0.75)]
    assert stp.calculate_iam(
        0.0, model="biaxial", iam_table_longitudinal=tbl, iam_table_transversal=tbl
    ) == pytest.approx(0.98 * 0.98)
    assert stp.calculate_iam(
        80.0, model="biaxial", iam_table_longitudinal=tbl, iam_table_transversal=tbl
    ) == pytest.approx(0.75 * 0.75)
    assert stp.calculate_iam(89.99999999999, model="ashrae", b0=0.15) == 0.0


def test_additional_input_validation_branches() -> None:
    """Exercise defensive input validation across all public entrypoints."""
    with pytest.raises(ValueError, match="IAM lookup table"):
        stp.calculate_iam(30.0, model="biaxial", iam_table_longitudinal=[])
    with pytest.raises(ValueError, match="must be a number or sequence"):
        stp.calculate_solar_collector_field(
            {
                "collector_area_m2": 100.0,
                "poa_irradiance_w_m2": [100.0],
                "ambient_temp_c": "bad",
                "mean_fluid_temp_c": 50.0,
            }
        )
    with pytest.raises(ValueError, match="dt_hours"):
        stp.calculate_solar_collector_field(
            {
                "collector_area_m2": 100.0,
                "poa_irradiance_w_m2": [100.0],
                "ambient_temp_c": 10.0,
                "mean_fluid_temp_c": 50.0,
                "dt_hours": 0.0,
            }
        )
    with pytest.raises(ValueError, match="eta0"):
        stp.calculate_solar_collector_field(
            {
                "collector_area_m2": 100.0,
                "poa_irradiance_w_m2": [100.0],
                "ambient_temp_c": 10.0,
                "mean_fluid_temp_c": 50.0,
                "eta0": -0.1,
            }
        )
    with pytest.raises(ValueError, match="poa_beam_w_m2 must be a sequence"):
        stp.calculate_solar_collector_field(
            {
                "collector_area_m2": 100.0,
                "poa_beam_w_m2": 100.0,
                "poa_diffuse_w_m2": [10.0],
                "ambient_temp_c": 10.0,
                "mean_fluid_temp_c": 50.0,
            }
        )
    with pytest.raises(ValueError, match="Irradiance series must not be empty"):
        stp.calculate_solar_collector_field(
            {
                "collector_area_m2": 100.0,
                "poa_beam_w_m2": [],
                "poa_diffuse_w_m2": [],
                "ambient_temp_c": [],
                "mean_fluid_temp_c": [],
            }
        )
    with pytest.raises(ValueError, match="poa_irradiance_w_m2 must be a sequence"):
        stp.calculate_solar_collector_field(
            {
                "collector_area_m2": 100.0,
                "poa_irradiance_w_m2": 500.0,
                "ambient_temp_c": 10.0,
                "mean_fluid_temp_c": 50.0,
            }
        )
    with pytest.raises(ValueError, match="diffuse_iam"):
        stp.calculate_solar_collector_field(
            {
                "collector_area_m2": 100.0,
                "poa_irradiance_w_m2": [100.0],
                "ambient_temp_c": 10.0,
                "mean_fluid_temp_c": 50.0,
                "diffuse_iam": -0.1,
            }
        )
    with pytest.raises(ValueError, match="max_collector_power_kw"):
        stp.calculate_solar_collector_field(
            {
                "collector_area_m2": 100.0,
                "poa_irradiance_w_m2": [100.0],
                "ambient_temp_c": 10.0,
                "mean_fluid_temp_c": 50.0,
                "max_collector_power_kw": -1.0,
            }
        )
    with pytest.raises(ValueError, match="pump_electric_fraction"):
        stp.calculate_solar_collector_field(
            {
                "collector_area_m2": 100.0,
                "poa_irradiance_w_m2": [100.0],
                "ambient_temp_c": 10.0,
                "mean_fluid_temp_c": 50.0,
                "pump_electric_fraction": -0.01,
            }
        )

    # PTES geometry validation
    with pytest.raises(ValueError, match="volume_m3"):
        stp.calculate_ptes_geometry({"volume_m3": 0.0})
    with pytest.raises(ValueError, match="depth_m"):
        stp.calculate_ptes_geometry({"volume_m3": 10_000.0, "depth_m": 0.0})
    with pytest.raises(ValueError, match="sidewall_slope_deg"):
        stp.calculate_ptes_geometry({"volume_m3": 10_000.0, "sidewall_slope_deg": 0.0})
    with pytest.raises(ValueError, match="n_layers must be an integer"):
        stp.calculate_ptes_geometry({"volume_m3": 10_000.0, "n_layers": True})
    with pytest.raises(ValueError, match="U-values"):
        stp.calculate_ptes_geometry({"volume_m3": 10_000.0, "u_lid_w_m2_k": -0.1})
    with pytest.raises(ValueError, match="water thermal properties"):
        stp.calculate_ptes_geometry({"volume_m3": 10_000.0, "water_density_kg_m3": 0.0})
    with pytest.raises(ValueError, match="dt_hours"):
        stp.calculate_ptes_geometry({"volume_m3": 10_000.0, "dt_hours": 0.0})

    # Stratified simulation & ODE validation
    geom = stp.calculate_ptes_geometry(
        {"volume_m3": 10_000.0, "depth_m": 10.0, "n_layers": 3}
    )
    with pytest.raises(ValueError, match="charge_flow_kg_s"):
        stp.build_stratified_ptes_ode_system(
            geom, ambient_temp_c=10.0, charge_flow_kg_s=-1.0
        )
    with pytest.raises(ValueError, match="layer_heat_input_kw length"):
        stp.build_stratified_ptes_ode_system(
            geom, ambient_temp_c=10.0, layer_heat_input_kw=[1.0, 2.0]
        )
    with pytest.raises(ValueError, match="dt_hours"):
        stp.simulate_stratified_ptes(
            {
                "geometry": geom,
                "n_steps": 1,
                "dt_hours": 0.0,
                "initial_layer_temps_c": 50.0,
                "ambient_temp_c": 10.0,
            }
        )
    with pytest.raises(ValueError, match="n_steps must be an integer"):
        stp.simulate_stratified_ptes(
            {
                "geometry": geom,
                "n_steps": True,
                "initial_layer_temps_c": 50.0,
                "ambient_temp_c": 10.0,
            }
        )
    with pytest.raises(ValueError, match="n_steps must be provided"):
        stp.simulate_stratified_ptes(
            {"geometry": geom, "initial_layer_temps_c": 50.0, "ambient_temp_c": 10.0}
        )
    with pytest.raises(ValueError, match="n_steps must be >= 1"):
        stp.simulate_stratified_ptes(
            {
                "geometry": geom,
                "n_steps": 0,
                "initial_layer_temps_c": 50.0,
                "ambient_temp_c": 10.0,
            }
        )
    with pytest.raises(ValueError, match="layer_heat_input_kw"):
        stp.simulate_stratified_ptes(
            {
                "geometry": geom,
                "n_steps": 2,
                "initial_layer_temps_c": 50.0,
                "ambient_temp_c": 10.0,
                "layer_heat_input_kw": [[0.0, 0.0, 0.0]],
            }
        )
    with pytest.raises(ValueError, match="absolute zero"):
        stp.calculate_booster_hp_cop(10.0, -300.0)

    # Dispatch & integrated engine validation
    base_d: dict[str, Any] = {
        "demand_kw": [100.0],
        "electricity_price_eur_per_kwh": [0.1],
        "backup_heat_price_eur_per_kwh": [0.08],
        "ptes_capacity_kwh": 500.0,
        "ptes_max_charge_kw": 100.0,
        "ptes_max_discharge_kw": 100.0,
    }
    dispatch_cases: list[tuple[dict[str, Any], str]] = [
        ({"demand_kw": 100.0}, "non-empty sequence"),
        ({"demand_kw": []}, "must not be empty"),
        ({"dt_hours": 0.0}, "dt_hours"),
        ({"demand_kw": [-1.0]}, "demand_kw"),
        ({"solar_available_kw": [-1.0]}, "solar_available_kw"),
        ({"ptes_min_soc_kwh": 600.0}, "ptes_min_soc_kwh"),
        ({"ptes_initial_soc_kwh": 600.0}, "ptes_initial_soc_kwh"),
        ({"ptes_max_charge_kw": -1.0}, "ptes_max_charge_kw"),
        ({"eta_charge": 0.0}, "eta_charge"),
        ({"throughput_cost_eur_per_kwh": -0.01}, "throughput costs"),
        ({"hp_max_thermal_kw": -1.0}, "hp_max_thermal_kw"),
        ({"hp_cop": [0.0]}, "hp_cop"),
        ({"backup_max_power_kw": -1.0}, "backup_max_power_kw"),
        ({"solar_pump_electric_fraction": -0.1}, "solar_pump_electric_fraction"),
        ({"terminal_mode": "fixed"}, "terminal_target_kwh"),
        (
            {
                "terminal_mode": "range",
                "terminal_min_kwh": 300.0,
                "terminal_max_kwh": 100.0,
            },
            "terminal_min_kwh",
        ),
    ]
    for overrides, match_str in dispatch_cases:
        bad = dict(base_d)
        bad.update(overrides)
        with pytest.raises(ValueError, match=match_str):
            stp.optimize_seasonal_ptes_dispatch(bad)

    bad_fuel = dict(base_d)
    bad_fuel.pop("backup_heat_price_eur_per_kwh")
    bad_fuel["backup_boiler_efficiency"] = 0.0
    with pytest.raises(ValueError, match="backup_boiler_efficiency"):
        stp.optimize_seasonal_ptes_dispatch(bad_fuel)

    # Integrated engine errors
    base_full: dict[str, Any] = {
        "collector": {
            "collector_area_m2": 100.0,
            "poa_irradiance_w_m2": [100.0],
            "ambient_temp_c": 10.0,
            "mean_fluid_temp_c": 50.0,
        },
        "ptes": {
            "volume_m3": 10_000.0,
            "depth_m": 10.0,
            "ptes_max_charge_kw": 100.0,
            "ptes_max_discharge_kw": 100.0,
        },
        "demand_kw": [100.0],
        "electricity_price_eur_per_kwh": [0.1],
        "backup_heat_price_eur_per_kwh": [0.08],
    }
    full_cases: list[tuple[dict[str, Any], str]] = [
        ({"dt_hours": 0.0}, "dt_hours"),
        ({"demand_kw": 100.0}, "non-empty sequence"),
        ({"demand_kw": []}, "must not be empty"),
        ({"demand_kw": [100.0, 100.0]}, "match demand_kw length"),
        (
            {"ptes": {**base_full["ptes"], "initial_soc_fraction": 1.5}},
            "initial_soc_fraction",
        ),
        ({"backup": {"efficiency": 0.0}}, "backup.efficiency"),
        ({"economics": {"project_lifetime_years": 0}}, "project_lifetime_years"),
        ({"economics": {"project_lifetime_years": True}}, "must be an integer"),
        ({"economics": {"discount_rate": -0.01}}, "discount_rate"),
        ({"economics": {"gas_baseline_efficiency": 0.0}}, "gas_baseline_efficiency"),
    ]
    for overrides, match_str in full_cases:
        bad_f = copy.deepcopy(base_full)
        bad_f.update(overrides)
        with pytest.raises(ValueError, match=match_str):
            stp.calculate_solar_thermal_ptes(bad_f)
