"""Comprehensive tests for industrial_steam_air_flex calculation module.

Covers:
- Analytical IAPWS-95/97 saturated-steam correlations (1..40 bar_abs) & Ruths accumulator physics
- Compressed-air ideal-gas inventory, VSD vs load/unload curves, pressure penalty & leak scaling
- Independent SciPy HiGHS LP oracle cross-checks (60 compressed-air + 60 steam-header trials)
- 220+ randomized fuzz trials verifying conservation, bounds, and strict cost dominance
- 8,760h and 35,040-step (50 MW_th) zero-drift stress runs
- Coupled-plant unified entrypoint, caller immutability, AST purity, and exhaustive validation
"""

from __future__ import annotations

import ast
import copy
import math
import pathlib
import random
from typing import Any

import pytest
from scipy.optimize import linprog  # type: ignore[import-untyped]

from app.services.calculations.industrial_steam_air_flex import (
    R_AIR_J_PER_KG_K,
    RHO_AIR_STD_KG_PER_NM3,
    _neumaier_sum,
    _NeumaierAccumulator,
    _solve_convex_storage_dp,
    calculate_industrial_steam_air_flex,
    evaluate_compressed_air_flexibility,
    evaluate_steam_header_flexibility,
    flash_steam_fraction,
    h_f_kj_kg,
    h_fg_kj_kg,
    h_g_kj_kg,
    receiver_air_inventory,
    rho_l,
    ruths_accumulator_capacity,
    saturated_steam_properties,
    t_sat_c,
)

# ---------------------------------------------------------------------------
# Independent SciPy HiGHS LP Oracles
# ---------------------------------------------------------------------------


def _solve_compressed_air_highs_lp(params: dict[str, Any]) -> float:
    """Independent SciPy HiGHS LP oracle for the linearized compressed-air model."""
    demand = [float(x) for x in params["demand_nm3_per_min"]]
    prices = [float(x) for x in params["electricity_prices_eur_per_mwh"]]
    n = len(demand)

    tank_vol = float(params["tank_volume_m3"])
    p_min = float(params["p_min_bar_g"])
    p_max = float(params["p_max_bar_g"])
    p_init = float(params.get("p_init_bar_g", params.get("p_base_bar_g", p_min)))
    p_base = float(params.get("p_base_bar_g", p_init))
    p_ref = float(params.get("p_ref_bar_g", p_min))
    t_tank_k = float(params.get("t_tank_k", 293.15))
    p_atm = float(params.get("p_atm_bar", 1.01325))
    comp_type = str(params.get("compressor_type", "vsd"))
    rated_power = float(params["rated_power_kw"])
    rated_flow = float(params["rated_flow_nm3_per_min"])
    default_c0 = 0.08 if comp_type == "vsd" else 0.30
    c0 = float(params.get("no_load_power_fraction", default_c0))
    min_flow = float(params.get("min_flow_nm3_per_min", 0.0))
    k_p = float(params.get("pressure_power_penalty_per_bar", 0.08))
    q_leak_ref = float(params.get("leak_rate_ref_nm3_per_min", 0.0))
    dt_h = float(params.get("dt_hours", 1.0))
    enforce_terminal = bool(params.get("enforce_terminal_pressure", True))
    raw_ef = params.get("grid_emission_factor_kg_per_kwh", 0.0)
    ef_series = (
        [float(raw_ef)] * n
        if isinstance(raw_ef, int | float)
        else [float(x) for x in raw_ef]
    )
    carbon_price = float(params.get("carbon_price_eur_per_tco2", 0.0))
    peak_thresh = params.get("peak_threshold_kw")
    peak_surcharge = float(params.get("peak_surcharge_eur_per_kwh", 0.0))

    inv_min = receiver_air_inventory(
        tank_vol, p_min, t_tank_k=t_tank_k, p_atm_bar=p_atm
    )
    kappa = inv_min["kappa_nm3_per_bar"]
    u_max = kappa * (p_max - p_min)
    u_init = kappa * (p_init - p_min)

    p_ref_abs = p_ref + p_atm
    q_leak_min = q_leak_ref * ((p_min + p_atm) / p_ref_abs)
    q_leak_base = q_leak_ref * ((p_base + p_atm) / p_ref_abs)
    leak_slope = q_leak_ref / (kappa * p_ref_abs)
    alpha_leak = 60.0 * dt_h * leak_slope

    p_no_load = c0 * rated_power
    e_spec = (1.0 - c0) * (rated_power / rated_flow)
    eff_prices = [
        (prices[t] * 1.0e-3) + (ef_series[t] * 1.0e-3 * carbon_price) for t in range(n)
    ]

    # Variables: [u_1..u_n (n), q_0..q_{n-1} (n), z_over_0..z_over_{n-1} (n)]
    n_vars = 3 * n
    c_obj = [0.0] * n_vars
    bounds: list[tuple[float, float | None]] = []

    const_cost_terms: list[float] = []
    for t in range(n):
        q_nom = min(max(demand[t] + q_leak_base, min_flow), rated_flow)
        c_p_t = (p_no_load + e_spec * q_nom) * (k_p / kappa)
        c_obj[t] = eff_prices[t] * dt_h * c_p_t
        c_obj[n + t] = eff_prices[t] * dt_h * e_spec
        c_obj[2 * n + t] = peak_surcharge * dt_h if peak_thresh is not None else 0.0
        const_cost_terms.append(
            eff_prices[t] * dt_h * (p_no_load + c_p_t * kappa * (p_min - p_ref))
        )

    for t in range(n):
        if t == n - 1 and enforce_terminal:
            bounds.append((u_init, u_init))
        else:
            bounds.append((0.0, u_max))
    for _ in range(n):
        bounds.append((min_flow, rated_flow))
    for _ in range(n):
        bounds.append((0.0, None))

    # Equality: (1 + alpha_leak) * u_{t+1} - u_t - 60*dt*q_t = -60*dt*(demand_t + q_leak_min)
    a_eq: list[list[float]] = []
    b_eq: list[float] = []
    for t in range(n):
        row = [0.0] * n_vars
        row[t] = 1.0 + alpha_leak
        if t > 0:
            row[t - 1] = -1.0
        row[n + t] = -60.0 * dt_h
        rhs = -60.0 * dt_h * (demand[t] + q_leak_min) + (u_init if t == 0 else 0.0)
        a_eq.append(row)
        b_eq.append(rhs)

    # Inequality (peak surcharge): e_spec * q_t - z_over_t <= peak_thresh - p_no_load
    a_ub: list[list[float]] | None = None
    b_ub: list[float] | None = None
    if peak_thresh is not None and peak_surcharge > 0.0:
        a_ub = []
        b_ub = []
        th = float(peak_thresh)
        for t in range(n):
            row = [0.0] * n_vars
            row[n + t] = e_spec
            row[2 * n + t] = -1.0
            a_ub.append(row)
            b_ub.append(th - p_no_load)

    res = linprog(
        c=c_obj,
        A_ub=a_ub,
        b_ub=b_ub,
        A_eq=a_eq,
        b_eq=b_eq,
        bounds=bounds,
        method="highs",
    )
    assert res.success, f"HiGHS LP failed: {res.message}"
    return float(res.fun) + math.fsum(const_cost_terms)


