"""Comprehensive unit, property, LP cross-check, fuzz, and annual stress tests for
`app.services.calculations.offshore_hybrid_export`.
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

from app.services.calculations.offshore_hybrid_export import (
    HOURS_PER_YEAR,
    RFNBO_FOSSIL_COMPARATOR_KG_CO2E_PER_KG_H2,
    SQRT_3,
    STANDARD_AIR_DENSITY_KG_M3,
    TWO_PI,
    compute_offshore_hybrid_generation,
    evaluate_offshore_hybrid_park,
    evaluate_subsea_export_cable,
    optimize_h2_buffer_dispatch,
    optimize_offshore_hybrid_dispatch,
)

# ---------------------------------------------------------------------------
# Independent Dense Scipy (HiGHS) LP Reference Solvers
# ---------------------------------------------------------------------------


def _solve_hybrid_dispatch_dense_lp(params: dict[str, Any]) -> float:
    """Independent dense LP formulation of `optimize_offshore_hybrid_dispatch` using HiGHS.

    Returns exact optimal net dispatch revenue [EUR].
    """
    gen_mw: list[float] = [float(x) for x in params["generation_mw"]]
    spot: list[float] = [float(x) for x in params["spot_price_eur_per_mwh"]]
    n = len(gen_mw)
    dt_raw = params.get("dt_hours", 1.0)
    dt: list[float] = (
        [float(dt_raw)] * n
        if isinstance(dt_raw, (int, float))
        else [float(x) for x in dt_raw]
    )
    export_var_cost = float(params.get("export_var_cost_eur_per_mwh", 0.0))
    include_no_load = bool(params.get("include_cable_no_load_cost", True))

    cable_params = dict(params["cable"])
    cable_params["n_steps"] = n
    cable_params["dt_hours"] = dt
    cable_eval = evaluate_subsea_export_cable(cable_params)
    k_segs = int(cable_eval["export_pwl_segments"])
    seg_mw_list: list[float] = [float(x) for x in cable_eval["pwl_segment_mw"]]
    etas_list: list[list[float]] = [
        [float(e) for e in row] for row in cable_eval["pwl_efficiencies"]
    ]
    no_load_mw_list: list[float] = [float(x) for x in cable_eval["no_load_loss_mw"]]

    el_cfg: dict[str, Any] = dict(params.get("electrolyser") or {})
    el_loc = str(el_cfg.get("location", "offshore"))
    el_max_mw = float(el_cfg.get("max_power_mw", 0.0))
    el_nom_frac = float(el_cfg.get("nominal_load_fraction", 1.0))
    sec_nom = float(el_cfg.get("sec_nominal_kwh_per_kg", 52.0)) / 1_000.0
    sec_ov = float(el_cfg.get("sec_overload_kwh_per_kg", sec_nom * 1_000.0)) / 1_000.0
    h2_p_raw = el_cfg.get("h2_price_eur_per_kg", 4.0)
    h2_p: list[float] = (
        [float(h2_p_raw)] * n
        if isinstance(h2_p_raw, (int, float))
        else [float(x) for x in h2_p_raw]
    )
    el_var_om = float(el_cfg.get("var_om_eur_per_kg", 0.20))

    bess_cfg: dict[str, Any] = dict(params.get("bess") or {})
    cap = float(bess_cfg.get("capacity_mwh", 0.0))
    s_min = float(bess_cfg.get("min_soc_mwh", 0.0))
    s_max = float(bess_cfg.get("max_soc_mwh", cap))
    s_init = float(bess_cfg.get("initial_soc_mwh", s_min))
    s_term_min = float(bess_cfg.get("terminal_min_soc_mwh", s_min))
    s_term_max = float(bess_cfg.get("terminal_max_soc_mwh", s_max))
    p_chg = float(bess_cfg.get("max_charge_mw", 0.0))
    p_dis = float(bess_cfg.get("max_discharge_mw", 0.0))
    eta_c = float(bess_cfg.get("charge_efficiency", 0.95))
    eta_d = float(bess_cfg.get("discharge_efficiency", 0.95))
    ret_raw = bess_cfg.get("retention_per_hour", 1.0)
    ret_h: list[float] = (
        [float(ret_raw)] * n
        if isinstance(ret_raw, (int, float))
        else [float(x) for x in ret_raw]
    )
    deg_c = float(bess_cfg.get("charge_degradation_eur_per_mwh", 0.0))
    deg_d = float(bess_cfg.get("discharge_degradation_eur_per_mwh", 0.0))

    # Variable layout per step t:
    # 0: chg_t, 1: dis_t, 2: soc_{t+1}, 3: el_nom_t, 4: el_ov_t, 5: grid_sold_t,
    # 6: curt_off_t, 7: curt_on_t, 8..8+k_segs-1: exp_seg_{t,k}
    stride = 8 + k_segs
    n_vars = n * stride

    c: list[float] = [0.0] * n_vars
    bounds: list[tuple[float, float | None]] = [(0.0, None)] * n_vars
    a_eq_rows: list[list[float]] = []
    b_eq_vals: list[float] = []

    no_load_const_parts: list[float] = []

    for t in range(n):
        base = t * stride
        dt_t = dt[t]
        g_t = gen_mw[t] * dt_t
        gamma_t = 0.0 if ret_h[t] == 0.0 else ret_h[t] ** dt_t

        idx_chg = base + 0
        idx_dis = base + 1
        idx_soc = base + 2
        idx_el_nom = base + 3
        idx_el_ov = base + 4
        idx_grid = base + 5
        idx_curt_off = base + 6
        idx_curt_on = base + 7

        # Bounds
        bounds[idx_chg] = (0.0, p_chg * dt_t)
        bounds[idx_dis] = (0.0, p_dis * dt_t)
        if t == n - 1:
            bounds[idx_soc] = (s_term_min, s_term_max)
        else:
            bounds[idx_soc] = (s_min, s_max)
        bounds[idx_el_nom] = (0.0, el_max_mw * el_nom_frac * dt_t)
        bounds[idx_el_ov] = (0.0, el_max_mw * (1.0 - el_nom_frac) * dt_t)
        bounds[idx_grid] = (0.0, None)
        bounds[idx_curt_off] = (0.0, None)
        bounds[idx_curt_on] = (0.0, None)
        for k in range(k_segs):
            bounds[base + 8 + k] = (0.0, seg_mw_list[t] * dt_t)

        # Objective: minimize negative net revenue
        c[idx_chg] = deg_c
        c[idx_dis] = deg_d
        c[idx_grid] = -spot[t]
        c[idx_el_nom] = -(h2_p[t] - el_var_om) / sec_nom
        c[idx_el_ov] = -(h2_p[t] - el_var_om) / sec_ov
        for k in range(k_segs):
            c[base + 8 + k] = export_var_cost

        if include_no_load:
            no_load_const_parts.append(spot[t] * no_load_mw_list[t] * dt_t)

        # Constraint 1: SoC transition: soc_{t+1} - gamma_t * soc_t - eta_c * chg_t + (1/eta_d) * dis_t = 0
        row_soc = [0.0] * n_vars
        row_soc[idx_soc] = 1.0
        row_soc[idx_chg] = -eta_c
        row_soc[idx_dis] = 1.0 / eta_d
        if t == 0:
            rhs_soc = gamma_t * s_init
        else:
            row_soc[(t - 1) * stride + 2] = -gamma_t
            rhs_soc = 0.0
        a_eq_rows.append(row_soc)
        b_eq_vals.append(rhs_soc)

        if el_loc == "offshore":
            # Offshore bus balance: sum_k exp_k + el_nom + el_ov + chg + curt_off - dis = g_t
            row_bus = [0.0] * n_vars
            for k in range(k_segs):
                row_bus[base + 8 + k] = 1.0
            row_bus[idx_el_nom] = 1.0
            row_bus[idx_el_ov] = 1.0
            row_bus[idx_chg] = 1.0
            row_bus[idx_curt_off] = 1.0
            row_bus[idx_dis] = -1.0
            a_eq_rows.append(row_bus)
            b_eq_vals.append(g_t)

            # Onshore delivery: grid_sold + curt_on - sum_k eta_k * exp_k = 0
            row_on = [0.0] * n_vars
            row_on[idx_grid] = 1.0
            row_on[idx_curt_on] = 1.0
            for k in range(k_segs):
                row_on[base + 8 + k] = -etas_list[t][k]
            a_eq_rows.append(row_on)
            b_eq_vals.append(0.0)
        else:
            # Offshore bus balance (onshore electrolyser): sum_k exp_k + chg + curt_off - dis = g_t
            row_bus = [0.0] * n_vars
            for k in range(k_segs):
                row_bus[base + 8 + k] = 1.0
            row_bus[idx_chg] = 1.0
            row_bus[idx_curt_off] = 1.0
            row_bus[idx_dis] = -1.0
            a_eq_rows.append(row_bus)
            b_eq_vals.append(g_t)

            # Onshore delivery: grid_sold + el_nom + el_ov + curt_on - sum_k eta_k * exp_k = 0
            row_on = [0.0] * n_vars
            row_on[idx_grid] = 1.0
            row_on[idx_el_nom] = 1.0
            row_on[idx_el_ov] = 1.0
            row_on[idx_curt_on] = 1.0
            for k in range(k_segs):
                row_on[base + 8 + k] = -etas_list[t][k]
            a_eq_rows.append(row_on)
            b_eq_vals.append(0.0)

    res = linprog(
        c=c,
        A_eq=a_eq_rows,
        b_eq=b_eq_vals,
        bounds=bounds,
        method="highs",
        options={
            "dual_feasibility_tolerance": 1e-10,
            "primal_feasibility_tolerance": 1e-10,
        },
    )
    assert res.success, f"HiGHS LP failed: {res.message}"
    lp_obj = -math.fsum(ci * float(xi) for ci, xi in zip(c, res.x, strict=True))
    return lp_obj - math.fsum(no_load_const_parts)


def _solve_h2_buffer_dense_lp(params: dict[str, Any]) -> float:
    """Independent dense LP formulation of `optimize_h2_buffer_dispatch` using HiGHS."""
    inflow: list[float] = [float(x) for x in params["h2_inflow_kg"]]
    n = len(inflow)
    dt_raw = params.get("dt_hours", 1.0)
    dt: list[float] = (
        [float(dt_raw)] * n
        if isinstance(dt_raw, (int, float))
        else [float(x) for x in dt_raw]
    )
    p_raw = params["h2_offtake_price_eur_per_kg"]
    prices: list[float] = (
        [float(p_raw)] * n
        if isinstance(p_raw, (int, float))
        else [float(x) for x in p_raw]
    )
    d_raw = params.get("h2_offtake_demand_kg", 0.0)
    demand: list[float] = (
        [float(d_raw)] * n
        if isinstance(d_raw, (int, float))
        else [float(x) for x in d_raw]
    )
    short_pen = float(params.get("shortfall_penalty_eur_per_kg", 0.0))
    cap_rate_raw = params.get("max_offtake_kg_per_h")
    cap_rate: list[float] | None = (
        None
        if cap_rate_raw is None
        else (
            [float(cap_rate_raw)] * n
            if isinstance(cap_rate_raw, (int, float))
            else [float(x) for x in cap_rate_raw]
        )
    )

    cap = float(params.get("capacity_kg", 0.0))
    h_min = float(params.get("min_inventory_kg", 0.0))
    h_max = float(params.get("max_inventory_kg", cap))
    h_init = float(params.get("initial_inventory_kg", h_min))
    h_term_min = float(params.get("terminal_min_inventory_kg", h_min))
    h_term_max = float(params.get("terminal_max_inventory_kg", h_max))
    inj_rate = float(params.get("max_injection_kg_per_h", 0.0))
    wdr_rate = float(params.get("max_withdrawal_kg_per_h", 0.0))
    eta_inj = float(params.get("injection_efficiency", 0.99))
    eta_wdr = float(params.get("withdrawal_efficiency", 0.99))
    ret_raw = params.get("retention_per_hour", 1.0)
    ret_h: list[float] = (
        [float(ret_raw)] * n
        if isinstance(ret_raw, (int, float))
        else [float(x) for x in ret_raw]
    )
    comp_cost = float(params.get("compression_cost_eur_per_kg", 0.0))
    wdr_cost = float(params.get("withdrawal_cost_eur_per_kg", 0.0))

    # Variables per step: 0: m_in, 1: m_out, 2: h_{t+1}, 3: firm_s, 4: merch_s, 5: short, 6: vent
    stride = 7
    n_vars = n * stride
    c = [0.0] * n_vars
    bounds: list[tuple[float, float | None]] = [(0.0, None)] * n_vars
    a_eq_rows: list[list[float]] = []
    b_eq_vals: list[float] = []
    a_ub_rows: list[list[float]] = []
    b_ub_vals: list[float] = []

    for t in range(n):
        b = t * stride
        dt_t = dt[t]
        gamma_t = 0.0 if ret_h[t] == 0.0 else ret_h[t] ** dt_t

        bounds[b + 0] = (0.0, inj_rate * dt_t)
        bounds[b + 1] = (0.0, wdr_rate * dt_t)
        bounds[b + 2] = (h_term_min, h_term_max) if t == n - 1 else (h_min, h_max)
        bounds[b + 3] = (0.0, demand[t])
        bounds[b + 4] = (0.0, None)
        bounds[b + 5] = (0.0, demand[t])
        bounds[b + 6] = (0.0, None)

        c[b + 0] = comp_cost
        c[b + 1] = wdr_cost
        c[b + 3] = -prices[t]
        c[b + 4] = -prices[t]
        c[b + 5] = short_pen

        # Tank dynamics
        row_h = [0.0] * n_vars
        row_h[b + 2] = 1.0
        row_h[b + 0] = -eta_inj
        row_h[b + 1] = 1.0 / eta_wdr
        if t == 0:
            rhs_h = gamma_t * h_init
        else:
            row_h[(t - 1) * stride + 2] = -gamma_t
            rhs_h = 0.0
        a_eq_rows.append(row_h)
        b_eq_vals.append(rhs_h)

        # Manifold mass balance: firm_s + merch_s + m_in + vent - m_out = inflow[t]
        row_m = [0.0] * n_vars
        row_m[b + 3] = 1.0
        row_m[b + 4] = 1.0
        row_m[b + 0] = 1.0
        row_m[b + 6] = 1.0
        row_m[b + 1] = -1.0
        a_eq_rows.append(row_m)
        b_eq_vals.append(inflow[t])

        # Firm demand balance: firm_s + short = demand[t]
        row_d = [0.0] * n_vars
        row_d[b + 3] = 1.0
        row_d[b + 5] = 1.0
        a_eq_rows.append(row_d)
        b_eq_vals.append(demand[t])

        if cap_rate is not None:
            row_cap = [0.0] * n_vars
            row_cap[b + 3] = 1.0
            row_cap[b + 4] = 1.0
            a_ub_rows.append(row_cap)
            b_ub_vals.append(cap_rate[t] * dt_t)

    res = linprog(
        c=c,
        A_ub=a_ub_rows if a_ub_rows else None,
        b_ub=b_ub_vals if b_ub_vals else None,
        A_eq=a_eq_rows,
        b_eq=b_eq_vals,
        bounds=bounds,
        method="highs",
        options={
            "dual_feasibility_tolerance": 1e-10,
            "primal_feasibility_tolerance": 1e-10,
        },
    )
    assert res.success, f"HiGHS H2 buffer LP failed: {res.message}"
    return -math.fsum(ci * float(xi) for ci, xi in zip(c, res.x, strict=True))


# ---------------------------------------------------------------------------
# 1. AST Purity & Hygiene Checks
# ---------------------------------------------------------------------------


def test_module_ast_purity_and_zero_bare_sum() -> None:
    """Verify strict stdlib-only imports, zero bare sum(), and zero IO/side effects."""
    mod_path = (
        pathlib.Path(__file__).resolve().parents[3]
        / "app"
        / "services"
        / "calculations"
        / "offshore_hybrid_export.py"
    )
    tree = ast.parse(mod_path.read_text(encoding="utf-8"))

    allowed_imports = {
        "__future__",
        "collections.abc",
        "dataclasses",
        "heapq",
        "math",
        "typing",
    }
    forbidden_calls = {
        "sum",
        "open",
        "print",
        "eval",
        "exec",
        "__import__",
    }

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name in allowed_imports, f"Forbidden import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            assert node.module in allowed_imports, (
                f"Forbidden import from: {node.module}"
            )
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                assert node.func.id not in forbidden_calls, (
                    f"Forbidden builtin call: {node.func.id} at line {node.lineno}"
                )


# ---------------------------------------------------------------------------
# 2. Offshore Wind & Floating PV Generation Physics Tests
# ---------------------------------------------------------------------------


def test_offshore_wind_iec_power_curve_and_density_scaling() -> None:
    """Verify cut-in, cubic ramp, rated plateau, storm cut-out, wake/array/avail, and air density."""
    # Speeds: below cut-in, exact cut-in, mid cubic, rated, above rated, storm cut-out
    speeds = [2.5, 3.0, 7.5, 12.0, 18.0, 26.0]
    res = compute_offshore_hybrid_generation(
        {
            "wind_speed_m_s": speeds,
            "wind_rated_mw": 500.0,
            "wind_cut_in_m_s": 3.0,
            "wind_rated_m_s": 12.0,
            "wind_cut_out_m_s": 25.0,
            "wind_wake_loss_fraction": 0.10,
            "wind_array_efficiency": 0.98,
            "wind_availability": 0.96,
            "air_density_kg_m3": STANDARD_AIR_DENSITY_KG_M3,
        }
    )
    mult = 0.90 * 0.98 * 0.96
    p = res["wind_power_mw"]
    assert p[0] == 0.0
    assert p[1] == pytest.approx(0.0, abs=1e-12)
    expected_mid = 500.0 * ((7.5**3 - 3.0**3) / (12.0**3 - 3.0**3)) * mult
    assert p[2] == pytest.approx(expected_mid, rel=1e-12)
    assert p[3] == pytest.approx(500.0 * mult, rel=1e-12)
    assert p[4] == pytest.approx(500.0 * mult, rel=1e-12)
    assert p[5] == 0.0
    assert res["storm_cutout_hours"] == pytest.approx(1.0, abs=1e-12)

    # Higher winter air density boosts sub-rated wind power
    res_dense = compute_offshore_hybrid_generation(
        {
            "wind_speed_m_s": [7.5],
            "wind_rated_mw": 500.0,
            "air_density_kg_m3": 1.30,
        }
    )
    res_light = compute_offshore_hybrid_generation(
        {
            "wind_speed_m_s": [7.5],
            "wind_rated_mw": 500.0,
            "air_density_kg_m3": 1.15,
        }
    )
    assert res_dense["wind_power_mw"][0] > res_light["wind_power_mw"][0]

    # Very low air density pushing v_eq below cut-in produces zero
    res_very_light = compute_offshore_hybrid_generation(
        {
            "wind_speed_m_s": [3.05],
            "wind_rated_mw": 500.0,
            "wind_cut_in_m_s": 3.0,
            "air_density_kg_m3": 0.90,
        }
    )
    assert res_very_light["wind_power_mw"][0] == 0.0


def test_floating_pv_water_cooling_wave_tilt_and_correlation() -> None:
    """Verify water-cooling cell temperature benefit, wave tilt loss, AC clipping, and correlation."""
    res = compute_offshore_hybrid_generation(
        {
            "wind_speed_m_s": [4.0, 8.0, 12.0, 4.0],
            "wind_rated_mw": 100.0,
            "fpv_dc_capacity_mw": 100.0,
            "fpv_ac_capacity_mw": 80.0,
            "irradiance_w_m2": [1_100.0, 600.0, 0.0, 900.0],
            "ambient_temp_c": [28.0, 24.0, 15.0, 26.0],
            "sea_surface_temp_c": [14.0, 14.0, 14.0, 14.0],
            "significant_wave_height_m": [0.5, 2.0, 3.0, 4.0],
            "export_cable_rating_mw": 100.0,
        }
    )
    # Cool seawater reduces cell temp below ambient + uncooled rise -> positive cooling gain
    assert res["fpv_water_cooling_gain_mwh"] > 0.0
    # Inverter AC clipping respected
    assert max(res["fpv_power_mw"]) <= 80.0 + 1e-12
    # Wave derating monotonically decreases with H_s
    w_der = res["fpv_wave_derating_factor"]
    assert w_der[0] > w_der[1] > w_der[2] > w_der[3]
    # Anti-correlated wind & solar -> negative Pearson correlation, complementarity > 1
    assert res["wind_pv_pearson_correlation"] < 0.0
    assert res["complementarity_index"] > 1.0
    assert (
        res["raw_cable_exceedance_hybrid_mwh"] >= res["raw_cable_exceedance_wind_mwh"]
    )

    # Zero-variance PV series -> safe 0.0 correlation
    res_zero_pv = compute_offshore_hybrid_generation(
        {
            "wind_speed_m_s": [5.0, 10.0, 15.0],
            "wind_rated_mw": 200.0,
            "fpv_dc_capacity_mw": 0.0,
        }
    )
    assert res_zero_pv["wind_pv_pearson_correlation"] == 0.0
    assert res_zero_pv["fpv_energy_mwh"] == 0.0


# ---------------------------------------------------------------------------
# 3. Subsea Export Cable Physics Tests (HVAC, HVDC-VSC, IEC 60287)
# ---------------------------------------------------------------------------


def test_hvac_cable_charging_current_ampacity_and_ohmic_losses() -> None:
    """Verify exact HVAC charging reactive current, active ampacity derating, and I^2 R loss."""
    v_kv = 220.0
    f_hz = 50.0
    c_uf = 0.20
    length_km = 80.0
    r_ohm = 0.025
    i_rated = 1_200.0

    res = evaluate_subsea_export_cable(
        {
            "technology": "hvac",
            "voltage_kv": v_kv,
            "frequency_hz": f_hz,
            "cable_length_km": length_km,
            "n_circuits": 2,
            "rated_current_a": i_rated,
            "resistance_ohm_per_km": r_ohm,
            "capacitance_uf_per_km": c_uf,
            "reactive_compensation_fraction": 0.0,
            "seabed_temp_c": 15.0,
            "sent_power_mw": [0.0, 300.0, 600.0],
            "export_pwl_segments": 10,
        }
    )
    expected_ic = (
        TWO_PI * f_hz * (c_uf * 1e-6) * ((v_kv * 1_000.0) / SQRT_3) * length_km
    )
    assert res["charging_reactive_current_a"] == pytest.approx(expected_ic, rel=1e-12)

    expected_i_act = math.sqrt(i_rated**2 - expected_ic**2)
    expected_p_max = 2.0 * SQRT_3 * v_kv * expected_i_act * 1e-3
    assert res["active_max_current_a"][0] == pytest.approx(expected_i_act, rel=1e-12)
    assert res["active_capacity_mw"][0] == pytest.approx(expected_p_max, rel=1e-12)

    # Active I^2 R loss at P = 600 MW: (R' * L) / (N_c * V_LL^2) * P^2
    expected_var_loss_600 = (r_ohm * length_km / (2.0 * v_kv**2)) * (600.0**2)
    assert res["variable_loss_mw"][2] == pytest.approx(expected_var_loss_600, rel=1e-12)
    # Distributed charging loss: N_c * I_c^2 * R' * L * 1e-6
    expected_chg_loss = 2.0 * (expected_ic**2) * r_ohm * length_km * 1e-6
    assert res["no_load_loss_mw"][0] == pytest.approx(expected_chg_loss, rel=1e-12)

    # 50% reactive compensation strictly increases active capacity
    res_comp = evaluate_subsea_export_cable(
        {
            "technology": "hvac",
            "voltage_kv": v_kv,
            "cable_length_km": length_km,
            "n_circuits": 2,
            "rated_current_a": i_rated,
            "resistance_ohm_per_km": r_ohm,
            "capacitance_uf_per_km": c_uf,
            "reactive_compensation_fraction": 0.5,
        }
    )
    assert res_comp["active_capacity_mw"][0] > res["active_capacity_mw"][0]

    # Critical cable length where I_c >= I_max collapses active capacity to 0.0
    res_collapsed = evaluate_subsea_export_cable(
        {
            "technology": "hvac",
            "voltage_kv": 220.0,
            "cable_length_km": 300.0,
            "rated_current_a": 900.0,
            "resistance_ohm_per_km": 0.025,
            "capacitance_uf_per_km": 0.22,
        }
    )
    assert res_collapsed["active_capacity_mw"][0] == 0.0


def test_hvdc_vsc_cable_converter_losses_and_iec60287_seabed_derating() -> None:
    """Verify HVDC-VSC zero charging current, 3-term converter + DC I^2 R loss, and IEC 60287."""
    res = evaluate_subsea_export_cable(
        {
            "technology": "hvdc_vsc",
            "dc_voltage_kv": 640.0,
            "cable_length_km": 180.0,
            "n_circuits": 1,
            "rated_current_a": 1_600.0,
            "resistance_ohm_per_km": 0.015,
            "converter_rated_mw": 1_000.0,
            "n_converter_stations": 2,
            "converter_no_load_loss_fraction": 0.0025,
            "converter_linear_loss_fraction": 0.0035,
            "converter_quad_loss_fraction": 0.0040,
            "seabed_temp_c": [5.0, 15.0, 30.0, 90.0],
            "sent_power_mw": [800.0, 800.0, 800.0, 800.0],
        }
    )
    assert res["charging_reactive_current_a"] == 0.0

    # IEC 60287 thermal derating factors: sqrt((90 - T) / (90 - 15))
    tf = res["thermal_derating_factor"]
    assert tf[0] == pytest.approx(math.sqrt(85.0 / 75.0), rel=1e-12)
    assert tf[1] == pytest.approx(1.0, rel=1e-12)
    assert tf[2] == pytest.approx(math.sqrt(60.0 / 75.0), rel=1e-12)
    assert tf[3] == 0.0
    assert res["effective_active_capacity_mw"][3] == 0.0
    assert res["clamped_sent_power_mw"][3] == 0.0
    assert res["clipped_power_mw"][3] == pytest.approx(800.0, abs=1e-12)

    # Verify exact losses at T=15 C, P=800 MW
    p = 800.0
    a0 = 2.0 * 0.0025 * 1_000.0
    a1 = 2.0 * 0.0035
    a2 = (2.0 * 0.0040 / 1_000.0) + (2.0 * 0.015 * 180.0) / (640.0**2)
    assert res["no_load_loss_mw"][1] == pytest.approx(a0, rel=1e-12)
    assert res["variable_loss_mw"][1] == pytest.approx(a1 * p + a2 * p * p, rel=1e-12)

    # PWL refinement reduces discretization error strictly
    err_k2 = evaluate_subsea_export_cable(
        {
            "technology": "hvdc_vsc",
            "dc_voltage_kv": 640.0,
            "cable_length_km": 180.0,
            "rated_current_a": 1_600.0,
            "resistance_ohm_per_km": 0.015,
            "converter_rated_mw": 1_000.0,
            "sent_power_mw": [333.0, 667.0],
            "export_pwl_segments": 2,
        }
    )["pwl_vs_continuous_loss_diff_mwh"]
    err_k16 = evaluate_subsea_export_cable(
        {
            "technology": "hvdc_vsc",
            "dc_voltage_kv": 640.0,
            "cable_length_km": 180.0,
            "rated_current_a": 1_600.0,
            "resistance_ohm_per_km": 0.015,
            "converter_rated_mw": 1_000.0,
            "sent_power_mw": [333.0, 667.0],
            "export_pwl_segments": 16,
        }
    )["pwl_vs_continuous_loss_diff_mwh"]
    assert 0.0 <= err_k16 < err_k2


# ---------------------------------------------------------------------------
# 4. Exact Slope Trick DP vs Independent Dense HiGHS LP (>= 60 Trials, < 1e-9 EUR)
# ---------------------------------------------------------------------------


def _make_random_dispatch_case(rng: random.Random, trial: int) -> dict[str, Any]:
    """Generate diverse randomized dispatch trials covering all physics & edge regimes."""
    n = rng.randint(6, 32)
    tech = "hvac" if trial % 2 == 0 else "hvdc_vsc"
    el_loc = "offshore" if (trial // 2) % 2 == 0 else "onshore"

    if trial % 5 == 0:
        dt_hours: float | list[float] = [
            rng.choice([0.25, 0.5, 1.0, 1.5, 2.0]) for _ in range(n)
        ]
    else:
        dt_hours = rng.choice([0.25, 0.5, 1.0])

    gen_mw = [rng.uniform(0.0, 600.0) for _ in range(n)]
    # Mix negative, zero, spiky, and flat degenerate spot prices
    spot: list[float] = []
    for t in range(n):
        mode = rng.random()
        if mode < 0.25:
            spot.append(rng.uniform(-80.0, -0.5))
        elif mode < 0.35:
            spot.append(0.0)
        elif mode < 0.50 and t > 0:
            spot.append(spot[-1])  # intentional flat slope tie!
        else:
            spot.append(rng.uniform(10.0, 220.0))

    if tech == "hvac":
        cable: dict[str, Any] = {
            "technology": "hvac",
            "voltage_kv": 220.0,
            "cable_length_km": rng.uniform(25.0, 90.0),
            "n_circuits": rng.choice([1, 2]),
            "rated_current_a": rng.uniform(800.0, 1_400.0),
            "resistance_ohm_per_km": rng.uniform(0.015, 0.045),
            "capacitance_uf_per_km": rng.uniform(0.14, 0.22),
            "reactive_compensation_fraction": rng.choice([0.0, 0.5]),
            "seabed_temp_c": [rng.uniform(4.0, 24.0) for _ in range(n)],
            "export_pwl_segments": rng.choice([1, 4, 8]),
        }
    else:
        cable = {
            "technology": "hvdc_vsc",
            "dc_voltage_kv": rng.choice([640.0, 1_050.0]),
            "cable_length_km": rng.uniform(80.0, 260.0),
            "n_circuits": 1,
            "rated_current_a": rng.uniform(600.0, 1_400.0),
            "resistance_ohm_per_km": rng.uniform(0.010, 0.025),
            "converter_rated_mw": rng.uniform(250.0, 500.0),
            "seabed_temp_c": [rng.uniform(4.0, 24.0) for _ in range(n)],
            "export_pwl_segments": rng.choice([1, 4, 8]),
        }

    cap = rng.uniform(50.0, 400.0) if trial % 11 != 0 else 0.0
    s_min = rng.uniform(0.0, 0.2 * cap)
    s_max = rng.uniform(max(s_min, 0.6 * cap), cap)
    s_init = rng.uniform(s_min, s_max)

    # Explicitly exercise gamma == 0 (retention_per_hour == 0.0) on multiple trials!
    if trial in (3, 17, 31, 47, 63):
        ret_h = 0.0
        # Ensure s_min == 0 so zero retention is feasible when generation can be 0
        s_min = 0.0
        s_init = rng.uniform(0.0, s_max)
        s_term_min = 0.0
        s_term_max = s_max
    else:
        ret_h = rng.choice([1.0, 0.999, 0.99, 0.96, 0.90])
        if ret_h < 1.0:
            # Keep s_min == 0 so low-gen steps never become infeasible under decay
            s_min = 0.0
        s_init = rng.uniform(s_min, s_max)
        # Keep terminal bounds guaranteed feasible
        dt_list = [dt_hours] * n if isinstance(dt_hours, float) else dt_hours
        passive = s_init
        for d_t in dt_list:
            passive *= ret_h**d_t
        if trial % 4 == 0:
            # Exact / tight terminal target around passive reachable point
            s_term_min = max(s_min, min(s_max, passive))
            s_term_max = min(
                s_max, s_term_min + rng.uniform(0.0, 0.1 * (s_max - s_min))
            )
        else:
            s_term_min = s_min
            s_term_max = rng.uniform(max(s_min, passive), s_max)

    el_nom_frac = rng.choice([1.0, 0.75, 0.85])
    sec_nom = rng.uniform(48.0, 56.0)
    sec_ov = sec_nom + (0.0 if el_nom_frac == 1.0 else rng.uniform(2.0, 10.0))

    return {
        "generation_mw": gen_mw,
        "spot_price_eur_per_mwh": spot,
        "dt_hours": dt_hours,
        "cable": cable,
        "export_var_cost_eur_per_mwh": rng.choice([0.0, 1.5, 4.0]),
        "include_cable_no_load_cost": bool(trial % 3 != 0),
        "electrolyser": {
            "location": el_loc,
            "max_power_mw": rng.uniform(0.0, 250.0),
            "nominal_load_fraction": el_nom_frac,
            "sec_nominal_kwh_per_kg": sec_nom,
            "sec_overload_kwh_per_kg": sec_ov,
            "h2_price_eur_per_kg": [rng.uniform(2.0, 7.5) for _ in range(n)],
            "var_om_eur_per_kg": rng.uniform(0.0, 0.6),
        },
        "bess": {
            "capacity_mwh": cap,
            "min_soc_mwh": s_min,
            "max_soc_mwh": s_max,
            "initial_soc_mwh": s_init,
            "terminal_min_soc_mwh": s_term_min,
            "terminal_max_soc_mwh": s_term_max,
            "max_charge_mw": rng.uniform(0.0, 180.0) if cap > 0 else 0.0,
            "max_discharge_mw": rng.uniform(0.0, 180.0) if cap > 0 else 0.0,
            "charge_efficiency": rng.uniform(0.82, 1.0),
            "discharge_efficiency": rng.uniform(0.82, 1.0),
            "retention_per_hour": ret_h,
            "charge_degradation_eur_per_mwh": rng.choice([0.0, 1.0, 5.0]),
            "discharge_degradation_eur_per_mwh": rng.choice([0.0, 1.0, 5.0]),
        },
    }


def test_slope_trick_matches_highs_lp_across_80_randomized_trials() -> None:
    """Cross-check exact Slope Trick DP against independent dense HiGHS LP across 80 trials to < 1e-9 EUR."""
    rng = random.Random(307_2026)
    for trial in range(80):
        params = _make_random_dispatch_case(rng, trial)
        dp_res = optimize_offshore_hybrid_dispatch(params)
        lp_rev = _solve_hybrid_dispatch_dense_lp(params)

        dp_rev = float(dp_res["net_dispatch_revenue_eur"])
        assert abs(dp_rev - lp_rev) < 1e-9, (
            f"Trial {trial} mismatch: DP={dp_rev:.12f}, HiGHS={lp_rev:.12f}, "
            f"diff={abs(dp_rev - lp_rev):.3e}"
        )

        # Verify primal feasibility & exact bus energy conservation at every step
        bess = params["bess"]
        soc = dp_res["bess_soc_mwh"]
        assert len(soc) == len(params["generation_mw"]) + 1
        assert soc[0] == pytest.approx(bess["initial_soc_mwh"], abs=1e-11)
        assert (
            bess["terminal_min_soc_mwh"] - 1e-9
            <= soc[-1]
            <= bess["terminal_max_soc_mwh"] + 1e-9
        )

        dt_raw = params["dt_hours"]
        n = len(params["generation_mw"])
        dt_list = (
            [float(dt_raw)] * n
            if isinstance(dt_raw, (int, float))
            else [float(x) for x in dt_raw]
        )
        ret_h = float(bess["retention_per_hour"])
        eta_c = float(bess["charge_efficiency"])
        eta_d = float(bess["discharge_efficiency"])
        el_loc = str(params["electrolyser"]["location"])

        for t in range(n):
            assert (
                bess["min_soc_mwh"] - 1e-9 <= soc[t + 1] <= bess["max_soc_mwh"] + 1e-9
            )
            gamma_t = 0.0 if ret_h == 0.0 else ret_h ** dt_list[t]
            expected_next = (
                gamma_t * soc[t]
                + eta_c * dp_res["bess_charge_mwh"][t]
                - dp_res["bess_discharge_mwh"][t] / eta_d
            )
            assert soc[t + 1] == pytest.approx(expected_next, abs=1e-9)

            g_t = params["generation_mw"][t] * dt_list[t]
            lhs = g_t + dp_res["bess_discharge_mwh"][t]
            if el_loc == "offshore":
                rhs = (
                    dp_res["export_sent_mwh"][t]
                    + dp_res["electrolyser_mwh"][t]
                    + dp_res["bess_charge_mwh"][t]
                    + dp_res["curtailed_mwh"][t]
                )
            else:
                rhs = (
                    dp_res["export_sent_mwh"][t]
                    + dp_res["bess_charge_mwh"][t]
                    + dp_res["curtailed_mwh"][t]
                )
                assert (
                    dp_res["grid_sold_mwh"][t] + dp_res["electrolyser_mwh"][t]
                    <= dp_res["export_delivered_mwh"][t] + 1e-9
                )
            assert lhs == pytest.approx(rhs, abs=1e-9)


def test_h2_buffer_slope_trick_matches_highs_lp_across_25_randomized_trials() -> None:
    """Cross-check exact H2 buffer Slope Trick DP against dense HiGHS LP across 25 trials to < 1e-9 EUR."""
    rng = random.Random(307_999)
    for trial in range(25):
        n = rng.randint(6, 28)
        dt_hours: float | list[float] = (
            [rng.choice([0.25, 0.5, 1.0, 2.0]) for _ in range(n)]
            if trial % 3 == 0
            else rng.choice([0.25, 1.0])
        )
        inflow = [rng.uniform(0.0, 500.0) for _ in range(n)]
        prices = [
            rng.uniform(-1.0, 9.0) if rng.random() < 0.2 else rng.uniform(2.0, 8.0)
            for _ in range(n)
        ]
        demand = [rng.uniform(0.0, 400.0) if trial % 2 == 0 else 0.0 for _ in range(n)]
        cap = rng.uniform(200.0, 3_000.0)
        ret_h = 0.0 if trial in (4, 15) else rng.choice([1.0, 0.9995, 0.98])
        h_min = 0.0 if ret_h < 1.0 else rng.uniform(0.0, 0.15 * cap)
        h_max = cap
        h_init = rng.uniform(h_min, h_max)

        dt_list = [dt_hours] * n if isinstance(dt_hours, float) else dt_hours
        passive = h_init
        for d_t in dt_list:
            passive *= 0.0 if ret_h == 0.0 else ret_h**d_t

        h_term_min = h_min if trial % 4 != 0 else min(h_max, max(h_min, passive))
        h_term_max = h_max if trial % 4 != 0 else min(h_max, h_term_min + 0.2 * cap)

        params: dict[str, Any] = {
            "h2_inflow_kg": inflow,
            "h2_offtake_price_eur_per_kg": prices,
            "dt_hours": dt_hours,
            "h2_offtake_demand_kg": demand,
            "shortfall_penalty_eur_per_kg": rng.uniform(0.0, 12.0),
            "max_offtake_kg_per_h": None
            if trial % 2 == 0
            else rng.uniform(150.0, 600.0),
            "capacity_kg": cap,
            "min_inventory_kg": h_min,
            "max_inventory_kg": h_max,
            "initial_inventory_kg": h_init,
            "terminal_min_inventory_kg": h_term_min,
            "terminal_max_inventory_kg": h_term_max,
            "max_injection_kg_per_h": rng.uniform(50.0, 500.0),
            "max_withdrawal_kg_per_h": rng.uniform(50.0, 500.0),
            "injection_efficiency": rng.uniform(0.92, 1.0),
            "withdrawal_efficiency": rng.uniform(0.92, 1.0),
            "retention_per_hour": ret_h,
            "compression_cost_eur_per_kg": rng.uniform(0.0, 0.4),
            "withdrawal_cost_eur_per_kg": rng.uniform(0.0, 0.3),
        }

        dp_res = optimize_h2_buffer_dispatch(params)
        lp_rev = _solve_h2_buffer_dense_lp(params)
        dp_rev = float(dp_res["net_offtake_revenue_eur"])
        assert abs(dp_rev - lp_rev) < 1e-9, (
            f"H2 buffer trial {trial} mismatch: DP={dp_rev:.12f}, HiGHS={lp_rev:.12f}"
        )


def test_gamma_zero_interior_step_decoupling_matches_highs() -> None:
    """Verify exact gamma == 0 decoupling on both single-step and multi-step horizons."""
    # All gamma == 0 with non-zero terminal target reachable by charging in final step
    params: dict[str, Any] = {
        "generation_mw": [200.0, 150.0, 300.0, 180.0],
        "spot_price_eur_per_mwh": [-20.0, 120.0, -10.0, 50.0],
        "dt_hours": [1.0, 1.0, 1.0, 1.0],
        "cable": {
            "technology": "hvdc_vsc",
            "dc_voltage_kv": 640.0,
            "cable_length_km": 100.0,
            "rated_current_a": 1_000.0,
            "resistance_ohm_per_km": 0.015,
            "converter_rated_mw": 400.0,
        },
        "electrolyser": {
            "location": "offshore",
            "max_power_mw": 100.0,
            "h2_price_eur_per_kg": 4.5,
        },
        "bess": {
            "capacity_mwh": 100.0,
            "min_soc_mwh": 0.0,
            "max_soc_mwh": 100.0,
            "initial_soc_mwh": 40.0,
            "terminal_min_soc_mwh": 25.0,
            "terminal_max_soc_mwh": 25.0,
            "max_charge_mw": 60.0,
            "max_discharge_mw": 60.0,
            "charge_efficiency": 0.9,
            "discharge_efficiency": 0.9,
            "retention_per_hour": 0.0,
        },
    }
    dp_res = optimize_offshore_hybrid_dispatch(params)
    lp_rev = _solve_hybrid_dispatch_dense_lp(params)
    assert dp_res["bess_soc_mwh"][0] == pytest.approx(40.0, abs=1e-12)
    assert dp_res["bess_soc_mwh"][-1] == pytest.approx(25.0, abs=1e-9)
    assert abs(dp_res["net_dispatch_revenue_eur"] - lp_rev) < 1e-9

    # Mixed interior gamma == 0 splitting positive-retention blocks
    mixed_params: dict[str, Any] = {
        "generation_mw": [220.0, 140.0, 310.0, 180.0, 260.0, 90.0, 200.0],
        "spot_price_eur_per_mwh": [-15.0, 130.0, 45.0, -25.0, 160.0, 20.0, 95.0],
        "dt_hours": [1.0, 0.5, 1.0, 1.0, 0.5, 1.0, 1.0],
        "cable": params["cable"],
        "electrolyser": params["electrolyser"],
        "bess": {
            "capacity_mwh": 120.0,
            "min_soc_mwh": 0.0,
            "max_soc_mwh": 120.0,
            "initial_soc_mwh": 50.0,
            "terminal_min_soc_mwh": 15.0,
            "terminal_max_soc_mwh": 40.0,
            "max_charge_mw": 70.0,
            "max_discharge_mw": 70.0,
            "charge_efficiency": 0.92,
            "discharge_efficiency": 0.88,
            "retention_per_hour": [0.98, 0.99, 0.0, 0.97, 0.99, 0.0, 0.95],
        },
    }
    mixed_dp = optimize_offshore_hybrid_dispatch(mixed_params)
    mixed_lp = _solve_hybrid_dispatch_dense_lp(mixed_params)
    assert abs(mixed_dp["net_dispatch_revenue_eur"] - mixed_lp) < 1e-9


# ---------------------------------------------------------------------------
# 5. Baseline-Delta, Strict Dominance, Accounting Parity & 220 Fuzz Trials
# ---------------------------------------------------------------------------


def test_wind_only_degenerate_hybrid_exact_equality() -> None:
    """When FPV=0, BESS=0, Electrolyser=0, hybrid matches wind-only baseline to < 1e-9 EUR."""
    res = evaluate_offshore_hybrid_park(
        {
            "generation": {
                "wind_speed_m_s": [2.0, 7.0, 11.5, 14.0, 18.0, 27.0],
                "wind_rated_mw": 600.0,
                "fpv_dc_capacity_mw": 0.0,
            },
            "cable": {
                "technology": "hvac",
                "voltage_kv": 220.0,
                "cable_length_km": 60.0,
                "n_circuits": 2,
                "rated_current_a": 1_000.0,
                "resistance_ohm_per_km": 0.025,
                "capacitance_uf_per_km": 0.18,
            },
            "spot_price_eur_per_mwh": [-35.0, 0.0, 40.0, 95.0, -5.0, 60.0],
        }
    )
    econ = res["economics"]
    assert econ["shared_feasible_bounds"] is True
    assert econ["baseline_dominance_verified"] is True
    assert abs(econ["net_revenue_gain_eur"]) < 1e-9
    assert abs(econ["avoided_curtailment_mwh"]) < 1e-9
    assert (
        abs(
            econ["hybrid_net_revenue_eur"] - res["dispatch"]["net_dispatch_revenue_eur"]
        )
        < 1e-9
    )
    assert econ["lcoh_total_eur_per_kg"] is None
    assert econ["lcoh_direct_eur_per_kg"] is None


def test_randomized_fuzz_220_trials_parity_and_baseline_dominance() -> None:
    """Run 220 randomized end-to-end fuzz trials checking < 1e-9 parity & baseline dominance."""
    rng = random.Random(307_4242)
    for trial in range(220):
        n = rng.randint(4, 24)
        tech = "hvac" if trial % 2 == 0 else "hvdc_vsc"
        el_loc = "offshore" if (trial // 2) % 2 == 0 else "onshore"
        dt_hours: float | list[float] = (
            [rng.choice([0.25, 0.5, 1.0]) for _ in range(n)]
            if trial % 4 == 0
            else rng.choice([0.25, 1.0])
        )

        wind_speeds = [rng.uniform(0.0, 28.0) for _ in range(n)]
        irradiance = [rng.uniform(0.0, 1_050.0) for _ in range(n)]
        spot = [
            rng.uniform(-100.0, -1.0) if rng.random() < 0.3 else rng.uniform(0.0, 180.0)
            for _ in range(n)
        ]

        cable: dict[str, Any] = (
            {
                "technology": "hvac",
                "voltage_kv": 220.0,
                "cable_length_km": rng.uniform(20.0, 85.0),
                "n_circuits": rng.choice([1, 2]),
                "rated_current_a": rng.uniform(900.0, 1_500.0),
                "resistance_ohm_per_km": rng.uniform(0.015, 0.04),
                "capacitance_uf_per_km": rng.uniform(0.14, 0.21),
                "seabed_temp_c": [rng.uniform(3.0, 22.0) for _ in range(n)],
            }
            if tech == "hvac"
            else {
                "technology": "hvdc_vsc",
                "dc_voltage_kv": 640.0,
                "cable_length_km": rng.uniform(60.0, 240.0),
                "rated_current_a": rng.uniform(800.0, 1_600.0),
                "resistance_ohm_per_km": rng.uniform(0.010, 0.025),
                "converter_rated_mw": rng.uniform(300.0, 700.0),
                "seabed_temp_c": [rng.uniform(3.0, 22.0) for _ in range(n)],
            }
        )

        bess_cap = rng.uniform(0.0, 300.0)
        ret_h = 0.0 if trial % 19 == 0 else rng.choice([1.0, 0.999, 0.98])
        s_init = rng.uniform(0.0, bess_cap)
        # Keep passive idle trajectory feasible on shared bounds
        params: dict[str, Any] = {
            "generation": {
                "wind_speed_m_s": wind_speeds,
                "wind_rated_mw": rng.uniform(100.0, 800.0),
                "fpv_dc_capacity_mw": rng.uniform(0.0, 250.0),
                "irradiance_w_m2": irradiance,
                "ambient_temp_c": [rng.uniform(4.0, 28.0) for _ in range(n)],
                "sea_surface_temp_c": [rng.uniform(4.0, 20.0) for _ in range(n)],
                "significant_wave_height_m": [rng.uniform(0.0, 4.5) for _ in range(n)],
            },
            "cable": cable,
            "spot_price_eur_per_mwh": spot,
            "dt_hours": dt_hours,
            "export_var_cost_eur_per_mwh": rng.uniform(0.0, 3.0),
            "include_cable_no_load_cost": bool(trial % 2 == 0),
            "electrolyser": {
                "location": el_loc,
                "max_power_mw": rng.uniform(0.0, 300.0),
                "nominal_load_fraction": rng.choice([1.0, 0.8]),
                "sec_nominal_kwh_per_kg": rng.uniform(48.0, 55.0),
                "sec_overload_kwh_per_kg": rng.uniform(55.0, 62.0),
                "h2_price_eur_per_kg": rng.uniform(2.0, 7.0),
                "var_om_eur_per_kg": rng.uniform(0.0, 0.5),
            },
            "bess": {
                "capacity_mwh": bess_cap,
                "min_soc_mwh": 0.0,
                "max_soc_mwh": bess_cap,
                "initial_soc_mwh": s_init,
                "terminal_min_soc_mwh": 0.0,
                "terminal_max_soc_mwh": bess_cap,
                "max_charge_mw": rng.uniform(0.0, 150.0) if bess_cap > 0 else 0.0,
                "max_discharge_mw": rng.uniform(0.0, 150.0) if bess_cap > 0 else 0.0,
                "charge_efficiency": rng.uniform(0.85, 1.0),
                "discharge_efficiency": rng.uniform(0.85, 1.0),
                "retention_per_hour": ret_h,
                "charge_degradation_eur_per_mwh": rng.uniform(0.0, 4.0),
                "discharge_degradation_eur_per_mwh": rng.uniform(0.0, 4.0),
            },
            "economics": {
                "discount_rate": rng.choice([0.0, 0.05, 0.08]),
                "project_lifetime_years": rng.choice([15, 20, 25]),
                "fpv_capex_eur": rng.uniform(0.0, 1e8),
                "bess_capex_eur": rng.uniform(0.0, 5e7),
                "electrolyser_capex_eur": rng.uniform(0.0, 1.5e8),
                "electrolyser_fixed_om_eur_per_yr": rng.uniform(0.0, 3e6),
            },
        }
        if trial % 5 == 0:
            params["h2_buffer"] = {
                "capacity_kg": rng.uniform(500.0, 5_000.0),
                "max_injection_kg_per_h": rng.uniform(100.0, 1_000.0),
                "max_withdrawal_kg_per_h": rng.uniform(100.0, 1_000.0),
                "h2_offtake_price_eur_per_kg": [
                    rng.uniform(3.0, 8.0) for _ in range(n)
                ],
                "retention_per_hour": rng.choice([1.0, 0.999]),
            }

        res = evaluate_offshore_hybrid_park(params)
        econ = res["economics"]
        disp = res["dispatch"]
        base = res["baseline"]

        # Exact < 1e-9 EUR accounting parity between dispatch and economics
        expected_hyb_rev = (
            disp["net_dispatch_revenue_eur"] + econ["h2_buffer_uplift_eur"]
        )
        assert abs(econ["hybrid_net_revenue_eur"] - expected_hyb_rev) < 1e-9
        assert abs(econ["baseline_net_revenue_eur"] - base["net_revenue_eur"]) < 1e-9
        assert (
            abs(
                econ["net_revenue_gain_eur"]
                - (econ["hybrid_net_revenue_eur"] - econ["baseline_net_revenue_eur"])
            )
            < 1e-9
        )

        # Strict baseline dominance on shared feasible bounds
        if econ["shared_feasible_bounds"]:
            assert econ["baseline_dominance_verified"] is True
            assert (
                econ["hybrid_net_revenue_eur"]
                >= econ["baseline_net_revenue_eur"] - 1e-9
            )

        # Finite outputs everywhere
        for k, v in econ.items():
            if isinstance(v, float):
                assert math.isfinite(v), (
                    f"Non-finite economics[{k}]={v} in trial {trial}"
                )


# ---------------------------------------------------------------------------
# 6. Annual Stress Runs: 8,760h Hourly & 35,040-Step 15-Min MTU (Zero Drift)
# ---------------------------------------------------------------------------


def test_annual_8760h_north_sea_hvdc_hybrid_park_stress() -> None:
    """Full 8,760h North Sea hybrid park with HVDC-VSC, BESS decay renormalization, H2 & LCOH."""
    n = 8_760
    wind_speeds: list[float] = []
    irradiance: list[float] = []
    spot_prices: list[float] = []
    amb_temp: list[float] = []
    sea_temp: list[float] = []
    waves: list[float] = []

    for h in range(n):
        day_of_year = (h // 24) / 365.0
        hour_of_day = h % 24
        # Winter-peaking North Sea wind, summer-peaking solar
        v = (
            9.5
            + 3.5 * math.cos(TWO_PI * day_of_year)
            + 3.0 * math.sin(TWO_PI * h / 53.0)
        )
        wind_speeds.append(max(0.5, v))
        solar_day = max(0.0, math.sin(math.pi * (hour_of_day - 6.0) / 12.0))
        solar_season = 0.35 + 0.65 * (0.5 - 0.5 * math.cos(TWO_PI * day_of_year))
        irradiance.append(950.0 * solar_day * solar_season)
        # Negative EPEX prices during high-wind / sunny midday hours
        p = 65.0 - 55.0 * max(0.0, (v - 10.0) / 5.0) - 45.0 * solar_day * solar_season
        spot_prices.append(p)
        amb_temp.append(12.0 - 7.0 * math.cos(TWO_PI * day_of_year))
        sea_temp.append(11.0 - 5.0 * math.cos(TWO_PI * (day_of_year - 0.08)))
        waves.append(1.2 + 0.8 * math.cos(TWO_PI * day_of_year))

    res = evaluate_offshore_hybrid_park(
        {
            "generation": {
                "wind_speed_m_s": wind_speeds,
                "wind_rated_mw": 1_000.0,
                "fpv_dc_capacity_mw": 250.0,
                "fpv_ac_capacity_mw": 220.0,
                "irradiance_w_m2": irradiance,
                "ambient_temp_c": amb_temp,
                "sea_surface_temp_c": sea_temp,
                "significant_wave_height_m": waves,
            },
            "cable": {
                "technology": "hvdc_vsc",
                "dc_voltage_kv": 640.0,
                "cable_length_km": 140.0,
                "n_circuits": 1,
                "rated_current_a": 1_250.0,
                "resistance_ohm_per_km": 0.015,
                "converter_rated_mw": 750.0,
                "seabed_temp_c": sea_temp,
                "export_pwl_segments": 8,
            },
            "spot_price_eur_per_mwh": spot_prices,
            "electrolyser": {
                "location": "offshore",
                "max_power_mw": 300.0,
                "nominal_load_fraction": 0.85,
                "sec_nominal_kwh_per_kg": 51.0,
                "sec_overload_kwh_per_kg": 56.0,
                "h2_price_eur_per_kg": 4.8,
                "var_om_eur_per_kg": 0.25,
            },
            "bess": {
                "capacity_mwh": 400.0,
                "min_soc_mwh": 0.0,
                "max_soc_mwh": 400.0,
                "initial_soc_mwh": 100.0,
                "terminal_min_soc_mwh": 0.0,
                "terminal_max_soc_mwh": 400.0,
                "max_charge_mw": 150.0,
                "max_discharge_mw": 150.0,
                "charge_efficiency": 0.94,
                "discharge_efficiency": 0.94,
                "retention_per_hour": 0.998,  # 0.998^8760 = 2.4e-8 -> triggers renormalization!
                "charge_degradation_eur_per_mwh": 2.0,
                "discharge_degradation_eur_per_mwh": 2.0,
            },
            "h2_buffer": {
                "capacity_kg": 80_000.0,
                "max_injection_kg_per_h": 8_000.0,
                "max_withdrawal_kg_per_h": 8_000.0,
                "h2_offtake_price_eur_per_kg": [
                    4.5 + 0.8 * math.sin(TWO_PI * h / 168.0) for h in range(n)
                ],
                "retention_per_hour": 0.9999,
            },
            "economics": {
                "discount_rate": 0.07,
                "project_lifetime_years": 25,
                "fpv_capex_eur": 180_000_000.0,
                "bess_capex_eur": 110_000_000.0,
                "electrolyser_capex_eur": 360_000_000.0,
                "h2_buffer_capex_eur": 25_000_000.0,
                "fpv_fixed_om_eur_per_yr": 4_000_000.0,
                "bess_fixed_om_eur_per_yr": 2_000_000.0,
                "electrolyser_fixed_om_eur_per_yr": 9_000_000.0,
                "h2_buffer_fixed_om_eur_per_yr": 500_000.0,
                "grid_emission_factor_tco2e_per_mwh": 0.28,
                "smr_h2_emission_factor_kg_co2e_per_kg_h2": RFNBO_FOSSIL_COMPARATOR_KG_CO2E_PER_KG_H2,
            },
        }
    )

    econ = res["economics"]
    disp = res["dispatch"]
    assert disp["total_hours"] == pytest.approx(HOURS_PER_YEAR, abs=1e-9)
    assert econ["annualization_factor"] == pytest.approx(1.0, abs=1e-12)
    assert disp["negative_price_hours"] > 0.0
    assert disp["negative_price_electrolyser_mwh"] > 0.0
    assert econ["annualized_h2_production_tonnes_per_yr"] > 0.0
    assert econ["lcoh_total_eur_per_kg"] is not None
    assert econ["lcoh_total_eur_per_kg"] >= econ["lcoh_direct_eur_per_kg"]
    assert econ["hybrid_net_revenue_eur"] > econ["baseline_net_revenue_eur"]
    assert econ["baseline_dominance_verified"] is True
    assert econ["avoided_co2_delta_tco2e"] > 0.0
    assert (
        abs(
            econ["hybrid_net_revenue_eur"]
            - (disp["net_dispatch_revenue_eur"] + econ["h2_buffer_uplift_eur"])
        )
        < 1e-9
    )


def test_annual_35040_15min_mtu_hvac_zero_drift_stress() -> None:
    """Full 35,040-step (15-min MTU) HVAC run verifying zero numerical drift."""
    n = 35_040
    dt = 0.25
    wind_speeds = [
        max(
            0.0,
            9.0
            + 4.5 * math.sin(TWO_PI * i / 192.0)
            + 2.5 * math.cos(TWO_PI * i / 35_040.0),
        )
        for i in range(n)
    ]
    irradiance = [
        850.0 * max(0.0, math.sin(TWO_PI * ((i % 96) - 24) / 96.0)) for i in range(n)
    ]
    spot = [
        55.0
        + 45.0 * math.sin(TWO_PI * i / 96.0)
        - 35.0 * max(0.0, (wind_speeds[i] - 11.0) / 4.0)
        for i in range(n)
    ]

    res = evaluate_offshore_hybrid_park(
        {
            "generation": {
                "wind_speed_m_s": wind_speeds,
                "wind_rated_mw": 500.0,
                "fpv_dc_capacity_mw": 120.0,
                "irradiance_w_m2": irradiance,
            },
            "cable": {
                "technology": "hvac",
                "voltage_kv": 220.0,
                "cable_length_km": 65.0,
                "n_circuits": 2,
                "rated_current_a": 1_050.0,
                "resistance_ohm_per_km": 0.024,
                "capacitance_uf_per_km": 0.18,
                "reactive_compensation_fraction": 0.5,
                "export_pwl_segments": 6,
            },
            "spot_price_eur_per_mwh": spot,
            "dt_hours": dt,
            "electrolyser": {
                "location": "onshore",
                "max_power_mw": 150.0,
                "h2_price_eur_per_kg": 4.5,
            },
            "bess": {
                "capacity_mwh": 200.0,
                "min_soc_mwh": 0.0,
                "max_soc_mwh": 200.0,
                "initial_soc_mwh": 50.0,
                "terminal_min_soc_mwh": 0.0,
                "terminal_max_soc_mwh": 200.0,
                "max_charge_mw": 80.0,
                "max_discharge_mw": 80.0,
                "charge_efficiency": 0.95,
                "discharge_efficiency": 0.95,
                "retention_per_hour": 0.996,  # 0.996^8760 = 5.7e-16 -> multiple renormalizations!
            },
        }
    )

    disp = res["dispatch"]
    econ = res["economics"]
    assert disp["n_steps"] == n
    assert disp["total_hours"] == pytest.approx(HOURS_PER_YEAR, abs=1e-9)
    assert econ["baseline_dominance_verified"] is True
    assert abs(econ["hybrid_net_revenue_eur"] - disp["net_dispatch_revenue_eur"]) < 1e-9

    # Verify zero SoC drift across all 35,040 steps
    gamma_step = 0.996**dt
    soc = disp["bess_soc_mwh"]
    chg = disp["bess_charge_mwh"]
    dis = disp["bess_discharge_mwh"]
    max_soc_err = 0.0
    for t in range(n):
        pred = gamma_step * soc[t] + 0.95 * chg[t] - dis[t] / 0.95
        max_soc_err = max(max_soc_err, abs(soc[t + 1] - pred))
    assert max_soc_err < 1e-9


# ---------------------------------------------------------------------------
# 7. Exhaustive Input Validation & Caller Immutability
# ---------------------------------------------------------------------------


def test_caller_immutability_across_all_entrypoints() -> None:
    """Verify none of the 5 public functions mutate caller-owned dicts or lists."""
    gen_in: dict[str, Any] = {
        "wind_speed_m_s": [5.0, 10.0, 15.0],
        "wind_rated_mw": 200.0,
        "fpv_dc_capacity_mw": 50.0,
        "irradiance_w_m2": [200.0, 600.0, 800.0],
    }
    gen_snap = copy.deepcopy(gen_in)
    compute_offshore_hybrid_generation(gen_in)
    assert gen_in == gen_snap

    cable_in: dict[str, Any] = {
        "technology": "hvac",
        "voltage_kv": 220.0,
        "cable_length_km": 50.0,
        "rated_current_a": 1_000.0,
        "resistance_ohm_per_km": 0.025,
        "sent_power_mw": [100.0, 200.0, 250.0],
    }
    cable_snap = copy.deepcopy(cable_in)
    evaluate_subsea_export_cable(cable_in)
    assert cable_in == cable_snap

    disp_in: dict[str, Any] = {
        "generation_mw": [100.0, 200.0, 150.0],
        "spot_price_eur_per_mwh": [-10.0, 80.0, 40.0],
        "cable": {
            "technology": "hvdc_vsc",
            "dc_voltage_kv": 640.0,
            "cable_length_km": 120.0,
            "rated_current_a": 1_000.0,
            "resistance_ohm_per_km": 0.015,
        },
        "electrolyser": {"max_power_mw": 80.0, "h2_price_eur_per_kg": 5.0},
        "bess": {
            "capacity_mwh": 100.0,
            "max_charge_mw": 50.0,
            "max_discharge_mw": 50.0,
        },
    }
    disp_snap = copy.deepcopy(disp_in)
    optimize_offshore_hybrid_dispatch(disp_in)
    assert disp_in == disp_snap

    buf_in: dict[str, Any] = {
        "h2_inflow_kg": [100.0, 200.0, 50.0],
        "h2_offtake_price_eur_per_kg": [3.0, 6.0, 4.0],
        "capacity_kg": 500.0,
        "max_injection_kg_per_h": 200.0,
        "max_withdrawal_kg_per_h": 200.0,
    }
    buf_snap = copy.deepcopy(buf_in)
    optimize_h2_buffer_dispatch(buf_in)
    assert buf_in == buf_snap

    park_in: dict[str, Any] = {
        "generation": gen_in,
        "cable": {
            "technology": "hvac",
            "voltage_kv": 220.0,
            "cable_length_km": 50.0,
            "rated_current_a": 1_000.0,
            "resistance_ohm_per_km": 0.025,
        },
        "spot_price_eur_per_mwh": [-10.0, 75.0, 50.0],
        "electrolyser": {"max_power_mw": 80.0},
        "bess": {
            "capacity_mwh": 100.0,
            "max_charge_mw": 40.0,
            "max_discharge_mw": 40.0,
        },
        "h2_buffer": {
            "capacity_kg": 1_000.0,
            "max_injection_kg_per_h": 200.0,
            "max_withdrawal_kg_per_h": 200.0,
        },
        "economics": {"discount_rate": 0.06, "project_lifetime_years": 20},
    }
    park_snap = copy.deepcopy(park_in)
    evaluate_offshore_hybrid_park(park_in)
    assert park_in == park_snap


@pytest.mark.parametrize(
    ("bad_params", "match"),
    [
        ("not-a-dict", "mapping"),
        ({"wind_speed_m_s": [], "wind_rated_mw": 100.0}, "non-empty"),
        ({"wind_speed_m_s": [math.nan], "wind_rated_mw": 100.0}, "finite"),
        ({"wind_speed_m_s": [math.inf], "wind_rated_mw": 100.0}, "finite"),
        ({"wind_speed_m_s": [True], "wind_rated_mw": 100.0}, "finite real"),
        ({"wind_speed_m_s": [-1.0], "wind_rated_mw": 100.0}, ">="),
        ({"wind_speed_m_s": [5.0], "wind_rated_mw": True}, "finite real"),
        ({"wind_speed_m_s": [5.0], "wind_rated_mw": 100.0, "dt_hours": 0.0}, "> 0.0"),
        ({"wind_speed_m_s": [5.0], "wind_rated_mw": 100.0, "dt_hours": True}, "bool"),
        (
            {
                "wind_speed_m_s": [5.0],
                "wind_rated_mw": 100.0,
                "wind_cut_in_m_s": 12.0,
                "wind_rated_m_s": 12.0,
            },
            ">",
        ),
        (
            {"wind_speed_m_s": [5.0], "wind_rated_mw": 100.0, "wind_cut_out_m_s": 10.0},
            ">",
        ),
        (
            {
                "wind_speed_m_s": [5.0],
                "wind_rated_mw": 100.0,
                "wind_wake_loss_fraction": 1.0,
            },
            "< 1.0",
        ),
        (
            {
                "wind_speed_m_s": [5.0],
                "wind_rated_mw": 100.0,
                "fpv_temp_coeff_per_c": 0.01,
            },
            "<= 0.0",
        ),
        (
            {
                "wind_speed_m_s": [5.0, 6.0],
                "wind_rated_mw": 100.0,
                "irradiance_w_m2": [100.0],
            },
            "length",
        ),
    ],
)
def test_generation_input_validation_errors(bad_params: Any, match: str) -> None:
    """Reject bool, NaN, ±Inf, empty, mismatched, and out-of-range generation inputs."""
    with pytest.raises(ValueError, match=match):
        compute_offshore_hybrid_generation(bad_params)


@pytest.mark.parametrize(
    ("bad_params", "match"),
    [
        (
            {
                "technology": "superconductor",
                "cable_length_km": 10.0,
                "rated_current_a": 100.0,
                "resistance_ohm_per_km": 0.01,
            },
            "technology",
        ),
        (
            {
                "technology": "hvac",
                "voltage_kv": 220.0,
                "cable_length_km": 0.0,
                "rated_current_a": 100.0,
                "resistance_ohm_per_km": 0.01,
            },
            "> 0.0",
        ),
        (
            {
                "technology": "hvac",
                "voltage_kv": 220.0,
                "cable_length_km": 10.0,
                "n_circuits": True,
                "rated_current_a": 100.0,
                "resistance_ohm_per_km": 0.01,
            },
            "integer",
        ),
        (
            {
                "technology": "hvac",
                "voltage_kv": 220.0,
                "cable_length_km": 10.0,
                "rated_current_a": 100.0,
                "resistance_ohm_per_km": 0.01,
                "export_pwl_segments": 0,
            },
            ">= 1",
        ),
        (
            {
                "technology": "hvac",
                "voltage_kv": 220.0,
                "cable_length_km": 10.0,
                "rated_current_a": 100.0,
                "resistance_ohm_per_km": 0.01,
                "seabed_temp_c": [],
            },
            "non-empty",
        ),
        (
            {
                "technology": "hvac",
                "voltage_kv": 220.0,
                "cable_length_km": 10.0,
                "rated_current_a": 100.0,
                "resistance_ohm_per_km": 0.01,
                "seabed_temp_c": 95.0,
            },
            "<= 90.0",
        ),
        (
            {
                "technology": "hvdc_vsc",
                "dc_voltage_kv": 640.0,
                "cable_length_km": 100.0,
                "rated_current_a": 1_000.0,
                "resistance_ohm_per_km": 0.01,
                "n_converter_stations": 5,
                "converter_linear_loss_fraction": 0.25,
            },
            "< 1.0",
        ),
        (
            {
                "technology": "hvac",
                "voltage_kv": 220.0,
                "cable_length_km": 10.0,
                "rated_current_a": 100.0,
                "resistance_ohm_per_km": 0.01,
                "n_steps": 0,
            },
            ">= 1",
        ),
    ],
)
def test_cable_input_validation_errors(bad_params: dict[str, Any], match: str) -> None:
    """Reject invalid cable technology, bool ints, bad bounds, and unphysical converter losses."""
    with pytest.raises(ValueError, match=match):
        evaluate_subsea_export_cable(bad_params)


def test_dispatch_and_infeasibility_validation_errors() -> None:
    """Verify strict validation and infeasible intermediate/terminal storage detection."""
    valid_cable = {
        "technology": "hvdc_vsc",
        "dc_voltage_kv": 640.0,
        "cable_length_km": 100.0,
        "rated_current_a": 1_000.0,
        "resistance_ohm_per_km": 0.015,
    }

    # Non-bool include_cable_no_load_cost rejected
    with pytest.raises(ValueError, match="bool"):
        optimize_offshore_hybrid_dispatch(
            {
                "generation_mw": [100.0],
                "spot_price_eur_per_mwh": [50.0],
                "cable": valid_cable,
                "include_cable_no_load_cost": 1,
            }
        )

    # Invalid electrolyser location rejected
    with pytest.raises(ValueError, match="electrolyser.location"):
        optimize_offshore_hybrid_dispatch(
            {
                "generation_mw": [100.0],
                "spot_price_eur_per_mwh": [50.0],
                "cable": valid_cable,
                "electrolyser": {"location": "subsea"},
            }
        )

    # Infeasible terminal SoC (impossible to reach 90 MWh from 0 MWh with 10 MW charge over 2h)
    with pytest.raises(ValueError, match="Infeasible terminal"):
        optimize_offshore_hybrid_dispatch(
            {
                "generation_mw": [100.0, 100.0],
                "spot_price_eur_per_mwh": [50.0, 50.0],
                "cable": valid_cable,
                "bess": {
                    "capacity_mwh": 100.0,
                    "initial_soc_mwh": 0.0,
                    "terminal_min_soc_mwh": 90.0,
                    "terminal_max_soc_mwh": 100.0,
                    "max_charge_mw": 10.0,
                    "max_discharge_mw": 10.0,
                },
            }
        )

    # Infeasible intermediate step (self-discharge drops below min_soc with 0 generation)
    with pytest.raises(ValueError, match="Infeasible storage"):
        optimize_offshore_hybrid_dispatch(
            {
                "generation_mw": [0.0, 0.0],
                "spot_price_eur_per_mwh": [50.0, 50.0],
                "cable": valid_cable,
                "bess": {
                    "capacity_mwh": 100.0,
                    "min_soc_mwh": 50.0,
                    "max_soc_mwh": 100.0,
                    "initial_soc_mwh": 50.0,
                    "max_charge_mw": 50.0,
                    "max_discharge_mw": 50.0,
                    "retention_per_hour": 0.8,
                },
            }
        )

    # H2 buffer validation: missing price rejected
    with pytest.raises(ValueError, match="required"):
        optimize_h2_buffer_dispatch({"h2_inflow_kg": [10.0]})

    # Park validation: invalid discount rate >= 1 rejected
    with pytest.raises(ValueError, match="< 1.0"):
        evaluate_offshore_hybrid_park(
            {
                "generation": {"wind_speed_m_s": [8.0], "wind_rated_mw": 100.0},
                "cable": valid_cable,
                "spot_price_eur_per_mwh": [50.0],
                "economics": {"discount_rate": 1.0},
            }
        )


class TestRound17OffshoreHybridRegressions:
    """Regressions for Round 17 deep PR review findings on PR #311."""

    def test_fpv_availability_applied_after_ac_clipping(self) -> None:
        out = compute_offshore_hybrid_generation(
            {
                "wind_speed_m_s": [0.0, 0.0],
                "wind_rated_mw": 0.0,
                "irradiance_w_m2": [1200.0, 1200.0],
                "fpv_dc_capacity_mw": 200.0,
                "fpv_ac_capacity_mw": 100.0,
                "fpv_availability": 0.50,
            }
        )
        # Even with 2x DC/AC clipping, 50% availability caps AC output at 50 MW
        assert max(out["fpv_power_mw"]) <= 50.0 + 1e-9

    def test_unbuffered_direct_sale_respects_cap_shortfall_and_negative_prices(
        self,
    ) -> None:
        out = optimize_h2_buffer_dispatch(
            {
                "h2_inflow_kg": [100.0, 0.0],
                "h2_offtake_price_eur_per_kg": [-2.0, 5.0],
                "h2_offtake_demand_kg": [0.0, 50.0],
                "shortfall_penalty_eur_per_kg": 10.0,
                "max_offtake_kg_per_h": 60.0,
                "capacity_kg": 100.0,
                "initial_inventory_kg": 0.0,
                "terminal_min_inventory_kg": 0.0,
                "max_injection_kg_per_h": 100.0,
                "max_withdrawal_kg_per_h": 100.0,
            }
        )
        # Unbuffered: step 0 vents at negative price (0 EUR), step 1 incurs 50*10=500 penalty
        assert out["direct_unbuffered_sale_revenue_eur"] == pytest.approx(-500.0)
        assert out["buffer_uplift_eur"] >= 0.0

    def test_onshore_and_congested_offshore_lcoh_opp_cost_and_explicit_none_dt(
        self,
    ) -> None:
        small_cable = {
            "technology": "hvac",
            "voltage_kv": 110.0,
            "cable_length_km": 20.0,
            "rated_current_a": 500.0,
            "resistance_ohm_per_km": 0.025,
        }
        base_cfg: dict[str, Any] = {
            "dt_hours": None,
            "generation": {
                "wind_speed_m_s": [15.0, 15.0],
                "wind_rated_mw": 300.0,
                "dt_hours": 0.5,
            },
            "spot_price_eur_per_mwh": [100.0, 100.0],
            "cable": small_cable,
            "electrolyser": {
                "max_power_mw": 100.0,
                "location": "offshore",
                "h2_price_eur_per_kg": 6.0,
            },
        }
        offshore_out = evaluate_offshore_hybrid_park(base_cfg)
        assert offshore_out["economics"]["total_hours"] == pytest.approx(1.0)
        # Cable is fully congested (~95 MW) while wind makes ~260 MW, so offshore
        # EL runs on otherwise-curtailed excess -> 0 opportunity cost!
        assert offshore_out["economics"]["lcoh_electricity_opportunity_eur_per_kg"] == (
            pytest.approx(0.0, abs=1e-9)
        )

        # Onshore EL uses delivered energy: opportunity cost is full spot price
        # (no double cable efficiency discount).
        onshore_cfg = {
            **base_cfg,
            "electrolyser": {
                "max_power_mw": 50.0,
                "location": "onshore",
                "h2_price_eur_per_kg": 10.0,
                "sec_nominal_kwh_per_kg": 50.0,
            },
        }
        onshore_out = evaluate_offshore_hybrid_park(onshore_cfg)
        # 50 kWh/kg * 0.10 EUR/kWh = 5.0 EUR/kg opportunity cost
        assert onshore_out["economics"]["lcoh_electricity_opportunity_eur_per_kg"] == (
            pytest.approx(5.0, rel=1e-3)
        )

    def test_zero_delivered_h2_returns_none_lcoh_and_zero_h2_co2(self) -> None:
        valid_cable = {
            "technology": "hvac",
            "voltage_kv": 220.0,
            "cable_length_km": 20.0,
            "rated_current_a": 1_000.0,
            "resistance_ohm_per_km": 0.025,
        }
        out = evaluate_offshore_hybrid_park(
            {
                "generation": {"wind_speed_m_s": [12.0, 12.0], "wind_rated_mw": 100.0},
                "spot_price_eur_per_mwh": [10.0, 10.0],
                "cable": valid_cable,
                "electrolyser": {
                    "max_power_mw": 50.0,
                    "location": "offshore",
                    "h2_price_eur_per_kg": 6.0,
                },
                "h2_buffer": {
                    "h2_offtake_price_eur_per_kg": [-1.0, -1.0],
                    "capacity_kg": 1000.0,
                    "initial_inventory_kg": 0.0,
                    "terminal_min_inventory_kg": 0.0,
                },
            }
        )
        assert out["h2_buffer_dispatch"]["total_offtake_sold_kg"] == pytest.approx(0.0)
        assert out["economics"]["lcoh_direct_eur_per_kg"] is None
        assert out["economics"]["lcoh_total_eur_per_kg"] is None
        assert out["economics"]["hybrid_avoided_co2_h2_tco2e"] == pytest.approx(0.0)