def _solve_steam_header_highs_lp(params: dict[str, Any]) -> float:
    """Independent SciPy HiGHS LP oracle for hybrid electric/gas boiler + Ruths accumulator."""
    demand = [float(x) for x in params["steam_demand_kw_th"]]
    elec_prices = [float(x) for x in params["electricity_prices_eur_per_mwh"]]
    n = len(demand)

    raw_gas = params["gas_price_eur_per_mwh"]
    gas_prices = (
        [float(raw_gas)] * n
        if isinstance(raw_gas, int | float)
        else [float(x) for x in raw_gas]
    )
    p_eb_max = float(params.get("p_eb_max_kw_th", 0.0))
    eta_eb = float(params.get("eta_eb", 0.99))
    p_gb_max = float(params.get("p_gb_max_kw_th", 0.0))
    eta_gb = float(params.get("eta_gb", 0.90))
    raw_ets = params.get("ets_carbon_price_eur_per_tco2", 0.0)
    ets_prices = (
        [float(raw_ets)] * n
        if isinstance(raw_ets, int | float)
        else [float(x) for x in raw_ets]
    )
    gas_ef = float(params.get("gas_emission_factor_kg_per_kwh", 0.202))
    raw_gef = params.get("grid_emission_factor_kg_per_kwh", 0.300)
    grid_ef = (
        [float(raw_gef)] * n
        if isinstance(raw_gef, int | float)
        else [float(x) for x in raw_gef]
    )
    grid_cp = float(params.get("grid_carbon_price_eur_per_tco2", 0.0))

    acc_vol = float(params.get("accumulator_volume_m3", 0.0))
    p_min = float(params.get("p_steam_min_bar", 5.0))
    p_max = float(params.get("p_steam_max_bar", 15.0))
    fill_frac = float(params.get("fill_frac", 0.85))
    init_soc = float(params.get("initial_soc", 0.5))
    dt_h = float(params.get("dt_hours", 1.0))
    eta_c = float(params.get("eta_charge", 1.0))
    eta_d = float(params.get("eta_discharge", 1.0))
    standby = float(params.get("standby_loss_per_h", 0.005))
    enforce_terminal = bool(params.get("enforce_terminal_state", True))

    acc = ruths_accumulator_capacity(acc_vol, p_min, p_max, fill_frac=fill_frac)
    e_max = acc["capacity_kwh_th"]
    e_init = init_soc * e_max
    gamma = math.exp(-standby * dt_h)

    p_chg = float(params.get("max_charge_kw_th", p_eb_max + p_gb_max))
    p_dis = float(params.get("max_discharge_kw_th", max(max(demand), e_max / dt_h)))
    if e_max == 0.0:
        p_chg = 0.0
        p_dis = 0.0

    raw_flash = params.get("flash_condensate_flow_kg_per_h", 0.0)
    flash_flow = (
        [float(raw_flash)] * n
        if isinstance(raw_flash, int | float)
        else [float(x) for x in raw_flash]
    )
    f_hi = float(params.get("flash_p_high_bar", p_max))
    f_lo = float(params.get("flash_p_low_bar", p_min))
    f_frac = flash_steam_fraction(f_hi, f_lo)
    h_fg_lo = h_fg_kj_kg(f_lo)
    net_dem_kwh = [
        (demand[t] - min(demand[t], flash_flow[t] * f_frac * h_fg_lo / 3600.0)) * dt_h
        for t in range(n)
    ]

    # Variables: [E_1..E_n, c_0..c_{n-1}, d_0..d_{n-1}, eb_0..eb_{n-1}, gb_0..gb_{n-1}]
    n_vars = 5 * n
    c_obj = [0.0] * n_vars
    for t in range(n):
        c_obj[3 * n + t] = (
            elec_prices[t] * 1.0e-3 + grid_ef[t] * 1.0e-3 * grid_cp
        ) / eta_eb
        c_obj[4 * n + t] = (
            gas_prices[t] * 1.0e-3 + gas_ef * 1.0e-3 * ets_prices[t]
        ) / eta_gb

    bounds: list[tuple[float, float]] = []
    for t in range(n):
        if t == n - 1 and enforce_terminal:
            bounds.append((e_init, e_init))
        else:
            bounds.append((0.0, e_max))
    for _ in range(n):
        bounds.append((0.0, p_chg * dt_h))
    for _ in range(n):
        bounds.append((0.0, p_dis * dt_h))
    for _ in range(n):
        bounds.append((0.0, p_eb_max * dt_h))
    for _ in range(n):
        bounds.append((0.0, p_gb_max * dt_h))

    a_eq: list[list[float]] = []
    b_eq: list[float] = []
    for t in range(n):
        # Accumulator balance: E_{t+1} - gamma*E_t - eta_c*c_t + (1/eta_d)*d_t = 0
        row_acc = [0.0] * n_vars
        row_acc[t] = 1.0
        if t > 0:
            row_acc[t - 1] = -gamma
        row_acc[n + t] = -eta_c
        row_acc[2 * n + t] = 1.0 / eta_d
        a_eq.append(row_acc)
        b_eq.append(gamma * e_init if t == 0 else 0.0)

        # Steam header balance: eb_t + gb_t + d_t - c_t = net_dem_kwh[t]
        row_hdr = [0.0] * n_vars
        row_hdr[n + t] = -1.0
        row_hdr[2 * n + t] = 1.0
        row_hdr[3 * n + t] = 1.0
        row_hdr[4 * n + t] = 1.0
        a_eq.append(row_hdr)
        b_eq.append(net_dem_kwh[t])

    res = linprog(c=c_obj, A_eq=a_eq, b_eq=b_eq, bounds=bounds, method="highs")
    assert res.success, f"HiGHS Steam LP failed: {res.message}"
    return float(res.fun)


# ---------------------------------------------------------------------------
# 1. Saturated-Steam Thermodynamics & Ruths Accumulator Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("p_bar", "t_ref", "hf_ref", "hg_ref", "hfg_ref", "rho_ref"),
    [
        (1.0, 99.61, 417.44, 2674.9, 2257.5, 958.6),
        (1.01325, 99.97, 419.06, 2675.6, 2256.5, 958.4),
        (2.0, 120.21, 504.70, 2706.2, 2201.5, 943.0),
        (5.0, 151.83, 640.09, 2748.1, 2108.0, 915.3),
        (10.0, 179.88, 762.52, 2777.1, 2014.6, 887.1),
        (15.0, 198.29, 844.56, 2791.0, 1946.4, 866.6),
        (20.0, 212.38, 908.50, 2798.3, 1889.8, 849.8),
        (30.0, 233.85, 1008.35, 2803.2, 1794.9, 822.1),
        (40.0, 250.35, 1087.43, 2800.8, 1713.4, 798.7),
    ],
)
def test_saturated_steam_table_iapws97_accuracy(
    p_bar: float,
    t_ref: float,
    hf_ref: float,
    hg_ref: float,
    hfg_ref: float,
    rho_ref: float,
) -> None:
    """Analytical IAPWS-95/97 correlations match steam tables across 1..40 bar_abs."""
    assert abs(t_sat_c(p_bar) - t_ref) < 0.05
    assert abs(h_f_kj_kg(p_bar) - hf_ref) < 0.5
    assert abs(h_g_kj_kg(p_bar) - hg_ref) < 0.6
    assert abs(h_fg_kj_kg(p_bar) - hfg_ref) < 0.6
    assert abs(rho_l(p_bar) - rho_ref) < 0.5

    props = saturated_steam_properties(p_bar)
    assert props["p_bar"] == p_bar
    assert abs(props["h_fg_kj_kg"] - (props["h_g_kj_kg"] - props["h_f_kj_kg"])) < 1.0e-9
    assert abs(props["t_sat_c"] - t_sat_c(p_bar)) < 1.0e-12
    assert abs(props["rho_l_kg_m3"] - rho_l(p_bar)) < 1.0e-12
    assert props["rho_v_kg_m3"] > 0.0


def test_saturated_steam_monotonicity_and_flash_fraction() -> None:
    pressures = [1.0, 2.0, 5.0, 10.0, 20.0, 30.0, 40.0]
    temps = [t_sat_c(p) for p in pressures]
    hfs = [h_f_kj_kg(p) for p in pressures]
    hfgs = [h_fg_kj_kg(p) for p in pressures]
    rhos = [rho_l(p) for p in pressures]

    assert all(temps[i] < temps[i + 1] for i in range(len(pressures) - 1))
    assert all(hfs[i] < hfs[i + 1] for i in range(len(pressures) - 1))
    assert all(hfgs[i] > hfgs[i + 1] for i in range(len(pressures) - 1))
    assert all(rhos[i] > rhos[i + 1] for i in range(len(pressures) - 1))

    assert flash_steam_fraction(10.0, 10.0) == 0.0
    frac_10_to_1 = flash_steam_fraction(10.0, 1.01325)
    assert 0.14 < frac_10_to_1 < 0.16
    assert flash_steam_fraction(20.0, 5.0) > flash_steam_fraction(10.0, 5.0) > 0.0


def test_ruths_accumulator_capacity_first_law_identity() -> None:
    cap = ruths_accumulator_capacity(100.0, 5.0, 20.0, fill_frac=0.85)
    # Textbook 100 m3 Ruths vessel (20 -> 5 bar): ~5.38 MWh_th, ~9.1 t steam
    assert 5.2 < cap["capacity_mwh_th"] < 5.6
    assert 8800.0 < cap["steam_mass_capacity_kg"] < 9400.0
    assert 50.0 < cap["volumetric_kwh_th_per_m3"] < 58.0

    # Exact first-law enthalpy identity
    e_kj_water = cap["water_mass_kg"] * (cap["h_f_max_kj_kg"] - cap["h_f_min_kj_kg"])
    e_kj_steam = cap["steam_mass_capacity_kg"] * cap["effective_steam_enthalpy_kj_kg"]
    assert abs(e_kj_water - e_kj_steam) < 1.0e-7
    assert abs(e_kj_water / 3600.0 - cap["capacity_kwh_th"]) < 1.0e-9

    zero_cap = ruths_accumulator_capacity(0.0, 5.0, 5.0, fill_frac=0.85)
    assert zero_cap["capacity_kwh_th"] == 0.0
    assert zero_cap["steam_mass_capacity_kg"] == 0.0
    assert zero_cap["volumetric_kwh_th_per_m3"] == 0.0


# ---------------------------------------------------------------------------
# 2. Compressed-Air Physics & Arbitrage Tests
# ---------------------------------------------------------------------------


def test_receiver_air_inventory_ideal_gas_exact() -> None:
    inv = receiver_air_inventory(25.0, 7.0, t_tank_k=293.15, p_atm_bar=1.01325)
    expected_p_abs = 8.01325
    expected_v_std = 25.0 * (expected_p_abs / 1.01325) * (273.15 / 293.15)
    expected_mass = (expected_p_abs * 1.0e5 * 25.0) / (R_AIR_J_PER_KG_K * 293.15)
    assert abs(inv["p_abs_bar"] - expected_p_abs) < 1.0e-12
    assert abs(inv["v_std_nm3"] - expected_v_std) < 1.0e-12
    assert abs(inv["mass_kg"] - expected_mass) < 1.0e-12
    assert abs(inv["mass_kg"] - inv["v_std_nm3"] * RHO_AIR_STD_KG_PER_NM3) < 1.0e-11


def test_compressed_air_never_overpressurizes_on_flat_prices() -> None:
    """With flat positive EPEX prices, pressure-elevation & leak penalties deter charging."""
    params: dict[str, Any] = {
        "demand_nm3_per_min": [12.0] * 24,
        "electricity_prices_eur_per_mwh": [100.0] * 24,
        "tank_volume_m3": 40.0,
        "p_min_bar_g": 6.0,
        "p_max_bar_g": 8.5,
        "p_init_bar_g": 6.0,
        "p_base_bar_g": 6.0,
        "rated_power_kw": 150.0,
        "rated_flow_nm3_per_min": 25.0,
        "compressor_type": "vsd",
        "pressure_power_penalty_per_bar": 0.08,
        "leak_rate_ref_nm3_per_min": 1.5,
        "enforce_terminal_pressure": True,
    }
    res = evaluate_compressed_air_flexibility(params)
    assert res["flexible"]["max_pressure_bar_g"] <= 6.0 + 1.0e-9
    assert abs(res["savings"]["cost_savings_eur"]) < 1.0e-9
    assert res["conservation"]["flexible_air_volume_balance_error_nm3"] < 1.0e-9


def test_compressed_air_arbitrage_vsd_vs_load_unload_and_peak_shaving() -> None:
    """Negative/cheap EPEX pre-pressurizes receiver; coast-down shaves expensive peaks."""
    prices = [-40.0, -30.0, 20.0, 25.0, 220.0, 250.0, 180.0, 30.0]
    demand = [10.0, 10.0, 12.0, 12.0, 16.0, 16.0, 12.0, 10.0]
    base_cfg: dict[str, Any] = {
        "demand_nm3_per_min": demand,
        "electricity_prices_eur_per_mwh": prices,
        "tank_volume_m3": 120.0,
        "p_min_bar_g": 6.0,
        "p_max_bar_g": 9.0,
        "p_init_bar_g": 7.0,
        "p_base_bar_g": 7.0,
        "rated_power_kw": 180.0,
        "rated_flow_nm3_per_min": 30.0,
        "pressure_power_penalty_per_bar": 0.07,
        "leak_rate_ref_nm3_per_min": 1.0,
        "dt_hours": 0.5,
        "enforce_terminal_pressure": True,
        "peak_threshold_kw": 95.0,
        "peak_surcharge_eur_per_kwh": 0.25,
    }

    vsd = evaluate_compressed_air_flexibility({**base_cfg, "compressor_type": "vsd"})
    lu = evaluate_compressed_air_flexibility(
        {**base_cfg, "compressor_type": "load_unload"}
    )

    assert vsd["savings"]["cost_savings_eur"] > 0.0
    assert lu["savings"]["cost_savings_eur"] > 0.0
    # Load/unload has higher no-load power (0.30 vs 0.08) -> higher baseline kWh at part load
    assert (
        lu["baseline"]["total_electricity_kwh"]
        > vsd["baseline"]["total_electricity_kwh"]
    )
    assert vsd["flexible"]["max_pressure_bar_g"] > 7.5
    assert vsd["flexible"]["min_pressure_bar_g"] <= 6.0 + 1.0e-6
    assert abs(vsd["flexible"]["terminal_pressure_bar_g"] - 7.0) < 1.0e-8
    assert vsd["savings"]["peak_kw_shaved"] >= -1.0e-9
    assert vsd["conservation"]["flexible_air_volume_balance_error_nm3"] < 1.0e-9
    assert vsd["conservation"]["flexible_air_mass_balance_error_kg"] < 1.0e-9


# ---------------------------------------------------------------------------
# 3. Independent SciPy HiGHS LP Oracle Cross-Checks (60 + 60 = 120 Trials!)
# ---------------------------------------------------------------------------


def test_compressed_air_highs_lp_oracle_60_randomized_trials() -> None:
    """Confirm < 1e-8 EUR exact LP optimality against SciPy HiGHS across 60 random trials."""
    rng = random.Random(28001)
    max_abs_gap = 0.0

    for trial in range(60):
        horizon = rng.choice([8, 16, 24, 48])
        dt_h = rng.choice([0.25, 0.5, 1.0])
        comp_type = rng.choice(["vsd", "load_unload"])
        p_min = rng.uniform(5.0, 7.0)
        p_max = p_min + rng.uniform(1.0, 3.5)
        p_base = rng.uniform(p_min, p_max)
        p_init = p_base if trial % 4 != 0 else rng.uniform(p_min, p_max)
        p_ref = p_min if trial % 3 != 0 else rng.uniform(p_min, p_max)
        rated_flow = rng.uniform(25.0, 60.0)
        rated_power = rated_flow * rng.uniform(5.5, 7.2)
        min_flow = rng.uniform(0.0, 0.1 * rated_flow)
        q_leak_ref = rng.uniform(0.0, 0.12 * rated_flow)
        # Keep baseline strictly feasible even if p_init != p_base
        demand = [
            rng.uniform(0.2 * rated_flow, 0.65 * rated_flow) for _ in range(horizon)
        ]
        prices = [rng.uniform(-120.0, 350.0) for _ in range(horizon)]
        enforce_term = trial % 2 == 0
        use_peak = trial % 5 == 0
        params: dict[str, Any] = {
            "demand_nm3_per_min": demand,
            "electricity_prices_eur_per_mwh": prices,
            "tank_volume_m3": rng.uniform(15.0, 150.0),
            "p_min_bar_g": p_min,
            "p_max_bar_g": p_max,
            "p_init_bar_g": p_init,
            "p_base_bar_g": p_base,
            "p_ref_bar_g": p_ref,
            "compressor_type": comp_type,
            "rated_power_kw": rated_power,
            "rated_flow_nm3_per_min": rated_flow,
            "min_flow_nm3_per_min": min_flow,
            "pressure_power_penalty_per_bar": rng.uniform(0.0, 0.12),
            "leak_rate_ref_nm3_per_min": q_leak_ref,
            "dt_hours": dt_h,
            "enforce_terminal_pressure": enforce_term,
            "grid_emission_factor_kg_per_kwh": rng.uniform(0.0, 0.45),
            "carbon_price_eur_per_tco2": rng.uniform(0.0, 120.0),
        }
        if use_peak:
            params["peak_threshold_kw"] = rng.uniform(
                0.4 * rated_power, 0.8 * rated_power
            )
            params["peak_surcharge_eur_per_kwh"] = rng.uniform(0.05, 0.40)

        # Ensure baseline feasibility when p_init != p_base on small dt
        if p_init != p_base:
            params["tank_volume_m3"] = rng.uniform(5.0, 20.0)

        res = evaluate_compressed_air_flexibility(params)
        lp_cost = _solve_compressed_air_highs_lp(params)
        dp_cost = float(res["flexible"]["total_cost_eur"])
        gap = abs(dp_cost - lp_cost)
        max_abs_gap = max(max_abs_gap, gap)

        assert gap < 1.0e-8, (
            f"Trial {trial}: DP={dp_cost:.10f}, LP={lp_cost:.10f}, gap={gap}"
        )
        assert (
            res["flexible"]["total_cost_eur"]
            <= res["baseline"]["total_cost_eur"] + 1.0e-8
        )
        assert res["conservation"]["flexible_air_volume_balance_error_nm3"] < 1.0e-8
        assert res["conservation"]["max_step_balance_error_nm3"] < 1.0e-9
        if enforce_term:
            assert abs(res["flexible"]["terminal_pressure_bar_g"] - p_init) < 1.0e-8

    assert max_abs_gap < 1.0e-8


def test_steam_header_highs_lp_oracle_60_randomized_trials() -> None:
    """Confirm < 1e-8 EUR exact LP optimality against SciPy HiGHS across 60 random trials."""
    rng = random.Random(28002)
    max_abs_gap = 0.0

    for trial in range(60):
        horizon = rng.choice([8, 16, 24, 48])
        dt_h = rng.choice([0.25, 0.5, 1.0])
        p_steam_min = rng.uniform(1.5, 10.0)
        p_steam_max = p_steam_min + rng.uniform(3.0, 25.0)
        p_eb_max = 0.0 if trial == 1 else rng.uniform(1500.0, 6000.0)
        p_gb_max = 0.0 if trial == 2 else rng.uniform(2000.0, 7000.0)
        tot_cap = p_eb_max + p_gb_max
        demand = [rng.uniform(0.1 * tot_cap, 0.65 * tot_cap) for _ in range(horizon)]
        elec_prices = [rng.uniform(-150.0, 350.0) for _ in range(horizon)]
        gas_price: float | list[float] = (
            rng.uniform(20.0, 90.0)
            if trial % 2 == 0
            else [rng.uniform(20.0, 90.0) for _ in range(horizon)]
        )
        ets_price = rng.uniform(0.0, 140.0)
        acc_vol = 0.0 if trial == 3 else rng.uniform(20.0, 200.0)
        if acc_vol == 0.0:
            p_steam_max = p_steam_min
        init_soc = rng.uniform(0.0, 1.0)
        enforce_term = trial % 2 == 0
        # Test both ideal Ruths (eta=1.0) and explicit charge/discharge loss regimes
        if trial % 3 == 0:
            eta_c = rng.uniform(0.90, 0.99)
            eta_d = rng.uniform(0.90, 0.99)
        else:
            eta_c = 1.0
            eta_d = 1.0

        params: dict[str, Any] = {
            "steam_demand_kw_th": demand,
            "electricity_prices_eur_per_mwh": elec_prices,
            "gas_price_eur_per_mwh": gas_price,
            "p_eb_max_kw_th": p_eb_max,
            "eta_eb": rng.uniform(0.95, 0.995),
            "p_gb_max_kw_th": p_gb_max,
            "eta_gb": rng.uniform(0.84, 0.94),
            "ets_carbon_price_eur_per_tco2": ets_price,
            "grid_emission_factor_kg_per_kwh": rng.uniform(0.0, 0.45),
            "grid_carbon_price_eur_per_tco2": rng.uniform(0.0, 80.0),
            "accumulator_volume_m3": acc_vol,
            "p_steam_min_bar": p_steam_min,
            "p_steam_max_bar": p_steam_max,
            "fill_frac": rng.uniform(0.65, 0.92),
            "initial_soc": init_soc,
            "eta_charge": eta_c,
            "eta_discharge": eta_d,
            "standby_loss_per_h": rng.uniform(0.0, 0.04),
            "dt_hours": dt_h,
            "enforce_terminal_state": enforce_term,
            "flash_condensate_flow_kg_per_h": rng.uniform(0.0, 3000.0),
            "baseline_mode": "gas_only" if trial % 2 == 0 else "no_accumulator",
        }
        if acc_vol > 0.0 and trial % 4 == 0:
            params["max_charge_kw_th"] = rng.uniform(1000.0, tot_cap)
            params["max_discharge_kw_th"] = rng.uniform(1000.0, tot_cap)

        res = evaluate_steam_header_flexibility(params)
        lp_cost = _solve_steam_header_highs_lp(params)
        dp_cost = float(res["flexible"]["total_cost_eur"])
        gap = abs(dp_cost - lp_cost)
        max_abs_gap = max(max_abs_gap, gap)

        assert gap < 1.0e-8, (
            f"Trial {trial}: DP={dp_cost:.10f}, LP={lp_cost:.10f}, gap={gap}"
        )
        assert (
            res["flexible"]["total_cost_eur"]
            <= res["baseline"]["total_cost_eur"] + 1.0e-8
        )
        assert (
            res["flexible"]["total_cost_eur"]
            <= res["no_accumulator_hybrid"]["total_cost_eur"] + 1.0e-8
        )
        assert (
            res["conservation"]["flexible_header_energy_balance_error_kwh_th"] < 1.0e-8
        )
        assert res["conservation"]["flexible_accumulator_balance_error_kwh_th"] < 1.0e-8
        if enforce_term:
            e_init = float(res["parameters"]["initial_energy_kwh_th"])
            assert abs(res["flexible"]["terminal_energy_kwh_th"] - e_init) < 1.0e-7

    assert max_abs_gap < 1.0e-8


def test_long_horizon_renormalization_highs_lp_exact_match() -> None:
    """Verify DP renormalization across 240 steps with high leak/standby decay matches HiGHS LP."""
    n = 240
    prices = [
        60.0 + 90.0 * math.sin(2.0 * math.pi * t / 24.0) - (50.0 if t % 48 < 4 else 0.0)
        for t in range(n)
    ]
    air_params: dict[str, Any] = {
        "demand_nm3_per_min": [
            18.0 + 5.0 * math.cos(2.0 * math.pi * t / 24.0) for t in range(n)
        ],
        "electricity_prices_eur_per_mwh": prices,
        "tank_volume_m3": 45.0,
        "p_min_bar_g": 6.0,
        "p_max_bar_g": 8.5,
        "p_init_bar_g": 7.0,
        "p_base_bar_g": 7.0,
        "rated_power_kw": 260.0,
        "rated_flow_nm3_per_min": 42.0,
        "pressure_power_penalty_per_bar": 0.09,
        "leak_rate_ref_nm3_per_min": 2.5,
        "dt_hours": 1.0,
        "enforce_terminal_pressure": True,
    }
    air_res = evaluate_compressed_air_flexibility(air_params)
    air_lp = _solve_compressed_air_highs_lp(air_params)
    assert abs(float(air_res["flexible"]["total_cost_eur"]) - air_lp) < 1.0e-8

    steam_params: dict[str, Any] = {
        "steam_demand_kw_th": [
            4000.0 + 1200.0 * math.sin(2.0 * math.pi * t / 24.0) for t in range(n)
        ],
        "electricity_prices_eur_per_mwh": prices,
        "gas_price_eur_per_mwh": 42.0,
        "ets_carbon_price_eur_per_tco2": 85.0,
        "p_eb_max_kw_th": 6000.0,
        "p_gb_max_kw_th": 6000.0,
        "accumulator_volume_m3": 100.0,
        "p_steam_min_bar": 5.0,
        "p_steam_max_bar": 20.0,
        "initial_soc": 0.5,
        "standby_loss_per_h": 0.05,
        "dt_hours": 1.0,
        "enforce_terminal_state": True,
    }
    steam_res = evaluate_steam_header_flexibility(steam_params)
    steam_lp = _solve_steam_header_highs_lp(steam_params)
    assert abs(float(steam_res["flexible"]["total_cost_eur"]) - steam_lp) < 1.0e-8


def test_steam_header_power_to_heat_co2_avoidance_and_flash_cascade() -> None:
    """Cheap/negative EPEX triggers power-to-heat fuel switching, cutting cost and CO2."""
    prices = [-50.0, -20.0, 5.0, 10.0, 180.0, 220.0, 190.0, 15.0]
    demand = [4000.0] * 8
    res = evaluate_steam_header_flexibility(
        {
            "steam_demand_kw_th": demand,
            "electricity_prices_eur_per_mwh": prices,
            "gas_price_eur_per_mwh": 45.0,
            "ets_carbon_price_eur_per_tco2": 85.0,
            "grid_emission_factor_kg_per_kwh": 0.05,
            "p_eb_max_kw_th": 6000.0,
            "p_gb_max_kw_th": 5000.0,
            "accumulator_volume_m3": 120.0,
            "p_steam_min_bar": 5.0,
            "p_steam_max_bar": 20.0,
            "initial_soc": 0.2,
            "standby_loss_per_h": 0.005,
            "flash_condensate_flow_kg_per_h": 5000.0,
            "enforce_terminal_state": True,
        }
    )
    assert res["savings"]["cost_savings_eur"] > 0.0
    assert res["savings"]["accumulator_arbitrage_savings_eur"] > 0.0
    assert res["savings"]["co2_avoided_tonnes"] > 0.0
    assert res["savings"]["gas_fuel_displaced_kwh"] > 0.0
    assert res["flexible"]["total_flash_recovery_kwh_th"] > 0.0
    assert res["conservation"]["flexible_header_energy_balance_error_kwh_th"] < 1.0e-9
    assert res["conservation"]["flexible_accumulator_balance_error_kwh_th"] < 1.0e-9


def test_steam_baseline_tight_capacity_standby_regression_cases() -> None:
    """Regression for tight boiler capacity + standby loss under enforce_terminal_state=True.

    Case 1: Peak demand equals boiler capacity at step 0, headroom at step 1 (no_accumulator).
    Case 2: Peak demand equals boiler capacity at final step T-1, headroom at step 0 (gas_only).
    Also tests tight compressed-air peak-at-end with leaks and 60 tight-capacity fuzz trials.
    """
    # Case 1: peak at step 0, recovery at step 1
    case1_params: dict[str, Any] = {
        "steam_demand_kw_th": [4000.0, 1000.0],
        "electricity_prices_eur_per_mwh": [80.0, 80.0],
        "gas_price_eur_per_mwh": 40.0,
        "p_eb_max_kw_th": 0.0,
        "p_gb_max_kw_th": 4000.0,
        "accumulator_volume_m3": 100.0,
        "p_steam_min_bar": 5.0,
        "p_steam_max_bar": 20.0,
        "initial_soc": 0.5,
        "standby_loss_per_h": 0.005,
        "dt_hours": 1.0,
        "enforce_terminal_state": True,
        "baseline_mode": "no_accumulator",
    }
    res1 = evaluate_steam_header_flexibility(case1_params)
    e_init1 = float(res1["parameters"]["initial_energy_kwh_th"])
    assert abs(res1["baseline"]["terminal_energy_kwh_th"] - e_init1) < 1.0e-8
    assert abs(res1["flexible"]["terminal_energy_kwh_th"] - e_init1) < 1.0e-8
    assert (
        res1["flexible"]["total_cost_eur"]
        <= res1["baseline"]["total_cost_eur"] + 1.0e-8
    )
    assert res1["savings"]["cost_savings_eur"] >= -1.0e-8
    assert (
        abs(
            res1["flexible"]["total_cost_eur"]
            - _solve_steam_header_highs_lp(case1_params)
        )
        < 1.0e-8
    )

    # Case 2: peak at final step T-1, pre-charge at step 0
    case2_params: dict[str, Any] = {
        "steam_demand_kw_th": [1000.0, 4000.0],
        "electricity_prices_eur_per_mwh": [80.0, 80.0],
        "gas_price_eur_per_mwh": 40.0,
        "p_eb_max_kw_th": 0.0,
        "p_gb_max_kw_th": 4000.0,
        "accumulator_volume_m3": 100.0,
        "p_steam_min_bar": 5.0,
        "p_steam_max_bar": 20.0,
        "initial_soc": 0.5,
        "standby_loss_per_h": 0.02,
        "dt_hours": 1.0,
        "enforce_terminal_state": True,
        "baseline_mode": "gas_only",
    }
    res2 = evaluate_steam_header_flexibility(case2_params)
    e_init2 = float(res2["parameters"]["initial_energy_kwh_th"])
    assert abs(res2["baseline"]["terminal_energy_kwh_th"] - e_init2) < 1.0e-8
    assert abs(res2["flexible"]["terminal_energy_kwh_th"] - e_init2) < 1.0e-8
    assert (
        res2["flexible"]["total_cost_eur"]
        <= res2["baseline"]["total_cost_eur"] + 1.0e-8
    )
    assert (
        res2["flexible"]["total_cost_eur"]
        <= res2["no_accumulator_hybrid"]["total_cost_eur"] + 1.0e-8
    )
    assert res2["savings"]["cost_savings_eur"] >= -1.0e-8
    assert (
        abs(
            res2["flexible"]["total_cost_eur"]
            - _solve_steam_header_highs_lp(case2_params)
        )
        < 1.0e-8
    )
    assert res2["conservation"]["baseline_accumulator_balance_error_kwh_th"] < 1.0e-9

    # Tight compressed-air peak at final step with leaks & enforce_terminal_pressure=True
    air_tight: dict[str, Any] = {
        "demand_nm3_per_min": [10.0, 19.0],
        "electricity_prices_eur_per_mwh": [60.0, 120.0],
        "tank_volume_m3": 120.0,
        "p_min_bar_g": 6.0,
        "p_max_bar_g": 8.0,
        "p_init_bar_g": 7.0,
        "p_base_bar_g": 7.0,
        "rated_power_kw": 120.0,
        "rated_flow_nm3_per_min": 20.0,
        "leak_rate_ref_nm3_per_min": 2.0,
        "dt_hours": 0.5,
        "enforce_terminal_pressure": True,
    }
    air_res = evaluate_compressed_air_flexibility(air_tight)
    assert abs(air_res["baseline"]["terminal_pressure_bar_g"] - 7.0) < 1.0e-8
    assert abs(air_res["flexible"]["terminal_pressure_bar_g"] - 7.0) < 1.0e-8
    assert (
        air_res["flexible"]["total_cost_eur"]
        <= air_res["baseline"]["total_cost_eur"] + 1.0e-8
    )
    assert (
        abs(
            air_res["flexible"]["total_cost_eur"]
            - _solve_compressed_air_highs_lp(air_tight)
        )
        < 1.0e-8
    )

    # 60 randomized tight-capacity standby fuzz trials
    rng = random.Random(28099)
    for trial in range(60):
        horizon = rng.randint(2, 16)
        dt_h = rng.choice([0.25, 0.5, 1.0])
        p_eb = 0.0 if trial % 3 == 0 else rng.uniform(1000.0, 4000.0)
        p_gb = rng.uniform(2000.0, 5000.0)
        tot_cap = p_eb + p_gb
        demand = [rng.uniform(0.1 * tot_cap, 0.8 * tot_cap) for _ in range(horizon)]
        # Pin at least one step (including first or last) to exact 100% boiler capacity
        demand[0 if trial % 2 == 0 else -1] = tot_cap
        prices = [rng.uniform(-60.0, 260.0) for _ in range(horizon)]
        res = evaluate_steam_header_flexibility(
            {
                "steam_demand_kw_th": demand,
                "electricity_prices_eur_per_mwh": prices,
                "gas_price_eur_per_mwh": rng.uniform(25.0, 80.0),
                "ets_carbon_price_eur_per_tco2": rng.uniform(0.0, 120.0),
                "p_eb_max_kw_th": p_eb,
                "p_gb_max_kw_th": p_gb,
                "accumulator_volume_m3": rng.uniform(40.0, 180.0),
                "p_steam_min_bar": 5.0,
                "p_steam_max_bar": 20.0,
                "initial_soc": rng.uniform(0.1, 0.75),
                "standby_loss_per_h": rng.uniform(0.005, 0.03),
                "dt_hours": dt_h,
                "enforce_terminal_state": True,
                "baseline_mode": "gas_only" if trial % 2 == 0 else "no_accumulator",
            }
        )
        e_init = float(res["parameters"]["initial_energy_kwh_th"])
        assert abs(res["baseline"]["terminal_energy_kwh_th"] - e_init) < 1.0e-7
        assert abs(res["flexible"]["terminal_energy_kwh_th"] - e_init) < 1.0e-7
        assert (
            res["flexible"]["total_cost_eur"]
            <= res["baseline"]["total_cost_eur"] + 1.0e-8
        )
        assert (
            res["flexible"]["total_cost_eur"]
            <= res["no_accumulator_hybrid"]["total_cost_eur"] + 1.0e-8
        )


# ---------------------------------------------------------------------------
# 4. 220 Randomized Fuzz Trials (Conservation, Bounds, Cost Dominance)
# ---------------------------------------------------------------------------


def test_220_randomized_fuzz_trials_both_subsystems() -> None:
    """Run 220 randomized fuzz trials verifying bounds, conservation, and cost dominance."""
    rng = random.Random(28003)

    for trial in range(110):
        horizon = rng.randint(4, 36)
        dt_h = rng.choice([0.25, 0.5, 1.0])
        p_min = rng.uniform(4.0, 8.0)
        p_max = p_min + rng.uniform(0.5, 4.0)
        p_base = rng.uniform(p_min, p_max)
        rated_flow = rng.uniform(15.0, 80.0)
        rated_power = rated_flow * rng.uniform(5.0, 7.5)
        q_leak = rng.uniform(0.0, 0.15 * rated_flow)
        demand = [rng.uniform(0.0, 0.7 * rated_flow) for _ in range(horizon)]
        prices = [rng.uniform(-200.0, 500.0) for _ in range(horizon)]

        res = evaluate_compressed_air_flexibility(
            {
                "demand_nm3_per_min": demand,
                "electricity_prices_eur_per_mwh": prices,
                "tank_volume_m3": rng.uniform(5.0, 200.0),
                "p_min_bar_g": p_min,
                "p_max_bar_g": p_max,
                "p_init_bar_g": p_base,
                "p_base_bar_g": p_base,
                "compressor_type": rng.choice(["vsd", "load_unload"]),
                "rated_power_kw": rated_power,
                "rated_flow_nm3_per_min": rated_flow,
                "pressure_power_penalty_per_bar": rng.uniform(0.0, 0.15),
                "leak_rate_ref_nm3_per_min": q_leak,
                "dt_hours": dt_h,
                "enforce_terminal_pressure": rng.choice([True, False]),
            }
        )
        assert (
            res["flexible"]["total_cost_eur"]
            <= res["baseline"]["total_cost_eur"] + 1.0e-8
        )
        assert res["conservation"]["flexible_air_volume_balance_error_nm3"] < 1.0e-8
        assert res["conservation"]["flexible_air_mass_balance_error_kg"] < 1.0e-8
        assert all(
            p_min - 1.0e-7 <= p <= p_max + 1.0e-7
            for p in res["flexible"]["pressure_bar_g"]
        )
        assert all(
            -1.0e-7 <= q <= rated_flow + 1.0e-7
            for q in res["flexible"]["compressor_flow_nm3_per_min"]
        )
        assert math.isfinite(res["flexible"]["total_cost_eur"])

    for trial in range(110):
        horizon = rng.randint(4, 36)
        dt_h = rng.choice([0.25, 0.5, 1.0])
        p_lo = rng.uniform(1.0, 12.0)
        p_hi = p_lo + rng.uniform(2.0, 25.0)
        p_eb = rng.uniform(500.0, 10000.0)
        p_gb = rng.uniform(500.0, 10000.0)
        cap = p_eb + p_gb
        demand = [rng.uniform(0.0, 0.75 * cap) for _ in range(horizon)]
        prices = [rng.uniform(-200.0, 500.0) for _ in range(horizon)]

        res = evaluate_steam_header_flexibility(
            {
                "steam_demand_kw_th": demand,
                "electricity_prices_eur_per_mwh": prices,
                "gas_price_eur_per_mwh": rng.uniform(10.0, 120.0),
                "ets_carbon_price_eur_per_tco2": rng.uniform(0.0, 180.0),
                "p_eb_max_kw_th": p_eb,
                "p_gb_max_kw_th": p_gb,
                "accumulator_volume_m3": rng.uniform(10.0, 250.0),
                "p_steam_min_bar": p_lo,
                "p_steam_max_bar": p_hi,
                "initial_soc": rng.uniform(0.0, 1.0),
                "standby_loss_per_h": rng.uniform(0.0, 0.05),
                "dt_hours": dt_h,
                "enforce_terminal_state": rng.choice([True, False]),
            }
        )
        e_max = float(res["accumulator"]["capacity_kwh_th"])
        assert (
            res["flexible"]["total_cost_eur"]
            <= res["baseline"]["total_cost_eur"] + 1.0e-8
        )
        assert (
            res["flexible"]["total_cost_eur"]
            <= res["no_accumulator_hybrid"]["total_cost_eur"] + 1.0e-8
        )
        assert (
            res["conservation"]["flexible_header_energy_balance_error_kwh_th"] < 1.0e-8
        )
        assert res["conservation"]["flexible_accumulator_balance_error_kwh_th"] < 1.0e-8
        assert all(
            -1.0e-6 <= e <= e_max + 1.0e-6
            for e in res["flexible"]["accumulator_energy_kwh_th"]
        )
        assert math.isfinite(res["flexible"]["total_cost_eur"])


# ---------------------------------------------------------------------------
# 5. Large-Scale Zero-Drift Runs (8,760h & 35,040-Step 50 MW_th)
# ---------------------------------------------------------------------------


def test_8760h_compressed_air_and_35040_step_50mw_steam_zero_drift() -> None:
    """Verify O(T log T) zero-drift accuracy over 8,760h and 35,040-step 50 MW_th runs."""
    # 8,760h hourly compressed-air plant
    n_hour = 8760
    air_prices = [
        70.0
        + 95.0 * math.sin(2.0 * math.pi * t / 24.0)
        - (40.0 if t % 168 < 6 else 0.0)
        for t in range(n_hour)
    ]
    air_demand = [
        22.0 + 8.0 * math.sin(2.0 * math.pi * t / 24.0) for t in range(n_hour)
    ]
    air_res = evaluate_compressed_air_flexibility(
        {
            "demand_nm3_per_min": air_demand,
            "electricity_prices_eur_per_mwh": air_prices,
            "tank_volume_m3": 150.0,
            "p_min_bar_g": 6.0,
            "p_max_bar_g": 8.5,
            "p_init_bar_g": 7.0,
            "p_base_bar_g": 7.0,
            "rated_power_kw": 300.0,
            "rated_flow_nm3_per_min": 50.0,
            "pressure_power_penalty_per_bar": 0.08,
            "leak_rate_ref_nm3_per_min": 2.0,
            "dt_hours": 1.0,
            "enforce_terminal_pressure": True,
        }
    )
    assert air_res["savings"]["cost_savings_eur"] > 0.0
    assert air_res["conservation"]["flexible_air_volume_balance_error_nm3"] < 1.0e-6
    assert air_res["conservation"]["flexible_energy_sum_error_kwh"] < 1.0e-7
    assert abs(air_res["flexible"]["terminal_pressure_bar_g"] - 7.0) < 1.0e-8

    # 35,040-step (15-min, full year) 50 MW_th industrial steam header + Ruths accumulator
    n_qtr = 35040
    steam_prices = [
        65.0
        + 110.0 * math.sin(2.0 * math.pi * t / 96.0)
        - (60.0 if t % 672 < 16 else 0.0)
        for t in range(n_qtr)
    ]
    steam_demand = [
        35_000.0 + 15_000.0 * math.sin(2.0 * math.pi * t / 96.0) for t in range(n_qtr)
    ]
    steam_res = evaluate_steam_header_flexibility(
        {
            "steam_demand_kw_th": steam_demand,
            "electricity_prices_eur_per_mwh": steam_prices,
            "gas_price_eur_per_mwh": 42.0,
            "ets_carbon_price_eur_per_tco2": 80.0,
            "p_eb_max_kw_th": 50_000.0,
            "p_gb_max_kw_th": 55_000.0,
            "accumulator_volume_m3": 800.0,
            "p_steam_min_bar": 6.0,
            "p_steam_max_bar": 25.0,
            "initial_soc": 0.5,
            "standby_loss_per_h": 0.008,
            "dt_hours": 0.25,
            "enforce_terminal_state": True,
        }
    )
    assert steam_res["savings"]["cost_savings_eur"] > 0.0
    assert steam_res["savings"]["accumulator_arbitrage_savings_eur"] > 0.0
    assert (
        steam_res["conservation"]["flexible_header_energy_balance_error_kwh_th"]
        < 1.0e-5
    )
    assert (
        steam_res["conservation"]["flexible_accumulator_balance_error_kwh_th"] < 1.0e-5
    )
    assert steam_res["conservation"]["flexible_thermal_neumaier_error_kwh_th"] < 1.0e-5
    e_init = float(steam_res["parameters"]["initial_energy_kwh_th"])
    assert abs(steam_res["flexible"]["terminal_energy_kwh_th"] - e_init) < 1.0e-6


def test_neumaier_accumulator_and_empty_dp_edge_case() -> None:
    acc = _NeumaierAccumulator()
    values = [1.0e16, 1.0, -1.0e16, 2.0, 3.0]
    for v in values:
        acc.add(v)
    assert acc.total == 6.0
    assert _neumaier_sum(values) == 6.0

    states, deltas = _solve_convex_storage_dp(4.2, [])
    assert states == [4.2]
    assert deltas == []


# ---------------------------------------------------------------------------
# 6. Unified Coupled-Plant Entrypoint & Caller Immutability
# ---------------------------------------------------------------------------


def test_coupled_industrial_plant_modes_and_immutability() -> None:
    shared_prices = [-30.0, 10.0, 190.0, 210.0, 15.0, 20.0]
    air_cfg: dict[str, Any] = {
        "demand_nm3_per_min": [12.0, 12.0, 15.0, 15.0, 12.0, 12.0],
        "tank_volume_m3": 80.0,
        "p_min_bar_g": 6.0,
        "p_max_bar_g": 8.5,
        "p_base_bar_g": 7.0,
        "rated_power_kw": 160.0,
        "rated_flow_nm3_per_min": 28.0,
    }
    steam_cfg: dict[str, Any] = {
        "steam_demand_kw_th": [3000.0, 3000.0, 4000.0, 4000.0, 3000.0, 3000.0],
        "gas_price_eur_per_mwh": 45.0,
        "ets_carbon_price_eur_per_tco2": 80.0,
        "p_eb_max_kw_th": 5000.0,
        "p_gb_max_kw_th": 5000.0,
        "accumulator_volume_m3": 90.0,
        "p_steam_min_bar": 5.0,
        "p_steam_max_bar": 18.0,
    }
    coupled_in: dict[str, Any] = {
        "electricity_prices_eur_per_mwh": shared_prices,
        "dt_hours": 1.0,
        "grid_emission_factor_kg_per_kwh": 0.15,
        "compressed_air": air_cfg,
        "steam_header": steam_cfg,
    }
    snapshot = copy.deepcopy(coupled_in)

    coupled = calculate_industrial_steam_air_flex(coupled_in)
    assert coupled_in == snapshot  # Caller immutability
    assert coupled["mode"] == "coupled"
    assert coupled["compressed_air"] is not None
    assert coupled["steam_header"] is not None
    ps = coupled["plant_summary"]
    assert ps["cost_savings_eur"] > 0.0
    assert (
        abs(
            ps["flexible_total_cost_eur"]
            - (
                coupled["compressed_air"]["flexible"]["total_cost_eur"]
                + coupled["steam_header"]["flexible"]["total_cost_eur"]
            )
        )
        < 1.0e-9
    )

    air_only = calculate_industrial_steam_air_flex(
        {"electricity_prices_eur_per_mwh": shared_prices, "compressed_air": air_cfg}
    )
    assert air_only["mode"] == "compressed_air_only"
    assert air_only["steam_header"] is None

    steam_only = calculate_industrial_steam_air_flex(
        {"electricity_prices_eur_per_mwh": shared_prices, "steam_header": steam_cfg}
    )
    assert steam_only["mode"] == "steam_header_only"
    assert steam_only["compressed_air"] is None


# ---------------------------------------------------------------------------
# 7. Exhaustive Validation & Purity Tests
# ---------------------------------------------------------------------------


def _valid_air_params() -> dict[str, Any]:
    return {
        "demand_nm3_per_min": [10.0, 12.0, 10.0, 8.0],
        "electricity_prices_eur_per_mwh": [40.0, 120.0, 80.0, 30.0],
        "tank_volume_m3": 50.0,
        "p_min_bar_g": 6.0,
        "p_max_bar_g": 8.0,
        "rated_power_kw": 120.0,
        "rated_flow_nm3_per_min": 20.0,
    }


def _valid_steam_params() -> dict[str, Any]:
    return {
        "steam_demand_kw_th": [2000.0, 2500.0, 2200.0, 1800.0],
        "electricity_prices_eur_per_mwh": [20.0, 140.0, 90.0, 10.0],
        "gas_price_eur_per_mwh": 40.0,
        "p_eb_max_kw_th": 3000.0,
        "p_gb_max_kw_th": 3000.0,
        "accumulator_volume_m3": 60.0,
        "p_steam_min_bar": 5.0,
        "p_steam_max_bar": 15.0,
    }


@pytest.mark.parametrize(
    ("bad_value", "exc_type"),
    [
        (True, TypeError),
        (False, TypeError),
        (float("nan"), ValueError),
        (float("inf"), ValueError),
        (float("-inf"), ValueError),
        ("10.0", TypeError),
    ],
)
def test_bad_numeric_values_rejected_across_helpers(
    bad_value: Any, exc_type: type[Exception]
) -> None:
    with pytest.raises(exc_type):
        t_sat_c(bad_value)
    with pytest.raises(exc_type):
        receiver_air_inventory(bad_value, 6.0)
    with pytest.raises(exc_type):
        ruths_accumulator_capacity(bad_value, 5.0, 15.0)

    air = _valid_air_params()
    air["tank_volume_m3"] = bad_value
    with pytest.raises(exc_type):
        evaluate_compressed_air_flexibility(air)

    steam = _valid_steam_params()
    steam["gas_price_eur_per_mwh"] = bad_value
    with pytest.raises(exc_type):
        evaluate_steam_header_flexibility(steam)


def test_validation_ranges_types_and_infeasibility() -> None:
    # Steam pressure bounds
    with pytest.raises(ValueError):
        t_sat_c(0.1)
    with pytest.raises(ValueError):
        t_sat_c(150.0)
    with pytest.raises(ValueError):
        flash_steam_fraction(5.0, 10.0)
    with pytest.raises(ValueError):
        ruths_accumulator_capacity(50.0, 10.0, 10.0)
    with pytest.raises(ValueError):
        ruths_accumulator_capacity(0.0, 10.0, 5.0)
    with pytest.raises(ValueError):
        ruths_accumulator_capacity(50.0, 5.0, 15.0, fill_frac=1.0)

    # Non-mapping params
    with pytest.raises(TypeError):
        evaluate_compressed_air_flexibility("invalid")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        evaluate_steam_header_flexibility(123)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        calculate_industrial_steam_air_flex({})

    # Compressed-air edge validation
    air = _valid_air_params()
    air["demand_nm3_per_min"] = []
    with pytest.raises(ValueError):
        evaluate_compressed_air_flexibility(air)

    air = _valid_air_params()
    air["demand_nm3_per_min"] = "not-a-list"
    with pytest.raises(TypeError):
        evaluate_compressed_air_flexibility(air)

    air = _valid_air_params()
    air["electricity_prices_eur_per_mwh"] = [10.0, 20.0]
    with pytest.raises(ValueError):
        evaluate_compressed_air_flexibility(air)

    air = _valid_air_params()
    air["p_max_bar_g"] = 6.0
    with pytest.raises(ValueError):
        evaluate_compressed_air_flexibility(air)

    air = _valid_air_params()
    air["compressor_type"] = "turbine"
    with pytest.raises(ValueError):
        evaluate_compressed_air_flexibility(air)

    air = _valid_air_params()
    air["enforce_terminal_pressure"] = 1
    with pytest.raises(TypeError):
        evaluate_compressed_air_flexibility(air)

    air = _valid_air_params()
    air["demand_nm3_per_min"] = [500.0, 500.0, 500.0, 500.0]
    with pytest.raises(ValueError, match="Infeasible"):
        evaluate_compressed_air_flexibility(air)

    # Steam-header edge validation
    steam = _valid_steam_params()
    steam["p_eb_max_kw_th"] = 0.0
    steam["p_gb_max_kw_th"] = 0.0
    with pytest.raises(ValueError):
        evaluate_steam_header_flexibility(steam)

    steam = _valid_steam_params()
    steam["baseline_mode"] = "invalid"
    with pytest.raises(ValueError):
        evaluate_steam_header_flexibility(steam)

    steam = _valid_steam_params()
    steam["steam_demand_kw_th"] = [50_000.0, 50_000.0, 50_000.0, 50_000.0]
    with pytest.raises(ValueError, match="Infeasible"):
        evaluate_steam_header_flexibility(steam)

    # Coupled horizon / dt mismatches
    with pytest.raises(ValueError, match="horizon mismatch"):
        calculate_industrial_steam_air_flex(
            {
                "compressed_air": _valid_air_params(),
                "steam_header": {
                    **_valid_steam_params(),
                    "steam_demand_kw_th": [1000.0, 1000.0],
                    "electricity_prices_eur_per_mwh": [20.0, 30.0],
                },
            }
        )

    with pytest.raises(ValueError, match="dt_hours mismatch"):
        calculate_industrial_steam_air_flex(
            {
                "compressed_air": {**_valid_air_params(), "dt_hours": 0.5},
                "steam_header": {**_valid_steam_params(), "dt_hours": 1.0},
            }
        )


def test_module_stdlib_purity_and_zero_bare_sum() -> None:
    """Verify module imports ONLY allowed stdlib modules and has ZERO bare sum() calls."""
    mod_path = (
        pathlib.Path(__file__).resolve().parents[3]
        / "app"
        / "services"
        / "calculations"
        / "industrial_steam_air_flex.py"
    )
    tree = ast.parse(mod_path.read_text(encoding="utf-8"))
    allowed_roots = {
        "__future__",
        "collections",
        "dataclasses",
        "heapq",
        "math",
        "typing",
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] in allowed_roots
        elif isinstance(node, ast.ImportFrom):
            assert node.module is not None
            assert node.module.split(".")[0] in allowed_roots
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                assert node.func.id != "sum", "Bare sum() is forbidden; use math.fsum"
