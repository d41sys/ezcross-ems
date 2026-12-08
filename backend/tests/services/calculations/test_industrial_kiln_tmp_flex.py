"""Comprehensive verification suite for industrial drying/kiln & paper-mill TMP flexibility."""

from __future__ import annotations

import ast
import copy
import inspect
import math
import random
import sys
from typing import Any

import numpy as np
import pytest
from scipy.integrate import solve_ivp  # type: ignore[import-untyped]
from scipy.optimize import linprog  # type: ignore[import-untyped]

from app.services.calculations import industrial_kiln_tmp_flex as mod
from app.services.calculations.industrial_kiln_tmp_flex import (
    optimize_drying_kiln,
    optimize_industrial_plant_portfolio,
    optimize_tmp_pulp_chest,
    required_kiln_thermal_energy_mwh,
    simulate_kiln_moisture_kinetics,
)


# ---------------------------------------------------------------------------
# Dense HiGHS LP Reference Solvers (Ground-Truth Oracles)
# ---------------------------------------------------------------------------
def _solve_tmp_highs_lp(params: dict[str, Any]) -> float:
    """Solve TMP refiner + pulp-chest problem with dense scipy HiGHS LP."""
    prices = [float(v) for v in params["electricity_prices_eur_per_mwh"]]
    t_len = len(prices)
    dt_h = float(params.get("dt_h", 1.0))
    e_spec = float(params.get("specific_energy_mwh_per_adt", 2.1))
    standby = float(params.get("standby_power_mw", 0.0))

    raw_draw = params.get("pulp_draw_adt_per_h", 0.0)
    draw_rate = (
        [float(raw_draw)] * t_len
        if isinstance(raw_draw, (int, float))
        else [float(v) for v in raw_draw]
    )
    draw_adt = [r * dt_h for r in draw_rate]

    raw_pmin = params.get("min_refiner_load_mw", 0.0)
    pmin = (
        [float(raw_pmin)] * t_len
        if isinstance(raw_pmin, (int, float))
        else [float(v) for v in raw_pmin]
    )
    raw_pmax = params.get("max_refiner_load_mw", 20.0)
    pmax = (
        [float(raw_pmax)] * t_len
        if isinstance(raw_pmax, (int, float))
        else [float(v) for v in raw_pmax]
    )

    s_min = float(params.get("chest_min_adt", 0.0))
    s_max = float(params.get("chest_max_adt", 100.0))
    s_init = float(params.get("chest_initial_adt", 50.0))
    if params.get("chest_terminal_target_adt") is not None:
        s_tmin = float(params["chest_terminal_target_adt"])
        s_tmax = s_tmin
    else:
        s_tmin = max(s_min, float(params.get("chest_terminal_min_adt", s_min)))
        s_tmax = min(s_max, float(params.get("chest_terminal_max_adt", s_max)))

    if params.get("retention_alpha") is not None:
        alpha = float(params["retention_alpha"])
    else:
        alpha = math.exp(-float(params.get("decay_rate_per_h", 0.0)) * dt_h)
    alpha_eff = 0.0 if alpha < 1e-300 else alpha

    steam_ratio = float(params.get("steam_recovery_mwh_th_per_mwh_e", 0.0))
    raw_sv = params.get("steam_value_eur_per_mwh_th", 0.0)
    steam_val = (
        [float(raw_sv)] * t_len
        if isinstance(raw_sv, (int, float))
        else [float(v) for v in raw_sv]
    )

    # Scale S_k = u_k / gamma when 0 < alpha < 1e-6 so -alpha/gamma stays above HiGHS small_matrix_value (1e-9)
    gamma = 1e-4 if (1e-13 <= alpha_eff <= 1e-8) else 1.0

    # Variables: [Q_0..Q_{T-1}, u_1..u_T] where u_k = gamma * S_k -> 2*T variables
    n_vars = 2 * t_len
    c = np.zeros(n_vars, dtype=np.float64)
    bounds: list[tuple[float, float]] = []
    for t in range(t_len):
        c[t] = e_spec * (prices[t] - steam_ratio * steam_val[t])
        q_lo = ((pmin[t] - standby) * dt_h) / e_spec
        q_hi = ((pmax[t] - standby) * dt_h) / e_spec
        bounds.append((q_lo, q_hi))
    for t in range(1, t_len + 1):
        if t == t_len:
            bounds.append((s_tmin * gamma, s_tmax * gamma))
        else:
            bounds.append((s_min * gamma, s_max * gamma))

    a_eq = np.zeros((t_len, n_vars), dtype=np.float64)
    b_eq = np.zeros(t_len, dtype=np.float64)
    for t in range(t_len):
        # (1/gamma)*u_{t+1} - (alpha/gamma)*u_t - Q_t = -D_t
        a_eq[t, t_len + t] = 1.0 / gamma
        a_eq[t, t] = -1.0
        if t == 0:
            b_eq[t] = alpha_eff * s_init - draw_adt[t]
        else:
            a_eq[t, t_len + t - 1] = -alpha_eff / gamma
            b_eq[t] = -draw_adt[t]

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
    assert res.success, f"HiGHS LP failed: {res.message}"
    fixed_standby_cost = math.fsum(prices[t] * standby * dt_h for t in range(t_len))
    return float(res.fun) + fixed_standby_cost


def _solve_kiln_highs_lp(params: dict[str, Any]) -> float:
    """Solve standalone hybrid drying kiln LP with dense scipy HiGHS LP."""
    prices = [float(v) for v in params["electricity_prices_eur_per_mwh"]]
    t_len = len(prices)
    dt_h = float(params.get("dt_h", 1.0))
    raw_gas = params["gas_prices_eur_per_mwh"]
    gas_prices = (
        [float(raw_gas)] * t_len
        if isinstance(raw_gas, (int, float))
        else [float(v) for v in raw_gas]
    )

    e_req = required_kiln_thermal_energy_mwh(
        dry_mass_tonnes=float(params.get("dry_mass_tonnes", 10.0)),
        initial_moisture=float(params.get("initial_moisture", 0.60)),
        critical_moisture=float(params.get("critical_moisture", 0.25)),
        equilibrium_moisture=float(params.get("equilibrium_moisture", 0.05)),
        target_final_moisture=float(params.get("target_final_moisture", 0.10)),
        page_exponent_n=float(params.get("page_exponent_n", 1.0)),
        latent_heat_mwh_per_tonne=float(params.get("latent_heat_mwh_per_tonne", 0.627)),
        evaporation_efficiency=float(params.get("evaporation_efficiency", 1.0)),
    )
    e_hi: float | None = None
    if params.get("min_final_moisture") is not None:
        e_hi = required_kiln_thermal_energy_mwh(
            dry_mass_tonnes=float(params.get("dry_mass_tonnes", 10.0)),
            initial_moisture=float(params.get("initial_moisture", 0.60)),
            critical_moisture=float(params.get("critical_moisture", 0.25)),
            equilibrium_moisture=float(params.get("equilibrium_moisture", 0.05)),
            target_final_moisture=float(params["min_final_moisture"]),
            page_exponent_n=float(params.get("page_exponent_n", 1.0)),
            latent_heat_mwh_per_tonne=float(
                params.get("latent_heat_mwh_per_tonne", 0.627)
            ),
            evaporation_efficiency=float(params.get("evaporation_efficiency", 1.0)),
        )

    def _series(val: Any, default: float) -> list[float]:
        v = default if val is None else val
        return (
            [float(v)] * t_len if isinstance(v, (int, float)) else [float(x) for x in v]
        )

    e_max = _series(params.get("electric_max_thermal_mw"), 5.0)
    e_cop = _series(params.get("electric_cop"), 1.0)
    g_max = _series(params.get("gas_max_thermal_mw"), 5.0)
    gas_eff = float(params.get("gas_efficiency", 0.88))
    k_min = _series(params.get("kiln_min_thermal_mw"), 0.0)
    k_cap = (
        None
        if params.get("kiln_max_thermal_mw") is None
        else _series(params.get("kiln_max_thermal_mw"), 0.0)
    )
    amb = _series(params.get("ambient_temp_c"), 20.0)
    max_t = float(params.get("max_product_temp_c", 140.0))
    r_th = float(params.get("thermal_resistance_c_per_mw", 20.0))

    # Variables: [q_e_0..q_e_{T-1}, q_g_0..q_g_{T-1}] in MW_th
    n_vars = 2 * t_len
    c = np.zeros(n_vars, dtype=np.float64)
    bounds: list[tuple[float, float]] = []
    for t in range(t_len):
        c[t] = (prices[t] / e_cop[t]) * dt_h
        c[t_len + t] = (gas_prices[t] / gas_eff) * dt_h
        bounds.append((0.0, e_max[t]))
    for t in range(t_len):
        bounds.append((0.0, g_max[t]))

    a_ub_rows: list[np.ndarray] = []
    b_ub_vals: list[float] = []

    # Per-step min/max thermal power (including temperature safety cap)
    for t in range(t_len):
        temp_cap = (max_t - amb[t]) / r_th
        step_cap = temp_cap if k_cap is None else min(temp_cap, k_cap[t])
        row_hi = np.zeros(n_vars, dtype=np.float64)
        row_hi[t] = 1.0
        row_hi[t_len + t] = 1.0
        a_ub_rows.append(row_hi)
        b_ub_vals.append(step_cap)

        row_lo = np.zeros(n_vars, dtype=np.float64)
        row_lo[t] = -1.0
        row_lo[t_len + t] = -1.0
        a_ub_rows.append(row_lo)
        b_ub_vals.append(-k_min[t])

    # Total thermal energy >= e_req
    row_req = np.full(n_vars, -dt_h, dtype=np.float64)
    a_ub_rows.append(row_req)
    b_ub_vals.append(-e_req)

    if e_hi is not None:
        row_max_e = np.full(n_vars, dt_h, dtype=np.float64)
        a_ub_rows.append(row_max_e)
        b_ub_vals.append(e_hi)

    res = linprog(
        c,
        A_ub=np.vstack(a_ub_rows),
        b_ub=np.array(b_ub_vals, dtype=np.float64),
        bounds=bounds,
        method="highs",
    )
    assert res.success, f"Kiln HiGHS LP failed: {res.message}"
    return float(res.fun)


def _solve_portfolio_highs_lp(params: dict[str, Any]) -> float:
    """Solve coupled TMP + Kiln + Shared Feeder Cap LP with dense scipy HiGHS LP."""
    tmp_p = dict(params["tmp"])
    kiln_p = dict(params["kiln"])
    for k in (
        "electricity_prices_eur_per_mwh",
        "dt_h",
        "steam_value_eur_per_mwh_th",
    ):
        if k not in tmp_p and k in params:
            tmp_p[k] = params[k]
    for k in ("electricity_prices_eur_per_mwh", "gas_prices_eur_per_mwh", "dt_h"):
        if k not in kiln_p and k in params:
            kiln_p[k] = params[k]

    prices = [float(v) for v in tmp_p["electricity_prices_eur_per_mwh"]]
    t_len = len(prices)
    dt_h = float(tmp_p.get("dt_h", 1.0))

    def _series(val: Any, default: float) -> list[float]:
        v = default if val is None else val
        return (
            [float(v)] * t_len if isinstance(v, (int, float)) else [float(x) for x in v]
        )

    # TMP params
    e_spec = float(tmp_p.get("specific_energy_mwh_per_adt", 2.1))
    standby = float(tmp_p.get("standby_power_mw", 0.0))
    draw_adt = [r * dt_h for r in _series(tmp_p.get("pulp_draw_adt_per_h"), 0.0)]
    pmin = _series(tmp_p.get("min_refiner_load_mw"), 0.0)
    pmax = _series(tmp_p.get("max_refiner_load_mw"), 20.0)
    s_min = float(tmp_p.get("chest_min_adt", 0.0))
    s_max = float(tmp_p.get("chest_max_adt", 100.0))
    s_init = float(tmp_p.get("chest_initial_adt", 50.0))
    if tmp_p.get("chest_terminal_target_adt") is not None:
        s_tmin = float(tmp_p["chest_terminal_target_adt"])
        s_tmax = s_tmin
    else:
        s_tmin = max(s_min, float(tmp_p.get("chest_terminal_min_adt", s_min)))
        s_tmax = min(s_max, float(tmp_p.get("chest_terminal_max_adt", s_max)))
    alpha = (
        float(tmp_p["retention_alpha"])
        if tmp_p.get("retention_alpha") is not None
        else math.exp(-float(tmp_p.get("decay_rate_per_h", 0.0)) * dt_h)
    )
    alpha_eff = 0.0 if alpha < 1e-300 else alpha
    steam_ratio = float(tmp_p.get("steam_recovery_mwh_th_per_mwh_e", 0.0))
    steam_val = _series(tmp_p.get("steam_value_eur_per_mwh_th"), 0.0)

    # Kiln params
    gas_prices = _series(kiln_p["gas_prices_eur_per_mwh"], 0.0)
    e_req = required_kiln_thermal_energy_mwh(
        dry_mass_tonnes=float(kiln_p.get("dry_mass_tonnes", 10.0)),
        initial_moisture=float(kiln_p.get("initial_moisture", 0.60)),
        critical_moisture=float(kiln_p.get("critical_moisture", 0.25)),
        equilibrium_moisture=float(kiln_p.get("equilibrium_moisture", 0.05)),
        target_final_moisture=float(kiln_p.get("target_final_moisture", 0.10)),
        page_exponent_n=float(kiln_p.get("page_exponent_n", 1.0)),
        latent_heat_mwh_per_tonne=float(kiln_p.get("latent_heat_mwh_per_tonne", 0.627)),
        evaporation_efficiency=float(kiln_p.get("evaporation_efficiency", 1.0)),
    )
    e_hi: float | None = None
    if kiln_p.get("min_final_moisture") is not None:
        e_hi = required_kiln_thermal_energy_mwh(
            dry_mass_tonnes=float(kiln_p.get("dry_mass_tonnes", 10.0)),
            initial_moisture=float(kiln_p.get("initial_moisture", 0.60)),
            critical_moisture=float(kiln_p.get("critical_moisture", 0.25)),
            equilibrium_moisture=float(kiln_p.get("equilibrium_moisture", 0.05)),
            target_final_moisture=float(kiln_p["min_final_moisture"]),
            page_exponent_n=float(kiln_p.get("page_exponent_n", 1.0)),
            latent_heat_mwh_per_tonne=float(
                kiln_p.get("latent_heat_mwh_per_tonne", 0.627)
            ),
            evaporation_efficiency=float(kiln_p.get("evaporation_efficiency", 1.0)),
        )
    e_max = _series(kiln_p.get("electric_max_thermal_mw"), 5.0)
    e_cop = _series(kiln_p.get("electric_cop"), 1.0)
    g_max = _series(kiln_p.get("gas_max_thermal_mw"), 5.0)
    gas_eff = float(kiln_p.get("gas_efficiency", 0.88))
    k_min = _series(kiln_p.get("kiln_min_thermal_mw"), 0.0)
    k_cap = (
        None
        if kiln_p.get("kiln_max_thermal_mw") is None
        else _series(kiln_p.get("kiln_max_thermal_mw"), 0.0)
    )
    amb = _series(kiln_p.get("ambient_temp_c"), 20.0)
    max_t = float(kiln_p.get("max_product_temp_c", 140.0))
    r_th = float(kiln_p.get("thermal_resistance_c_per_mw", 20.0))

    feeder_cap = (
        None
        if params.get("feeder_cap_mw") is None
        else _series(params["feeder_cap_mw"], 0.0)
    )

    gamma = 1e-4 if (1e-13 <= alpha_eff <= 1e-8) else 1.0

    # Variables: [Q_tmp (T), u_tmp (T) where u=gamma*S, q_e_mw (T), q_g_mw (T)] -> 4*T
    n_vars = 4 * t_len
    c = np.zeros(n_vars, dtype=np.float64)
    bounds: list[tuple[float, float]] = []
    for t in range(t_len):
        c[t] = e_spec * (prices[t] - steam_ratio * steam_val[t])
        q_lo = ((pmin[t] - standby) * dt_h) / e_spec
        q_hi = ((pmax[t] - standby) * dt_h) / e_spec
        bounds.append((q_lo, q_hi))
    for t in range(1, t_len + 1):
        lo_s, hi_s = (s_tmin, s_tmax) if t == t_len else (s_min, s_max)
        bounds.append((lo_s * gamma, hi_s * gamma))
    for t in range(t_len):
        c[2 * t_len + t] = (prices[t] / e_cop[t]) * dt_h
        bounds.append((0.0, e_max[t]))
    for t in range(t_len):
        c[3 * t_len + t] = (gas_prices[t] / gas_eff) * dt_h
        bounds.append((0.0, g_max[t]))

    a_eq = np.zeros((t_len, n_vars), dtype=np.float64)
    b_eq = np.zeros(t_len, dtype=np.float64)
    for t in range(t_len):
        a_eq[t, t_len + t] = 1.0 / gamma
        a_eq[t, t] = -1.0
        if t == 0:
            b_eq[t] = alpha_eff * s_init - draw_adt[t]
        else:
            a_eq[t, t_len + t - 1] = -alpha_eff / gamma
            b_eq[t] = -draw_adt[t]

    a_ub_rows: list[np.ndarray] = []
    b_ub_vals: list[float] = []
    for t in range(t_len):
        temp_cap = (max_t - amb[t]) / r_th
        step_cap = temp_cap if k_cap is None else min(temp_cap, k_cap[t])

        r_hi = np.zeros(n_vars, dtype=np.float64)
        r_hi[2 * t_len + t] = 1.0
        r_hi[3 * t_len + t] = 1.0
        a_ub_rows.append(r_hi)
        b_ub_vals.append(step_cap)

        r_lo = np.zeros(n_vars, dtype=np.float64)
        r_lo[2 * t_len + t] = -1.0
        r_lo[3 * t_len + t] = -1.0
        a_ub_rows.append(r_lo)
        b_ub_vals.append(-k_min[t])

        if feeder_cap is not None:
            r_feed = np.zeros(n_vars, dtype=np.float64)
            r_feed[t] = e_spec / dt_h
            r_feed[2 * t_len + t] = 1.0 / e_cop[t]
            a_ub_rows.append(r_feed)
            b_ub_vals.append(feeder_cap[t] - standby)

    r_req = np.zeros(n_vars, dtype=np.float64)
    r_req[2 * t_len :] = -dt_h
    a_ub_rows.append(r_req)
    b_ub_vals.append(-e_req)

    if e_hi is not None:
        r_max_e = np.zeros(n_vars, dtype=np.float64)
        r_max_e[2 * t_len :] = dt_h
        a_ub_rows.append(r_max_e)
        b_ub_vals.append(e_hi)

    c_scale = float(np.max(np.abs(c))) if c.size > 0 else 1.0
    obj_scale = (1.0 / c_scale) if 0.0 < c_scale < 1e-6 else 1.0
    res = linprog(
        c * obj_scale,
        A_ub=np.vstack(a_ub_rows),
        b_ub=np.array(b_ub_vals, dtype=np.float64),
        A_eq=a_eq,
        b_eq=b_eq,
        bounds=bounds,
        method="highs",
        options={
            "primal_feasibility_tolerance": 1e-10,
            "dual_feasibility_tolerance": 1e-10,
        },
    )
    assert res.success, f"Portfolio HiGHS LP failed: {res.message}"
    fixed_standby = math.fsum(prices[t] * standby * dt_h for t in range(t_len))
    return float(res.fun) / obj_scale + fixed_standby


# ---------------------------------------------------------------------------
# 1. Static AST Audit & Caller Immutability
# ---------------------------------------------------------------------------
def test_ast_stdlib_only_and_no_bare_sum() -> None:
    source = inspect.getsource(mod)
    tree = ast.parse(source)

    stdlib = sys.stdlib_module_names
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                assert root in stdlib, f"Non-stdlib import detected: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "Relative imports forbidden in pure stdlib module"
            assert node.module is not None
            root = node.module.split(".")[0]
            assert root in stdlib, f"Non-stdlib from-import detected: {node.module}"
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                assert node.func.id != "sum", "Bare sum() is forbidden; use math.fsum"


def test_caller_immutability_all_public_apis() -> None:
    tmp_in: dict[str, Any] = {
        "electricity_prices_eur_per_mwh": [80.0, 20.0, -10.0, 120.0, 50.0, 40.0],
        "pulp_draw_adt_per_h": [4.0, 4.0, 4.0, 4.0, 4.0, 4.0],
        "min_refiner_load_mw": 2.0,
        "max_refiner_load_mw": 18.0,
        "standby_power_mw": 1.0,
        "chest_min_adt": 5.0,
        "chest_max_adt": 40.0,
        "chest_initial_adt": 20.0,
        "retention_alpha": 0.98,
        "steam_recovery_mwh_th_per_mwh_e": 0.65,
        "steam_value_eur_per_mwh_th": 35.0,
    }
    tmp_snap = copy.deepcopy(tmp_in)
    optimize_tmp_pulp_chest(tmp_in)
    assert tmp_in == tmp_snap

    sim_in: dict[str, Any] = {
        "thermal_power_mw": [2.5, 3.0, 0.0, 2.0, 2.5, 1.5],
        "dt_h": 1.0,
        "dry_mass_tonnes": 12.0,
        "initial_moisture": 0.65,
        "critical_moisture": 0.25,
        "equilibrium_moisture": 0.04,
        "page_exponent_n": 1.15,
    }
    sim_snap = copy.deepcopy(sim_in)
    simulate_kiln_moisture_kinetics(sim_in)
    assert sim_in == sim_snap

    kiln_in: dict[str, Any] = {
        "electricity_prices_eur_per_mwh": [90.0, 15.0, -5.0, 110.0, 45.0, 30.0],
        "gas_prices_eur_per_mwh": 42.0,
        "dry_mass_tonnes": 10.0,
        "initial_moisture": 0.55,
        "critical_moisture": 0.22,
        "equilibrium_moisture": 0.04,
        "target_final_moisture": 0.09,
        "electric_max_thermal_mw": 4.0,
        "electric_cop": 2.4,
        "gas_max_thermal_mw": 4.0,
    }
    kiln_snap = copy.deepcopy(kiln_in)
    optimize_drying_kiln(kiln_in)
    assert kiln_in == kiln_snap

    port_in: dict[str, Any] = {
        "electricity_prices_eur_per_mwh": [90.0, 15.0, -5.0, 110.0, 45.0, 30.0],
        "gas_prices_eur_per_mwh": 42.0,
        "feeder_cap_mw": 14.0,
        "tmp": tmp_in,
        "kiln": kiln_in,
    }
    port_snap = copy.deepcopy(port_in)
    optimize_industrial_plant_portfolio(port_in)
    assert port_in == port_snap


# ---------------------------------------------------------------------------
# 2. Kiln Moisture ODE vs scipy DOP853 (< 1e-7 accuracy)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("x0", "xc", "xeq", "page_n", "dt_h", "power_profile"),
    [
        # Constant-rate -> Lewis falling-rate transition with idle gaps
        (0.65, 0.28, 0.05, 1.0, 1.0, [2.0, 1.5, 0.0, 3.0, 2.5, 1.0, 2.2, 1.8]),
        # Starts directly inside Lewis falling-rate (x0 <= xc)
        (0.22, 0.28, 0.04, 1.0, 0.5, [1.5, 2.0, 0.5, 3.0, 1.2, 2.8]),
        # Page thin-layer drying n = 1.25 across constant -> falling transition
        (0.60, 0.25, 0.05, 1.25, 1.0, [2.5, 2.0, 1.8, 3.2, 0.0, 2.4, 1.5]),
        # Page thin-layer drying n = 1.6 with 15-min MTU
        (0.50, 0.30, 0.03, 1.6, 0.25, [4.0, 3.0, 2.0, 0.0, 5.0, 3.5, 2.5, 4.5]),
        # Page thin-layer drying n = 0.85 (sub-exponential) integrated in u = theta_fall^n
        (0.55, 0.25, 0.05, 0.85, 1.0, [2.2, 2.8, 1.5, 2.0, 2.5, 1.8]),
    ],
)
def test_kiln_moisture_ode_vs_dop853(
    x0: float,
    xc: float,
    xeq: float,
    page_n: float,
    dt_h: float,
    power_profile: list[float],
) -> None:
    dry_mass = 12.0
    h_fg = 0.627
    eta = 0.92
    effort_per_mwh = eta / (dry_mass * h_fg)

    sim = simulate_kiln_moisture_kinetics(
        {
            "thermal_power_mw": power_profile,
            "dt_h": dt_h,
            "dry_mass_tonnes": dry_mass,
            "initial_moisture": x0,
            "critical_moisture": xc,
            "equilibrium_moisture": xeq,
            "page_exponent_n": page_n,
            "latent_heat_mwh_per_tonne": h_fg,
            "evaporation_efficiency": eta,
        }
    )

    span = xc - xeq
    x_cur = x0
    theta_fall = 0.0
    for step_idx, q_mw in enumerate(power_profile):
        rc = q_mw * effort_per_mwh
        if rc <= 0.0:
            assert abs(sim["moisture_profile"][step_idx + 1] - x_cur) < 1e-7
            continue

        # Handle exact crossing of xc inside step for DOP853 so RHS stays smooth on each piece
        rem_dt = dt_h
        if x_cur > xc:
            dt_to_xc = (x_cur - xc) / rc
            if dt_to_xc >= rem_dt:
                sol = solve_ivp(
                    lambda _t, y: [-rc],
                    (0.0, rem_dt),
                    [x_cur],
                    method="DOP853",
                    rtol=1e-12,
                    atol=1e-12,
                )
                assert sol.success
                x_cur = float(sol.y[0, -1])
                rem_dt = 0.0
            else:
                sol_c = solve_ivp(
                    lambda _t, y: [-rc],
                    (0.0, dt_to_xc),
                    [x_cur],
                    method="DOP853",
                    rtol=1e-12,
                    atol=1e-12,
                )
                assert sol_c.success
                x_cur = float(sol_c.y[0, -1])
                rem_dt -= dt_to_xc

        if rem_dt > 0.0:
            if page_n == 1.0:
                sol_f = solve_ivp(
                    lambda _t, y: [-rc * (y[0] - xeq) / span],
                    (0.0, rem_dt),
                    [x_cur],
                    method="DOP853",
                    rtol=1e-12,
                    atol=1e-12,
                )
                assert sol_f.success
                x_cur = float(sol_f.y[0, -1])
                theta_fall += rc * rem_dt
            elif page_n >= 1.0:
                sol_f = solve_ivp(
                    lambda _t, y: [
                        -(page_n / span)
                        * ((max(y[1], 0.0) / span) ** (page_n - 1.0))
                        * (y[0] - xeq)
                        * rc,
                        rc,
                    ],
                    (0.0, rem_dt),
                    [x_cur, theta_fall],
                    method="DOP853",
                    rtol=1e-12,
                    atol=1e-12,
                )
                assert sol_f.success
                x_cur = float(sol_f.y[0, -1])
                theta_fall = float(sol_f.y[1, -1])
            else:
                # For 0 < n < 1, integrate in smooth variable u = (theta_fall / span)**n:
                # dX/du = -(X - X_eq)
                u_start = (theta_fall / span) ** page_n
                theta_fall_end = theta_fall + rc * rem_dt
                u_end = (theta_fall_end / span) ** page_n
                sol_f = solve_ivp(
                    lambda _u, y: [-(y[0] - xeq)],
                    (u_start, u_end),
                    [x_cur],
                    method="DOP853",
                    rtol=1e-12,
                    atol=1e-12,
                )
                assert sol_f.success
                x_cur = float(sol_f.y[0, -1])
                theta_fall = theta_fall_end

        assert abs(sim["moisture_profile"][step_idx + 1] - x_cur) < 1e-7


def test_kiln_required_energy_equilibrium_and_critical_boundaries() -> None:
    # Exact round-trip near equilibrium boundary (X_target = X_eq + 1e-8)
    for target in (0.60, 0.40, 0.25, 0.12, 0.05 + 1e-8):
        for page_n in (0.8, 1.0, 1.35):
            e_req = required_kiln_thermal_energy_mwh(
                dry_mass_tonnes=10.0,
                initial_moisture=0.60,
                critical_moisture=0.25,
                equilibrium_moisture=0.05,
                target_final_moisture=target,
                page_exponent_n=page_n,
                latent_heat_mwh_per_tonne=0.627,
                evaporation_efficiency=0.95,
            )
            sim = simulate_kiln_moisture_kinetics(
                {
                    "thermal_power_mw": [e_req / 4.0] * 4,
                    "dt_h": 1.0,
                    "dry_mass_tonnes": 10.0,
                    "initial_moisture": 0.60,
                    "critical_moisture": 0.25,
                    "equilibrium_moisture": 0.05,
                    "page_exponent_n": page_n,
                    "latent_heat_mwh_per_tonne": 0.627,
                    "evaporation_efficiency": 0.95,
                }
            )
            assert abs(sim["final_moisture"] - target) < 1e-11

    # Huge thermal power must never overflow math.exp and asymptotically approaches X_eq
    sim_huge = simulate_kiln_moisture_kinetics(
        {
            "thermal_power_mw": [1e6, 1e6],
            "dry_mass_tonnes": 1.0,
            "initial_moisture": 0.5,
            "critical_moisture": 0.2,
            "equilibrium_moisture": 0.05,
            "page_exponent_n": 2.5,
        }
    )
    assert sim_huge["final_moisture"] == pytest.approx(0.05, abs=1e-12)


# ---------------------------------------------------------------------------
# 3. >= 100 Randomized Dense HiGHS LP Parity Checks (< 1e-9 EUR)
# ---------------------------------------------------------------------------
def _random_tmp_instance(
    rng: random.Random,
    *,
    t_len: int,
    alpha: float,
    terminal_mode: str,
    negative_prices: bool = True,
) -> dict[str, Any]:
    dt_h = rng.choice([0.25, 0.5, 1.0])
    e_spec = rng.uniform(1.6, 2.6)
    standby = rng.uniform(0.0, 2.5)
    pmin_base = standby + rng.uniform(0.0, 3.0)
    pmax_base = pmin_base + rng.uniform(6.0, 18.0)

    # Generate guaranteed-feasible draw profile within refiner productive capacity
    q_min_step = ((pmin_base - standby) * dt_h) / e_spec
    q_max_step = ((pmax_base - standby) * dt_h) / e_spec
    chest_min = rng.uniform(0.0, max(0.0, q_max_step * 0.4))
    chest_max = chest_min + rng.uniform(max(1.0, q_max_step * 1.5), 80.0)
    chest_init = rng.uniform(chest_min, chest_max)

    # Simulate a random feasible witness trajectory to guarantee feasibility even at alpha == 0
    s_cur = chest_init
    draw_rates: list[float] = []
    alpha_eff = 0.0 if alpha < 1e-300 else alpha
    for _ in range(t_len):
        s_lo_step = max(chest_min, alpha_eff * s_cur + q_min_step - q_max_step)
        s_hi_step = min(chest_max, alpha_eff * s_cur + q_max_step)
        s_next_target = rng.uniform(min(s_lo_step, s_hi_step), s_hi_step)
        q_lo_w = max(q_min_step, s_next_target - alpha_eff * s_cur)
        q_witness = rng.uniform(min(q_lo_w, q_max_step), q_max_step)
        d_adt = max(0.0, alpha_eff * s_cur + q_witness - s_next_target)
        s_cur = min(chest_max, max(chest_min, alpha_eff * s_cur + q_witness - d_adt))
        draw_rates.append(d_adt / dt_h)

    prices = [
        rng.uniform(-60.0 if negative_prices else 10.0, 180.0) for _ in range(t_len)
    ]
    params: dict[str, Any] = {
        "electricity_prices_eur_per_mwh": prices,
        "pulp_draw_adt_per_h": draw_rates,
        "dt_h": dt_h,
        "specific_energy_mwh_per_adt": e_spec,
        "min_refiner_load_mw": pmin_base,
        "max_refiner_load_mw": pmax_base,
        "standby_power_mw": standby,
        "chest_min_adt": chest_min,
        "chest_max_adt": chest_max,
        "chest_initial_adt": chest_init,
        "retention_alpha": alpha,
        "steam_recovery_mwh_th_per_mwh_e": rng.uniform(0.0, 0.75),
        "steam_value_eur_per_mwh_th": rng.uniform(0.0, 50.0),
    }
    if terminal_mode == "fixed":
        params["chest_terminal_target_adt"] = s_cur
    elif terminal_mode == "ranged":
        half = rng.uniform(0.5, 10.0)
        params["chest_terminal_min_adt"] = max(chest_min, s_cur - half)
        params["chest_terminal_max_adt"] = min(chest_max, s_cur + half)
    return params


def test_tmp_highs_lp_parity_65_randomized_and_extreme_alphas() -> None:
    rng = random.Random(20260349)
    alpha_schedule: list[float] = [
        0.0,
        0.0,
        1e-315,
        1e-315,
        1e-15,
        1e-15,
        1e-14,
        1e-12,
        1e-9,
        1e-6,
        1e-3,
        0.1,
        0.25,
        0.5,
        0.75,
        0.9,
        0.98,
        0.999,
        math.nextafter(1.0, 0.0),
        math.nextafter(1.0, 0.0),
        1.0,
        1.0,
    ]
    # Add 43 more random alphas across full spectrum (total 65 trials)
    for _ in range(43):
        pick = rng.random()
        if pick < 0.15:
            alpha_schedule.append(10.0 ** rng.uniform(-15.0, -6.0))
        elif pick < 0.75:
            alpha_schedule.append(rng.uniform(0.05, 0.999))
        else:
            alpha_schedule.append(1.0)

    modes = ("free", "ranged", "fixed")
    for idx, alpha in enumerate(alpha_schedule):
        t_len = rng.randint(6, 36)
        params = _random_tmp_instance(
            rng,
            t_len=t_len,
            alpha=alpha,
            terminal_mode=modes[idx % 3],
        )
        res = optimize_tmp_pulp_chest(params)
        lp_cost = _solve_tmp_highs_lp(params)
        err = abs(res["kpis"]["optimized_cost_eur"] - lp_cost)
        assert err < 1e-9, (
            f"TMP trial {idx} (T={t_len}, alpha={alpha!r}) LP mismatch: "
            f"dp={res['kpis']['optimized_cost_eur']:.12f} vs lp={lp_cost:.12f}, err={err:.3e}"
        )
        assert (
            res["kpis"]["optimized_cost_eur"]
            <= res["kpis"]["baseline_cost_eur"] + 1e-11
        )
        assert res["kpis"]["terminal_constraint_met"] is True


def test_tmp_highs_lp_parity_t400_heavy_decay() -> None:
    """T = 400 heavy decay where alpha**T < 1e-308 (underflows float64 if unscaled)."""
    rng = random.Random(349400)
    for alpha in (0.1, 0.05, 1e-12):
        assert alpha**400 == 0.0  # confirms float64 underflow of alpha**T
        params = _random_tmp_instance(
            rng,
            t_len=400,
            alpha=alpha,
            terminal_mode="ranged",
        )
        res = optimize_tmp_pulp_chest(params)
        lp_cost = _solve_tmp_highs_lp(params)
        err = abs(res["kpis"]["optimized_cost_eur"] - lp_cost)
        assert err < 1e-9, f"T=400 alpha={alpha} err={err:.3e}"
        assert (
            res["kpis"]["optimized_cost_eur"]
            <= res["kpis"]["baseline_cost_eur"] + 1e-11
        )


def test_kiln_highs_lp_parity_25_randomized() -> None:
    rng = random.Random(349002)
    for idx in range(25):
        t_len = rng.randint(6, 30)
        dt_h = rng.choice([0.5, 1.0])
        xeq = rng.uniform(0.02, 0.08)
        xc = xeq + rng.uniform(0.15, 0.30)
        x0 = xc + rng.uniform(0.15, 0.45)
        # Include near-equilibrium boundary on some trials
        if idx % 7 == 0:
            x_tgt = xeq + 1e-5
        else:
            x_tgt = rng.uniform(xeq + 0.02, x0 - 0.05)

        page_n = rng.choice([0.85, 1.0, 1.2])
        dry_mass = rng.uniform(4.0, 14.0)
        e_req = required_kiln_thermal_energy_mwh(
            dry_mass_tonnes=dry_mass,
            initial_moisture=x0,
            critical_moisture=xc,
            equilibrium_moisture=xeq,
            target_final_moisture=x_tgt,
            page_exponent_n=page_n,
        )
        avg_mw = e_req / (t_len * dt_h)
        e_max = max(1.0, avg_mw * rng.uniform(1.2, 2.2))
        g_max = max(1.0, avg_mw * rng.uniform(1.2, 2.2))
        r_th = 15.0
        amb = [rng.uniform(15.0, 30.0) for _ in range(t_len)]
        max_temp = max(amb) + r_th * max(avg_mw * 1.4, 2.0)

        k_min = avg_mw * rng.uniform(0.0, 0.3)
        min_final: float | None = None
        if idx % 3 == 0 and x_tgt > xeq + 0.03:
            min_final = rng.uniform(xeq + 0.005, x_tgt)
            # Ensure k_min doesn't force over-drying past min_final
            e_hi = required_kiln_thermal_energy_mwh(
                dry_mass_tonnes=dry_mass,
                initial_moisture=x0,
                critical_moisture=xc,
                equilibrium_moisture=xeq,
                target_final_moisture=min_final,
                page_exponent_n=page_n,
            )
            k_min = min(k_min, (e_hi / (t_len * dt_h)) * 0.5)

        params: dict[str, Any] = {
            "electricity_prices_eur_per_mwh": [
                rng.uniform(-40.0, 160.0) for _ in range(t_len)
            ],
            "gas_prices_eur_per_mwh": [rng.uniform(20.0, 80.0) for _ in range(t_len)],
            "dt_h": dt_h,
            "dry_mass_tonnes": dry_mass,
            "initial_moisture": x0,
            "critical_moisture": xc,
            "equilibrium_moisture": xeq,
            "target_final_moisture": x_tgt,
            "min_final_moisture": min_final,
            "page_exponent_n": page_n,
            "electric_max_thermal_mw": e_max,
            "electric_cop": [rng.uniform(0.9, 3.2) for _ in range(t_len)],
            "gas_max_thermal_mw": g_max,
            "gas_efficiency": rng.uniform(0.82, 0.94),
            "kiln_min_thermal_mw": k_min,
            "ambient_temp_c": amb,
            "max_product_temp_c": max_temp,
            "thermal_resistance_c_per_mw": r_th,
            "baseline_fuel_mode": "gas_first" if idx % 2 == 0 else "electric_first",
        }
        res = optimize_drying_kiln(params)
        lp_cost = _solve_kiln_highs_lp(params)
        err = abs(res["kpis"]["optimized_cost_eur"] - lp_cost)
        assert err < 1e-9, f"Kiln trial {idx} LP mismatch: err={err:.3e}"
        assert (
            res["kpis"]["optimized_cost_eur"]
            <= res["kpis"]["baseline_cost_eur"] + 1e-11
        )
        assert res["kpis"]["moisture_spec_met"] is True
        assert res["kpis"]["temp_safety_met"] is True


def test_coupled_portfolio_highs_lp_parity_35_randomized() -> None:
    """35 randomized coupled TMP + Kiln + Shared Feeder Cap trials vs HiGHS LP (< 1e-9 EUR)."""
    rng = random.Random(349003)
    alphas = [0.0, 1e-315, 1e-14, 0.3, 0.85, 0.98, math.nextafter(1.0, 0.0), 1.0]
    binding_count = 0

    for idx in range(35):
        t_len = rng.randint(6, 20)
        alpha = alphas[idx % len(alphas)]
        tmp_p = _random_tmp_instance(
            rng,
            t_len=t_len,
            alpha=alpha,
            terminal_mode=("free", "ranged", "fixed")[idx % 3],
            negative_prices=True,
        )
        dt_h = float(tmp_p["dt_h"])
        prices = list(tmp_p["electricity_prices_eur_per_mwh"])

        # Determine max TMP power in a feasible witness so feeder cap is tight but feasible
        tmp_solo = optimize_tmp_pulp_chest(tmp_p)
        tmp_peak = tmp_solo["optimized"]["peak_power_mw"]
        tmp_min_p = float(tmp_p["min_refiner_load_mw"])

        xeq = 0.05
        xc = 0.25
        x0 = 0.58
        x_tgt = 0.11
        dry_mass = rng.uniform(5.0, 10.0)
        e_req = required_kiln_thermal_energy_mwh(
            dry_mass_tonnes=dry_mass,
            initial_moisture=x0,
            critical_moisture=xc,
            equilibrium_moisture=xeq,
            target_final_moisture=x_tgt,
        )
        avg_mw = e_req / (t_len * dt_h)
        e_cop = rng.uniform(1.2, 3.0)
        e_max_th = avg_mw * rng.uniform(1.8, 3.0)
        g_max_th = avg_mw * rng.uniform(1.3, 2.2)

        # Choose feeder cap tightly below (tmp_peak + e_max_th/e_cop) so coupling binds!
        feeder_cap = max(
            tmp_peak + 0.15,
            tmp_min_p + (e_max_th / e_cop) * 0.65,
        )
        # Keep feeder cap below unconstrained combined peak when possible
        unconstrained_sum = tmp_peak + e_max_th / e_cop
        if feeder_cap >= unconstrained_sum:
            feeder_cap = tmp_peak + 0.35 * (e_max_th / e_cop)

        min_final: float | None = None
        if idx % 5 == 0:
            # Force negative-price over-drying cap (lambda < 0 branch)
            min_final = 0.08

        kiln_p: dict[str, Any] = {
            "gas_prices_eur_per_mwh": [rng.uniform(25.0, 75.0) for _ in range(t_len)],
            "dry_mass_tonnes": dry_mass,
            "initial_moisture": x0,
            "critical_moisture": xc,
            "equilibrium_moisture": xeq,
            "target_final_moisture": x_tgt,
            "min_final_moisture": min_final,
            "electric_max_thermal_mw": e_max_th,
            "electric_cop": e_cop,
            "gas_max_thermal_mw": g_max_th,
            "gas_efficiency": 0.88,
            "ambient_temp_c": 20.0,
            "max_product_temp_c": 20.0 + 15.0 * (e_max_th + g_max_th),
            "thermal_resistance_c_per_mw": 15.0,
        }
        port_params: dict[str, Any] = {
            "electricity_prices_eur_per_mwh": prices,
            "dt_h": dt_h,
            "feeder_cap_mw": None if idx == 0 else feeder_cap,
            "tmp": tmp_p,
            "kiln": kiln_p,
        }

        res = optimize_industrial_plant_portfolio(port_params)
        if res["feeder_cap_binding"]:
            binding_count += 1
        lp_cost = _solve_portfolio_highs_lp(port_params)
        err = abs(res["kpis"]["optimized_cost_eur"] - lp_cost)
        assert err < 1e-9, (
            f"Portfolio trial {idx} (alpha={alpha!r}, binding={res['feeder_cap_binding']}) "
            f"LP mismatch: opt={res['kpis']['optimized_cost_eur']:.12f} vs "
            f"lp={lp_cost:.12f}, err={err:.3e}, gap_bound={res['duality_gap_bound_eur']:.3e}"
        )
        assert (
            res["kpis"]["optimized_cost_eur"] <= res["kpis"]["baseline_cost_eur"] + 1e-9
        )
        assert res["kpis"]["production_quota_met"] is True
        assert res["kpis"]["moisture_spec_met"] is True
        assert res["kpis"]["temp_safety_met"] is True
        assert res["kpis"]["feeder_cap_met"] is True

    assert binding_count >= 15, (
        f"Expected >= 15 binding feeder trials, got {binding_count}"
    )


# ---------------------------------------------------------------------------
# 4. >= 200 Baseline-Dominance & Edge-Case Fuzz Trials
# ---------------------------------------------------------------------------
def test_baseline_dominance_and_edge_case_fuzz_220_trials() -> None:
    rng = random.Random(349220)
    alphas = [
        0.0,
        1e-315,
        1e-15,
        1e-12,
        1e-6,
        0.1,
        0.5,
        0.95,
        math.nextafter(1.0, 0.0),
        1.0,
    ]

    # 100 TMP fuzz trials
    for i in range(100):
        alpha = alphas[i % len(alphas)]
        params = _random_tmp_instance(
            rng,
            t_len=rng.randint(1, 24),
            alpha=alpha,
            terminal_mode=("free", "ranged", "fixed")[i % 3],
            negative_prices=(i % 2 == 0),
        )
        # Edge case: flat prices (baseline is already optimal)
        if i % 10 == 0:
            params["electricity_prices_eur_per_mwh"] = [50.0] * len(
                params["electricity_prices_eur_per_mwh"]
            )
        res = optimize_tmp_pulp_chest(params)
        assert (
            res["kpis"]["optimized_cost_eur"]
            <= res["kpis"]["baseline_cost_eur"] + 1e-10
        )
        assert res["kpis"]["cost_savings_eur"] >= -1e-10
        assert res["kpis"]["terminal_constraint_met"] is True

    # 50 Kiln fuzz trials
    for i in range(50):
        t_len = rng.randint(2, 24)
        xeq = 0.04
        xc = 0.25
        x0 = 0.55 if i % 4 != 0 else 0.20  # includes starting in falling-rate
        x_tgt = rng.uniform(xeq + 0.01, x0)
        e_req = required_kiln_thermal_energy_mwh(
            dry_mass_tonnes=8.0,
            initial_moisture=x0,
            critical_moisture=xc,
            equilibrium_moisture=xeq,
            target_final_moisture=x_tgt,
            page_exponent_n=rng.uniform(0.75, 1.5),
        )
        cap = max(1.0, (e_req / t_len) * 2.5)
        res = optimize_drying_kiln(
            {
                "electricity_prices_eur_per_mwh": [
                    rng.uniform(-30.0, 150.0) for _ in range(t_len)
                ],
                "gas_prices_eur_per_mwh": rng.uniform(20.0, 90.0),
                "dry_mass_tonnes": 8.0,
                "initial_moisture": x0,
                "critical_moisture": xc,
                "equilibrium_moisture": xeq,
                "target_final_moisture": x_tgt,
                "electric_max_thermal_mw": cap,
                "electric_cop": rng.uniform(0.95, 3.0),
                "gas_max_thermal_mw": cap,
                "max_product_temp_c": 20.0 + 10.0 * cap * 2.0,
                "thermal_resistance_c_per_mw": 10.0,
                "baseline_fuel_mode": "gas_first" if i % 2 == 0 else "electric_first",
            }
        )
        assert (
            res["kpis"]["optimized_cost_eur"]
            <= res["kpis"]["baseline_cost_eur"] + 1e-10
        )
        assert res["kpis"]["moisture_spec_met"] is True
        assert res["kpis"]["temp_safety_met"] is True

    # 70 Coupled Portfolio fuzz trials (including tight-feeder fallback cases)
    for i in range(70):
        t_len = rng.randint(4, 16)
        alpha = alphas[i % len(alphas)]
        tmp_p = _random_tmp_instance(
            rng,
            t_len=t_len,
            alpha=alpha,
            terminal_mode=("free", "ranged", "fixed")[i % 3],
        )
        dt_h = float(tmp_p["dt_h"])
        tmp_solo = optimize_tmp_pulp_chest(tmp_p)
        tmp_peak = tmp_solo["optimized"]["peak_power_mw"]
        e_req = required_kiln_thermal_energy_mwh(
            dry_mass_tonnes=6.0,
            initial_moisture=0.50,
            critical_moisture=0.22,
            equilibrium_moisture=0.05,
            target_final_moisture=0.10,
        )
        avg_mw = e_req / (t_len * dt_h)
        e_max = avg_mw * 2.2
        # On every 7th trial, set gas_max = 0 so kiln relies strictly on feeder headroom
        g_max = 0.0 if i % 7 == 0 else avg_mw * 1.5
        feeder_cap = tmp_peak + (e_max / 2.0) * (1.2 if g_max == 0.0 else 0.5)
        res = optimize_industrial_plant_portfolio(
            {
                "electricity_prices_eur_per_mwh": tmp_p[
                    "electricity_prices_eur_per_mwh"
                ],
                "dt_h": dt_h,
                "feeder_cap_mw": feeder_cap,
                "tmp": tmp_p,
                "kiln": {
                    "gas_prices_eur_per_mwh": rng.uniform(25.0, 80.0),
                    "dry_mass_tonnes": 6.0,
                    "initial_moisture": 0.50,
                    "critical_moisture": 0.22,
                    "equilibrium_moisture": 0.05,
                    "target_final_moisture": 0.10,
                    "electric_max_thermal_mw": e_max,
                    "electric_cop": 2.0,
                    "gas_max_thermal_mw": g_max,
                    "max_product_temp_c": 20.0 + 10.0 * (e_max + g_max + 1.0),
                    "thermal_resistance_c_per_mw": 10.0,
                },
            }
        )
        assert (
            res["kpis"]["optimized_cost_eur"] <= res["kpis"]["baseline_cost_eur"] + 1e-9
        )
        assert res["kpis"]["feeder_cap_met"] is True
        assert res["kpis"]["moisture_spec_met"] is True
        assert res["kpis"]["temp_safety_met"] is True


def test_tight_feeder_baseline_fallback_is_feasible_and_dominated() -> None:
    """Force TMP constant-tracking baseline to starve an electric-only kiln so flat-tariff fallback triggers."""
    # Step 0 has high draw; step 1 has low draw. Feeder cap allows kiln only when TMP shifts load.
    params: dict[str, Any] = {
        "electricity_prices_eur_per_mwh": [120.0, 20.0, 100.0, 10.0],
        "gas_prices_eur_per_mwh": 50.0,
        "dt_h": 1.0,
        "feeder_cap_mw": [10.0, 10.0, 10.0, 10.0],
        "tmp": {
            "pulp_draw_adt_per_h": [4.0, 4.0, 4.0, 4.0],
            "specific_energy_mwh_per_adt": 2.0,
            "min_refiner_load_mw": 0.0,
            "max_refiner_load_mw": 10.0,
            "chest_min_adt": 0.0,
            "chest_max_adt": 20.0,
            "chest_initial_adt": 10.0,
            "chest_terminal_min_adt": 6.0,
            "retention_alpha": 1.0,
        },
        "kiln": {
            "dry_mass_tonnes": 10.0,
            "initial_moisture": 0.50,
            "critical_moisture": 0.20,
            "equilibrium_moisture": 0.05,
            "target_final_moisture": 0.10,
            "electric_max_thermal_mw": 8.0,
            "electric_cop": 1.0,
            "gas_max_thermal_mw": 0.0,
            "max_product_temp_c": 200.0,
            "thermal_resistance_c_per_mw": 10.0,
        },
    }
    res = optimize_industrial_plant_portfolio(params)
    lp_cost = _solve_portfolio_highs_lp(params)
    assert abs(res["kpis"]["optimized_cost_eur"] - lp_cost) < 1e-9
    assert res["kpis"]["optimized_cost_eur"] <= res["kpis"]["baseline_cost_eur"] + 1e-9
    assert res["kpis"]["feeder_cap_met"] is True
    assert res["kpis"]["moisture_spec_met"] is True


# ---------------------------------------------------------------------------
# 5. Annual Scale Runs (8,760h & 35,040-step 15-min MTU, including heavy decay)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("horizon", "dt_h", "alpha"),
    [
        (8760, 1.0, 0.2),  # heavy decay: 0.2**8760 == 0.0 in float64
        (8760, 1.0, 0.99),  # lazy slope_scale + periodic renormalization
        (35040, 0.25, 0.995),  # full 15-min MTU annual horizon
        (35040, 0.25, 0.15),  # full 15-min MTU annual horizon with heavy decay
    ],
)
def test_annual_scale_tmp_8760_and_35040(
    horizon: int, dt_h: float, alpha: float
) -> None:
    prices = [
        45.0
        + 35.0 * math.sin(2.0 * math.pi * t / (24.0 / dt_h))
        + 15.0 * math.cos(2.0 * math.pi * t / (168.0 / dt_h))
        for t in range(horizon)
    ]
    # Keep draw feasible for both heavy decay and retention ~ 1
    draw_adt_per_h = 3.0 if alpha >= 0.5 else 2.0
    res = optimize_tmp_pulp_chest(
        {
            "electricity_prices_eur_per_mwh": prices,
            "pulp_draw_adt_per_h": draw_adt_per_h,
            "dt_h": dt_h,
            "specific_energy_mwh_per_adt": 2.0,
            "min_refiner_load_mw": 2.0,
            "max_refiner_load_mw": 18.0,
            "standby_power_mw": 1.0,
            "chest_min_adt": 0.0,
            "chest_max_adt": 60.0,
            "chest_initial_adt": 20.0,
            "chest_terminal_min_adt": 0.0,
            "chest_terminal_max_adt": 60.0,
            "retention_alpha": alpha,
            "steam_recovery_mwh_th_per_mwh_e": 0.65,
            "steam_value_eur_per_mwh_th": 30.0,
        }
    )
    assert res["horizon_steps"] == horizon
    assert math.isfinite(res["kpis"]["optimized_cost_eur"])
    assert math.isfinite(res["kpis"]["baseline_cost_eur"])
    assert res["kpis"]["optimized_cost_eur"] <= res["kpis"]["baseline_cost_eur"] + 1e-8
    assert res["kpis"]["cost_savings_eur"] > 0.0
    assert res["kpis"]["terminal_constraint_met"] is True
    assert len(res["optimized"]["chest_level_adt"]) == horizon + 1


def test_annual_scale_35040_portfolio_and_kiln() -> None:
    horizon = 35040
    dt_h = 0.25
    prices = [55.0 + 45.0 * math.sin(2.0 * math.pi * t / 96.0) for t in range(horizon)]
    res = optimize_industrial_plant_portfolio(
        {
            "electricity_prices_eur_per_mwh": prices,
            "gas_prices_eur_per_mwh": 40.0,
            "dt_h": dt_h,
            "feeder_cap_mw": 25.0,
            "tmp": {
                "pulp_draw_adt_per_h": 4.0,
                "specific_energy_mwh_per_adt": 2.0,
                "min_refiner_load_mw": 2.0,
                "max_refiner_load_mw": 16.0,
                "chest_min_adt": 0.0,
                "chest_max_adt": 40.0,
                "chest_initial_adt": 20.0,
                "retention_alpha": 0.998,
                "steam_recovery_mwh_th_per_mwh_e": 0.6,
                "steam_value_eur_per_mwh_th": 32.0,
            },
            "kiln": {
                "dry_mass_tonnes": 1000.0,
                "initial_moisture": 0.55,
                "critical_moisture": 0.25,
                "equilibrium_moisture": 0.05,
                "target_final_moisture": 0.10,
                "electric_max_thermal_mw": 6.0,
                "electric_cop": 2.5,
                "gas_max_thermal_mw": 6.0,
                "max_product_temp_c": 160.0,
                "thermal_resistance_c_per_mw": 10.0,
            },
        }
    )
    assert res["horizon_steps"] == horizon
    assert res["kpis"]["optimized_cost_eur"] < res["kpis"]["baseline_cost_eur"]
    assert res["kpis"]["moisture_spec_met"] is True
    assert res["kpis"]["temp_safety_met"] is True
    assert res["kpis"]["feeder_cap_met"] is True


# ---------------------------------------------------------------------------
# 6. Validation, Edge Cases & Infeasibility Coverage
# ---------------------------------------------------------------------------
def test_tmp_validation_and_infeasibility_errors() -> None:
    base: dict[str, Any] = {
        "electricity_prices_eur_per_mwh": [50.0, 60.0],
        "pulp_draw_adt_per_h": 2.0,
    }
    # Bad prices
    with pytest.raises(ValueError, match="non-empty sequence"):
        optimize_tmp_pulp_chest({"electricity_prices_eur_per_mwh": "bad"})
    with pytest.raises(ValueError, match="non-empty"):
        optimize_tmp_pulp_chest({"electricity_prices_eur_per_mwh": []})
    with pytest.raises(ValueError, match="finite"):
        optimize_tmp_pulp_chest({"electricity_prices_eur_per_mwh": [float("nan")]})
    with pytest.raises(ValueError, match="finite real"):
        optimize_tmp_pulp_chest({"electricity_prices_eur_per_mwh": [True]})

    # Bad scalar / series params
    with pytest.raises(ValueError, match="dt_h"):
        optimize_tmp_pulp_chest({**base, "dt_h": 0.0})
    with pytest.raises(ValueError, match="specific_energy"):
        optimize_tmp_pulp_chest({**base, "specific_energy_mwh_per_adt": -1.0})
    with pytest.raises(ValueError, match="length"):
        optimize_tmp_pulp_chest({**base, "pulp_draw_adt_per_h": [1.0, 2.0, 3.0]})
    with pytest.raises(ValueError, match="must be >="):
        optimize_tmp_pulp_chest({**base, "pulp_draw_adt_per_h": -1.0})
    with pytest.raises(ValueError, match="standby_power_mw"):
        optimize_tmp_pulp_chest({**base, "standby_power_mw": -0.5})
    with pytest.raises(ValueError, match="cannot exceed"):
        optimize_tmp_pulp_chest(
            {**base, "standby_power_mw": 5.0, "min_refiner_load_mw": 2.0}
        )
    with pytest.raises(ValueError, match="min_refiner_load_mw"):
        optimize_tmp_pulp_chest(
            {**base, "min_refiner_load_mw": 25.0, "max_refiner_load_mw": 10.0}
        )
    with pytest.raises(ValueError, match="chest bounds"):
        optimize_tmp_pulp_chest({**base, "chest_min_adt": 50.0, "chest_max_adt": 10.0})
    with pytest.raises(ValueError, match="chest_initial_adt"):
        optimize_tmp_pulp_chest({**base, "chest_initial_adt": 150.0})
    with pytest.raises(ValueError, match="Empty terminal"):
        optimize_tmp_pulp_chest(
            {**base, "chest_terminal_min_adt": 80.0, "chest_terminal_max_adt": 20.0}
        )
    with pytest.raises(ValueError, match="retention_alpha"):
        optimize_tmp_pulp_chest({**base, "retention_alpha": 1.5})
    with pytest.raises(ValueError, match="decay_rate_per_h"):
        optimize_tmp_pulp_chest({**base, "decay_rate_per_h": -0.1})
    with pytest.raises(ValueError, match="steam_recovery"):
        optimize_tmp_pulp_chest({**base, "steam_recovery_mwh_th_per_mwh_e": 1.2})
    with pytest.raises(ValueError, match="steam_displaced"):
        optimize_tmp_pulp_chest(
            {**base, "steam_displaced_emission_factor_tco2_per_mwh_th": -0.1}
        )

    # Decay-rate derivation path + point-domain / zero-flexibility path
    res_decay = optimize_tmp_pulp_chest(
        {
            **base,
            "decay_rate_per_h": 0.05,
            "min_refiner_load_mw": 4.2,
            "max_refiner_load_mw": 4.2,
            "chest_min_adt": 0.0,
            "chest_max_adt": 100.0,
            "chest_initial_adt": 50.0,
        }
    )
    assert res_decay["retention_alpha"] == pytest.approx(math.exp(-0.05))

    # Infeasible pulp draw exceeding refiner + chest capacity
    with pytest.raises(ValueError, match="Infeasible pulp-chest"):
        optimize_tmp_pulp_chest(
            {
                "electricity_prices_eur_per_mwh": [50.0, 50.0],
                "pulp_draw_adt_per_h": 50.0,
                "max_refiner_load_mw": 5.0,
                "chest_initial_adt": 5.0,
                "chest_min_adt": 0.0,
                "chest_max_adt": 10.0,
            }
        )

    # Infeasible fixed terminal chest target unreachable from S_0
    with pytest.raises(ValueError, match="Infeasible"):
        optimize_tmp_pulp_chest(
            {
                "electricity_prices_eur_per_mwh": [50.0, 50.0],
                "pulp_draw_adt_per_h": 5.0,
                "max_refiner_load_mw": 10.0,
                "chest_initial_adt": 10.0,
                "chest_min_adt": 0.0,
                "chest_max_adt": 100.0,
                "chest_terminal_target_adt": 95.0,
            }
        )


def test_kiln_and_portfolio_validation_and_infeasibility_errors() -> None:
    with pytest.raises(ValueError, match="dry_mass_tonnes"):
        required_kiln_thermal_energy_mwh(
            dry_mass_tonnes=0.0,
            initial_moisture=0.5,
            critical_moisture=0.2,
            equilibrium_moisture=0.05,
            target_final_moisture=0.1,
        )
    with pytest.raises(ValueError, match="equilibrium_moisture"):
        required_kiln_thermal_energy_mwh(
            dry_mass_tonnes=10.0,
            initial_moisture=0.5,
            critical_moisture=0.2,
            equilibrium_moisture=-0.01,
            target_final_moisture=0.1,
        )
    with pytest.raises(ValueError, match="critical_moisture"):
        required_kiln_thermal_energy_mwh(
            dry_mass_tonnes=10.0,
            initial_moisture=0.5,
            critical_moisture=0.05,
            equilibrium_moisture=0.05,
            target_final_moisture=0.1,
        )
    with pytest.raises(ValueError, match="initial_moisture"):
        required_kiln_thermal_energy_mwh(
            dry_mass_tonnes=10.0,
            initial_moisture=0.04,
            critical_moisture=0.2,
            equilibrium_moisture=0.05,
            target_final_moisture=0.1,
        )
    with pytest.raises(ValueError, match="page_exponent_n"):
        required_kiln_thermal_energy_mwh(
            dry_mass_tonnes=10.0,
            initial_moisture=0.5,
            critical_moisture=0.2,
            equilibrium_moisture=0.05,
            target_final_moisture=0.1,
            page_exponent_n=0.0,
        )
    with pytest.raises(ValueError, match="latent_heat"):
        required_kiln_thermal_energy_mwh(
            dry_mass_tonnes=10.0,
            initial_moisture=0.5,
            critical_moisture=0.2,
            equilibrium_moisture=0.05,
            target_final_moisture=0.1,
            latent_heat_mwh_per_tonne=0.0,
        )
    with pytest.raises(ValueError, match="evaporation_efficiency"):
        required_kiln_thermal_energy_mwh(
            dry_mass_tonnes=10.0,
            initial_moisture=0.5,
            critical_moisture=0.2,
            equilibrium_moisture=0.05,
            target_final_moisture=0.1,
            evaporation_efficiency=1.2,
        )
    with pytest.raises(ValueError, match="strictly >"):
        required_kiln_thermal_energy_mwh(
            dry_mass_tonnes=10.0,
            initial_moisture=0.5,
            critical_moisture=0.2,
            equilibrium_moisture=0.05,
            target_final_moisture=0.05,
        )

    # Simulation errors
    with pytest.raises(ValueError, match="non-empty"):
        simulate_kiln_moisture_kinetics({"thermal_power_mw": []})
    with pytest.raises(ValueError, match="dt_h"):
        simulate_kiln_moisture_kinetics({"thermal_power_mw": [1.0], "dt_h": -1.0})
    with pytest.raises(ValueError, match="thermal_resistance"):
        simulate_kiln_moisture_kinetics(
            {"thermal_power_mw": [1.0], "thermal_resistance_c_per_mw": 0.0}
        )

    # Kiln optimizer validation
    base_k: dict[str, Any] = {
        "electricity_prices_eur_per_mwh": [50.0, 50.0],
        "gas_prices_eur_per_mwh": 40.0,
    }
    with pytest.raises(ValueError, match="gas_prices"):
        optimize_drying_kiln({"electricity_prices_eur_per_mwh": [50.0]})
    with pytest.raises(ValueError, match="min_final_moisture"):
        optimize_drying_kiln(
            {**base_k, "min_final_moisture": 0.20, "target_final_moisture": 0.10}
        )
    with pytest.raises(ValueError, match="gas_efficiency"):
        optimize_drying_kiln({**base_k, "gas_efficiency": 1.5})
    with pytest.raises(ValueError, match="electric_cop"):
        optimize_drying_kiln({**base_k, "electric_cop": 0.0})
    with pytest.raises(ValueError, match="ambient_temp_c"):
        optimize_drying_kiln(
            {**base_k, "ambient_temp_c": 200.0, "max_product_temp_c": 140.0}
        )
    with pytest.raises(ValueError, match="thermal_resistance"):
        optimize_drying_kiln({**base_k, "thermal_resistance_c_per_mw": -1.0})
    with pytest.raises(ValueError, match="gas_emission_factor"):
        optimize_drying_kiln({**base_k, "gas_emission_factor_tco2_per_mwh": -0.1})
    with pytest.raises(ValueError, match="baseline_fuel_mode"):
        optimize_drying_kiln({**base_k, "baseline_fuel_mode": "coal"})
    with pytest.raises(ValueError, match="Infeasible kiln thermal bounds"):
        optimize_drying_kiln(
            {**base_k, "kiln_min_thermal_mw": 10.0, "kiln_max_thermal_mw": 2.0}
        )
    with pytest.raises(ValueError, match="Infeasible drying batch"):
        optimize_drying_kiln(
            {
                **base_k,
                "dry_mass_tonnes": 100.0,
                "electric_max_thermal_mw": 1.0,
                "gas_max_thermal_mw": 1.0,
            }
        )
    with pytest.raises(ValueError, match="min_final_moisture"):
        optimize_drying_kiln(
            {
                **base_k,
                "dry_mass_tonnes": 1.0,
                "initial_moisture": 0.30,
                "critical_moisture": 0.25,
                "equilibrium_moisture": 0.05,
                "target_final_moisture": 0.20,
                "min_final_moisture": 0.20,
                "kiln_min_thermal_mw": 3.0,
            }
        )

    # Portfolio errors
    with pytest.raises(ValueError, match="'tmp' and 'kiln'"):
        optimize_industrial_plant_portfolio({})
    with pytest.raises(ValueError, match="horizon"):
        optimize_industrial_plant_portfolio(
            {
                "tmp": {"electricity_prices_eur_per_mwh": [50.0, 60.0]},
                "kiln": {
                    "electricity_prices_eur_per_mwh": [50.0],
                    "gas_prices_eur_per_mwh": 40.0,
                },
            }
        )
    with pytest.raises(ValueError, match="dt_h"):
        optimize_industrial_plant_portfolio(
            {
                "tmp": {"electricity_prices_eur_per_mwh": [50.0], "dt_h": 1.0},
                "kiln": {
                    "electricity_prices_eur_per_mwh": [50.0],
                    "gas_prices_eur_per_mwh": 40.0,
                    "dt_h": 0.5,
                },
            }
        )
    # Infeasible shared feeder cap
    with pytest.raises(ValueError, match="Infeasible"):
        optimize_industrial_plant_portfolio(
            {
                "electricity_prices_eur_per_mwh": [50.0, 50.0],
                "gas_prices_eur_per_mwh": 40.0,
                "feeder_cap_mw": 1.0,
                "tmp": {
                    "pulp_draw_adt_per_h": 2.0,
                    "min_refiner_load_mw": 5.0,
                    "max_refiner_load_mw": 10.0,
                },
                "kiln": {
                    "electric_max_thermal_mw": 5.0,
                    "gas_max_thermal_mw": 5.0,
                },
            }
        )


def test_chunked_pwl_splitting_and_multichunk_trimming_vs_highs() -> None:
    """Exercise >128 distinct segments so _ChunkedConvexPWL splits chunks and trims across chunks."""
    rng = random.Random(349999)
    t_len = 500
    # Wide chest (600 adt) vs small per-step width (1.0 adt) builds >250 active sorted segments
    prices = [rng.uniform(-40.0, 200.0) for _ in range(t_len)]
    for k in range(0, t_len, 25):
        prices[k] = 50.0
    for alpha in (1.0, 0.998, 1e-12):
        params: dict[str, Any] = {
            "electricity_prices_eur_per_mwh": prices,
            "pulp_draw_adt_per_h": 0.45 if alpha >= 0.5 else 0.1,
            "dt_h": 1.0,
            "specific_energy_mwh_per_adt": 2.0,
            "min_refiner_load_mw": 0.0,
            "max_refiner_load_mw": 2.0,
            "chest_min_adt": 0.0,
            "chest_max_adt": 600.0,
            "chest_initial_adt": 300.0 if alpha >= 0.5 else 0.5,
            "retention_alpha": alpha,
        }
        res = optimize_tmp_pulp_chest(params)
        lp_cost = _solve_tmp_highs_lp(params)
        err = abs(res["kpis"]["optimized_cost_eur"] - lp_cost)
        assert err < 1e-9, f"Chunked PWL alpha={alpha} err={err:.3e}"
        assert (
            res["kpis"]["optimized_cost_eur"] <= res["kpis"]["baseline_cost_eur"] + 1e-9
        )

    # Also exercise multi-chunk left-walk right-trim, right-drop (>50% kept), and multi-chunk left-trim
    pwl = mod._ChunkedConvexPWL(0.0, 0.0)
    pwl.x_max = 300.0
    for k in range(300):
        pwl.insert_segment(float(k) * 0.5 - 75.0, 1.0)
    assert len(pwl._chunks) >= 3
    pwl.clip_domain_and_scale(alpha=1e-12, env_min=50.0, env_max=100.0)
    assert pwl.x_min == pytest.approx(50.0)
    assert pwl.x_max == pytest.approx(100.0)
    assert pwl.total_raw_width() == pytest.approx(50.0, rel=1e-9)

    pwl2 = mod._ChunkedConvexPWL(0.0, 0.0)
    pwl2.x_max = 400.0
    for k in range(400):
        pwl2.insert_segment(float(k) * 0.25, 1.0)
    assert len(pwl2._chunks) >= 3
    # Drop >128 from left (pops whole chunk) and >128 from right (pops whole chunk via right-drop)
    pwl2.clip_domain_and_scale(alpha=1.0, env_min=140.0, env_max=390.0)
    assert pwl2.total_raw_width() == pytest.approx(250.0, rel=1e-9)
    # Keep 200 out of 250 -> right-drop of 50 across segments
    pwl2.clip_domain_and_scale(alpha=1.0, env_min=140.0, env_max=340.0)
    assert pwl2.total_raw_width() == pytest.approx(200.0, rel=1e-9)
    # Keep 150 out of 200 -> right-drop of 50, then left-walk of 90 (< 50% of 200) across chunks
    pwl3 = mod._ChunkedConvexPWL(0.0, 0.0)
    pwl3.x_max = 400.0
    for k in range(400):
        pwl3.insert_segment(float(k) * 0.25, 1.0)
    pwl3.clip_domain_and_scale(alpha=1.0, env_min=0.0, env_max=180.0)
    assert pwl3.total_raw_width() == pytest.approx(180.0, rel=1e-9)
    # Collapse to point domain
    pwl3.clip_domain_and_scale(alpha=1.0, env_min=50.0, env_max=50.0)
    assert pwl3.total_raw_width() == 0.0


def test_coupled_portfolio_negative_lambda_and_zero_lambda_and_fallback_vs_highs() -> (
    None
):
    """Test Case C (lambda* < 0), Case A (lambda* == 0), negative gas/elec, and tight-feeder fallback."""
    # 1. Case C (lam* < 0): Strongly negative electricity & gas prices make kiln want to over-dry
    # past min_final_moisture under a binding shared feeder cap.
    params_neg_lam: dict[str, Any] = {
        "electricity_prices_eur_per_mwh": [-90.0, -80.0, -70.0, -60.0, 20.0, 30.0],
        "gas_prices_eur_per_mwh": [-10.0, -10.0, 40.0, 40.0, 40.0, 40.0],
        "dt_h": 1.0,
        "feeder_cap_mw": 9.0,
        "tmp": {
            "pulp_draw_adt_per_h": 3.0,
            "specific_energy_mwh_per_adt": 2.0,
            "min_refiner_load_mw": 0.0,
            "max_refiner_load_mw": 10.0,
            "chest_min_adt": 0.0,
            "chest_max_adt": 30.0,
            "chest_initial_adt": 15.0,
            "chest_terminal_target_adt": 15.0,
            "retention_alpha": 1.0,
        },
        "kiln": {
            "dry_mass_tonnes": 6.0,
            "initial_moisture": 0.50,
            "critical_moisture": 0.25,
            "equilibrium_moisture": 0.05,
            "target_final_moisture": 0.15,
            "min_final_moisture": 0.12,
            "electric_max_thermal_mw": 6.0,
            "electric_cop": 1.0,
            "gas_max_thermal_mw": 3.0,
            "kiln_min_thermal_mw": 0.1,
            "max_product_temp_c": 200.0,
            "thermal_resistance_c_per_mw": 10.0,
        },
    }
    res_c = optimize_industrial_plant_portfolio(params_neg_lam)
    lp_c = _solve_portfolio_highs_lp(params_neg_lam)
    assert res_c["feeder_cap_binding"] is True
    assert res_c["lagrange_multiplier_eur_per_mwh_th"] < 0.0
    assert abs(res_c["kpis"]["optimized_cost_eur"] - lp_c) < 1e-9
    assert (
        res_c["kpis"]["optimized_cost_eur"] <= res_c["kpis"]["baseline_cost_eur"] + 1e-9
    )

    # 2. Case A (lam* == 0): Negative electricity prices with no upper cap (min_final_moisture=None)
    # and binding feeder cap -> unconstrained energy at lam=0 already exceeds e_req!
    params_zero_lam = copy.deepcopy(params_neg_lam)
    params_zero_lam["kiln"]["min_final_moisture"] = None
    res_a = optimize_industrial_plant_portfolio(params_zero_lam)
    lp_a = _solve_portfolio_highs_lp(params_zero_lam)
    assert res_a["feeder_cap_binding"] is True
    assert res_a["lagrange_multiplier_eur_per_mwh_th"] == 0.0
    assert abs(res_a["kpis"]["optimized_cost_eur"] - lp_a) < 1e-9

    # 3. Genuine tight-feeder baseline fallback (TMP constant-tracking uses 8 MW/step -> only 2 MW
    # left per step = 8 MWh total, while electric-only kiln requires > 10 MWh, achievable only when
    # TMP draws down its initial chest buffer!).
    params_fallback: dict[str, Any] = {
        "electricity_prices_eur_per_mwh": [120.0, 20.0, 110.0, 15.0],
        "gas_prices_eur_per_mwh": 50.0,
        "dt_h": 1.0,
        "feeder_cap_mw": 10.0,
        "tmp": {
            "pulp_draw_adt_per_h": 4.0,
            "specific_energy_mwh_per_adt": 2.0,
            "min_refiner_load_mw": 0.0,
            "max_refiner_load_mw": 10.0,
            "chest_min_adt": 0.0,
            "chest_max_adt": 20.0,
            "chest_initial_adt": 16.0,
            "chest_terminal_min_adt": 0.0,
            "retention_alpha": 1.0,
        },
        "kiln": {
            "dry_mass_tonnes": 30.0,
            "initial_moisture": 0.55,
            "critical_moisture": 0.25,
            "equilibrium_moisture": 0.05,
            "target_final_moisture": 0.10,
            "electric_max_thermal_mw": 10.0,
            "electric_cop": 1.0,
            "gas_max_thermal_mw": 0.0,
            "max_product_temp_c": 250.0,
            "thermal_resistance_c_per_mw": 10.0,
        },
    }
    res_fb = optimize_industrial_plant_portfolio(params_fallback)
    lp_fb = _solve_portfolio_highs_lp(params_fallback)
    assert abs(res_fb["kpis"]["optimized_cost_eur"] - lp_fb) < 1e-9
    assert (
        res_fb["kpis"]["optimized_cost_eur"]
        <= res_fb["kpis"]["baseline_cost_eur"] + 1e-9
    )
    assert res_fb["kpis"]["feeder_cap_met"] is True
    assert res_fb["kpis"]["moisture_spec_met"] is True

    # 4. Infeasible coupled portfolio: feeder cap leaves insufficient total kiln energy
    params_infeas_lo = copy.deepcopy(params_fallback)
    params_infeas_lo["kiln"]["dry_mass_tonnes"] = 500.0
    with pytest.raises(ValueError, match="Infeasible"):
        optimize_industrial_plant_portfolio(params_infeas_lo)

    # 5. Infeasible coupled portfolio: mandatory kiln load forces energy above min_final_moisture
    params_infeas_hi = copy.deepcopy(params_neg_lam)
    params_infeas_hi["kiln"]["kiln_min_thermal_mw"] = 4.0
    params_infeas_hi["kiln"]["dry_mass_tonnes"] = 2.0
    with pytest.raises(ValueError, match="Infeasible"):
        optimize_industrial_plant_portfolio(params_infeas_hi)


def test_additional_edge_branches_for_high_coverage() -> None:
    # _as_series sequence element validation
    with pytest.raises(ValueError, match="must be > 0"):
        optimize_drying_kiln(
            {
                "electricity_prices_eur_per_mwh": [50.0, 60.0],
                "gas_prices_eur_per_mwh": 40.0,
                "electric_cop": [2.0, 0.0],
            }
        )
    with pytest.raises(ValueError, match="must be >="):
        optimize_tmp_pulp_chest(
            {
                "electricity_prices_eur_per_mwh": [50.0, 60.0],
                "pulp_draw_adt_per_h": [1.0, -0.5],
            }
        )
    with pytest.raises(ValueError, match="finite number or sequence"):
        optimize_tmp_pulp_chest(
            {
                "electricity_prices_eur_per_mwh": [50.0, 60.0],
                "pulp_draw_adt_per_h": "invalid",
            }
        )

    # Extreme falling-rate effort with page_n = 1.0 (arg > 745 underflow guard)
    sim_lewis_huge = simulate_kiln_moisture_kinetics(
        {
            "thermal_power_mw": [1e6],
            "dry_mass_tonnes": 1.0,
            "initial_moisture": 0.4,
            "critical_moisture": 0.2,
            "equilibrium_moisture": 0.05,
            "page_exponent_n": 1.0,
        }
    )
    assert sim_lewis_huge["final_moisture"] == pytest.approx(0.05, abs=1e-12)

    # Kiln electric_first baseline hitting capacity cap during water-fill
    res_k = optimize_drying_kiln(
        {
            "electricity_prices_eur_per_mwh": [40.0, 80.0, 20.0],
            "gas_prices_eur_per_mwh": 35.0,
            "dry_mass_tonnes": 10.0,
            "initial_moisture": 0.50,
            "critical_moisture": 0.25,
            "equilibrium_moisture": 0.05,
            "target_final_moisture": 0.12,
            "electric_max_thermal_mw": [0.5, 4.0, 4.0],
            "gas_max_thermal_mw": [0.5, 4.0, 4.0],
            "kiln_max_thermal_mw": [1.0, 6.0, 6.0],
            "max_product_temp_c": 200.0,
            "thermal_resistance_c_per_mw": 10.0,
            "baseline_fuel_mode": "electric_first",
        }
    )
    assert (
        res_k["kpis"]["optimized_cost_eur"]
        <= res_k["kpis"]["baseline_cost_eur"] + 1e-10
    )
    assert res_k["kpis"]["moisture_spec_met"] is True

    # Coupled portfolio with mandatory kiln load exceeding gas cap (exercises p_kiln_min_e > 0)
    params_mand: dict[str, Any] = {
        "electricity_prices_eur_per_mwh": [80.0, 60.0, 40.0, 70.0],
        "gas_prices_eur_per_mwh": 100.0,
        "dt_h": 1.0,
        "feeder_cap_mw": 8.0,
        "tmp": {
            "pulp_draw_adt_per_h": 2.0,
            "specific_energy_mwh_per_adt": 2.0,
            "min_refiner_load_mw": 0.0,
            "max_refiner_load_mw": 10.0,
            "chest_min_adt": 0.0,
            "chest_max_adt": 20.0,
            "chest_initial_adt": 10.0,
            "retention_alpha": 1.0,
        },
        "kiln": {
            "dry_mass_tonnes": 8.0,
            "initial_moisture": 0.50,
            "critical_moisture": 0.25,
            "equilibrium_moisture": 0.05,
            "target_final_moisture": 0.12,
            "electric_max_thermal_mw": 4.0,
            "electric_cop": 1.0,
            "gas_max_thermal_mw": 1.0,
            "kiln_min_thermal_mw": 2.0,
            "max_product_temp_c": 200.0,
            "thermal_resistance_c_per_mw": 10.0,
        },
    }
    res_m = optimize_industrial_plant_portfolio(params_mand)
    lp_m = _solve_portfolio_highs_lp(params_mand)
    assert abs(res_m["kpis"]["optimized_cost_eur"] - lp_m) < 1e-9
    assert res_m["kpis"]["feeder_cap_met"] is True

    # Coupled portfolio: Case A exact tie at lam == 0 (zero-priced electricity with binding feeder)
    params_tie0: dict[str, Any] = {
        "electricity_prices_eur_per_mwh": [0.0, 0.0, 80.0, 80.0],
        "gas_prices_eur_per_mwh": 50.0,
        "dt_h": 1.0,
        "feeder_cap_mw": 8.0,
        "tmp": {
            "pulp_draw_adt_per_h": 3.0,
            "specific_energy_mwh_per_adt": 2.0,
            "min_refiner_load_mw": 0.0,
            "max_refiner_load_mw": 8.0,
            "chest_min_adt": 0.0,
            "chest_max_adt": 20.0,
            "chest_initial_adt": 10.0,
            "retention_alpha": 1.0,
        },
        "kiln": {
            "dry_mass_tonnes": 6.0,
            "initial_moisture": 0.45,
            "critical_moisture": 0.25,
            "equilibrium_moisture": 0.05,
            "target_final_moisture": 0.15,
            "min_final_moisture": 0.10,
            "electric_max_thermal_mw": 6.0,
            "electric_cop": 1.0,
            "gas_max_thermal_mw": 2.0,
            "max_product_temp_c": 200.0,
            "thermal_resistance_c_per_mw": 10.0,
        },
    }
    res_t0 = optimize_industrial_plant_portfolio(params_tie0)
    lp_t0 = _solve_portfolio_highs_lp(params_tie0)
    assert abs(res_t0["kpis"]["optimized_cost_eur"] - lp_t0) < 1e-9

    # Coupled portfolio: zero TMP flex (q_max_eff == q_min) under binding feeder cap
    params_zero_flex = copy.deepcopy(params_mand)
    params_zero_flex["tmp"]["min_refiner_load_mw"] = 4.0
    params_zero_flex["tmp"]["max_refiner_load_mw"] = 4.0
    res_zf = optimize_industrial_plant_portfolio(params_zero_flex)
    lp_zf = _solve_portfolio_highs_lp(params_zero_flex)
    assert abs(res_zf["kpis"]["optimized_cost_eur"] - lp_zf) < 1e-9

    # Coupled portfolio: step-level u_min starved by TMP baseline triggers base_kiln_ok=False
    params_umin_fb: dict[str, Any] = {
        "electricity_prices_eur_per_mwh": [100.0, 20.0, 90.0, 20.0],
        "gas_prices_eur_per_mwh": 60.0,
        "dt_h": 1.0,
        "feeder_cap_mw": [7.0, 12.0, 12.0, 12.0],
        "tmp": {
            "pulp_draw_adt_per_h": [4.0, 2.0, 2.0, 2.0],
            "specific_energy_mwh_per_adt": 2.0,
            "min_refiner_load_mw": 0.0,
            "max_refiner_load_mw": 10.0,
            "chest_min_adt": 0.0,
            "chest_max_adt": 20.0,
            "chest_initial_adt": 10.0,
            "retention_alpha": 1.0,
        },
        "kiln": {
            "dry_mass_tonnes": 6.0,
            "initial_moisture": 0.45,
            "critical_moisture": 0.25,
            "equilibrium_moisture": 0.05,
            "target_final_moisture": 0.15,
            "electric_max_thermal_mw": 4.0,
            "electric_cop": 1.0,
            "gas_max_thermal_mw": 0.5,
            "kiln_min_thermal_mw": [2.0, 0.0, 0.0, 0.0],
            "max_product_temp_c": 200.0,
            "thermal_resistance_c_per_mw": 10.0,
        },
    }
    res_ufb = optimize_industrial_plant_portfolio(params_umin_fb)
    lp_ufb = _solve_portfolio_highs_lp(params_umin_fb)
    assert abs(res_ufb["kpis"]["optimized_cost_eur"] - lp_ufb) < 1e-9
    assert (
        res_ufb["kpis"]["optimized_cost_eur"]
        <= res_ufb["kpis"]["baseline_cost_eur"] + 1e-9
    )

    # Multi-chunk right-drop popping whole chunks (>140 width dropped from right while >50% kept)
    pwl_rd = mod._ChunkedConvexPWL(0.0, 0.0)
    pwl_rd.x_max = 450.0
    for k in range(450):
        pwl_rd.insert_segment(float(k) * 0.2, 1.0)
    assert len(pwl_rd._chunks) >= 4
    # Keep 260 out of 450 (> 50% kept) -> right-drop of 190 pops at least one whole chunk
    pwl_rd.clip_domain_and_scale(alpha=1.0, env_min=0.0, env_max=260.0)
    assert pwl_rd.total_raw_width() == pytest.approx(260.0, rel=1e-9)
    # Also test _ChunkedConvexPWL infeasible backward domain error
    with pytest.raises(ValueError, match="Infeasible storage domain"):
        pwl_rd.clip_domain_and_scale(alpha=1.0, env_min=500.0, env_max=600.0)
    # Zero-width insert and empty _keep_left_raw / _trim_right_raw guards
    pwl_rd.insert_segment(1.0, 0.0)
    pwl_rd._keep_left_raw(0.0)
    assert pwl_rd.total_raw_width() == 0.0
    pwl_rd._trim_right_raw(5.0)
    assert pwl_rd.total_raw_width() == 0.0


def test_coupled_dual_kink_tie_breaking_and_bracket_preservation_reproducers() -> None:
    """Regression tests for dual-kink tie-breaking, bracket preservation, and variable-COP face selection."""
    # Reproducer 1: Dual kink at lam* = 50.0 with feeder_cap=[20, 6] and elec_max=[0, 6]
    # Previously, post-bisection overwrite inverted the valid bracket -> 0.0 MWh & moisture_spec_met=False.
    rep1: dict[str, Any] = {
        "electricity_prices_eur_per_mwh": [50.0, 20.0],
        "gas_prices_eur_per_mwh": 88.0,
        "dt_h": 1.0,
        "feeder_cap_mw": [20.0, 6.0],
        "tmp": {
            "pulp_draw_adt_per_h": 5.0,
            "specific_energy_mwh_per_adt": 1.0,
            "min_refiner_load_mw": 0.0,
            "max_refiner_load_mw": 10.0,
            "chest_min_adt": 0.0,
            "chest_max_adt": 10.0,
            "chest_initial_adt": 5.0,
            "chest_terminal_target_adt": 5.0,
            "retention_alpha": 1.0,
        },
        "kiln": {
            "dry_mass_tonnes": 40.0,
            "initial_moisture": 0.50,
            "critical_moisture": 0.25,
            "equilibrium_moisture": 0.05,
            "target_final_moisture": 0.40,
            "latent_heat_mwh_per_tonne": 1.0,
            "evaporation_efficiency": 1.0,
            "electric_max_thermal_mw": [0.0, 6.0],
            "electric_cop": 1.0,
            "gas_max_thermal_mw": 0.0,
            "max_product_temp_c": 200.0,
            "thermal_resistance_c_per_mw": 10.0,
        },
    }
    res1 = optimize_industrial_plant_portfolio(rep1)
    lp1 = _solve_portfolio_highs_lp(rep1)
    assert res1["kiln"]["optimized"]["total_thermal_mwh"] == pytest.approx(
        4.0, abs=1e-9
    )
    assert res1["kpis"]["moisture_spec_met"] is True
    assert res1["kpis"]["feeder_cap_met"] is True
    assert abs(res1["kpis"]["optimized_cost_eur"] - lp1) < 1e-9
    assert (
        res1["kpis"]["optimized_cost_eur"] <= res1["kpis"]["baseline_cost_eur"] + 1e-9
    )

    # Reproducer 2: Case A at lam == 0 under negative prices with variable electric_cop=[1.0, 3.0]
    # Optimal face spans E in [6, 18] MWh at -160 EUR; must land inside [10, 12] MWh (12.0 MWh).
    rep2: dict[str, Any] = {
        "electricity_prices_eur_per_mwh": [-10.0, -10.0],
        "gas_prices_eur_per_mwh": [50.0, 50.0],
        "dt_h": 1.0,
        "feeder_cap_mw": [10.0, 6.0],
        "tmp": {
            "pulp_draw_adt_per_h": 5.0,
            "specific_energy_mwh_per_adt": 1.0,
            "min_refiner_load_mw": 0.0,
            "max_refiner_load_mw": 10.0,
            "standby_power_mw": 0.0,
            "chest_min_adt": 0.0,
            "chest_max_adt": 10.0,
            "chest_initial_adt": 5.0,
            "chest_terminal_target_adt": 5.0,
            "retention_alpha": 1.0,
        },
        "kiln": {
            "dry_mass_tonnes": 100.0,
            "initial_moisture": 0.50,
            "critical_moisture": 0.25,
            "equilibrium_moisture": 0.05,
            "target_final_moisture": 0.40,
            "min_final_moisture": 0.38,
            "latent_heat_mwh_per_tonne": 1.0,
            "evaporation_efficiency": 1.0,
            "electric_max_thermal_mw": [6.0, 18.0],
            "electric_cop": [1.0, 3.0],
            "gas_max_thermal_mw": 0.0,
            "max_product_temp_c": 500.0,
            "thermal_resistance_c_per_mw": 1.0,
        },
    }
    res2 = optimize_industrial_plant_portfolio(rep2)
    lp2 = _solve_portfolio_highs_lp(rep2)
    assert 10.0 - 1e-9 <= res2["kiln"]["optimized"]["total_thermal_mwh"] <= 12.0 + 1e-9
    assert res2["kpis"]["moisture_spec_met"] is True
    assert res2["kpis"]["feeder_cap_met"] is True
    assert abs(res2["kpis"]["optimized_cost_eur"] - lp2) < 1e-9
    assert (
        res2["kpis"]["optimized_cost_eur"] <= res2["kpis"]["baseline_cost_eur"] + 1e-9
    )

    # 3-step variable COP = [3.0, 1.0, 3.0] dual-kink tie tests across positive & negative prices
    for elec_prices, target_x, min_x in (
        ([30.0, 30.0, 30.0], 0.32, None),
        ([60.0, 30.0, 60.0], 0.35, None),
        ([-15.0, -15.0, -15.0], 0.40, 0.36),
        ([-20.0, -5.0, -20.0], 0.42, 0.39),
    ):
        rep3: dict[str, Any] = {
            "electricity_prices_eur_per_mwh": elec_prices,
            "gas_prices_eur_per_mwh": [60.0, 60.0, 60.0],
            "dt_h": 1.0,
            "feeder_cap_mw": [8.0, 12.0, 8.0],
            "tmp": {
                "pulp_draw_adt_per_h": 5.0,
                "specific_energy_mwh_per_adt": 1.0,
                "min_refiner_load_mw": 0.0,
                "max_refiner_load_mw": 10.0,
                "chest_min_adt": 0.0,
                "chest_max_adt": 15.0,
                "chest_initial_adt": 5.0,
                "chest_terminal_target_adt": 5.0,
                "retention_alpha": 1.0,
            },
            "kiln": {
                "dry_mass_tonnes": 100.0,
                "initial_moisture": 0.50,
                "critical_moisture": 0.25,
                "equilibrium_moisture": 0.05,
                "target_final_moisture": target_x,
                "min_final_moisture": min_x,
                "latent_heat_mwh_per_tonne": 1.0,
                "evaporation_efficiency": 1.0,
                "electric_max_thermal_mw": [18.0, 8.0, 18.0],
                "electric_cop": [3.0, 1.0, 3.0],
                "gas_max_thermal_mw": 0.0,
                "max_product_temp_c": 500.0,
                "thermal_resistance_c_per_mw": 1.0,
            },
        }
        res3 = optimize_industrial_plant_portfolio(rep3)
        lp3 = _solve_portfolio_highs_lp(rep3)
        assert res3["kpis"]["moisture_spec_met"] is True
        assert res3["kpis"]["feeder_cap_met"] is True
        assert abs(res3["kpis"]["optimized_cost_eur"] - lp3) < 1e-9
        assert (
            res3["kpis"]["optimized_cost_eur"]
            <= res3["kpis"]["baseline_cost_eur"] + 1e-9
        )


def test_coupled_r3_counterexamples_tiny_kinks_small_tariffs_and_large_lambda() -> None:
    """Regression tests for R2 verifier counterexamples 1A, 1B, 1C, 1D, and 2."""
    # Counterexample 1A: extreme price ratio [1e6, 5e-7, 6e-7] with ranged kiln energy [1000, 10000]
    p1a: dict[str, Any] = {
        "electricity_prices_eur_per_mwh": [1e6, 5e-7, 6e-7],
        "gas_prices_eur_per_mwh": [1e6, 1e6, 1e6],
        "dt_h": 1.0,
        "feeder_cap_mw": [1e4, 1.05e4, 1.5e4],
        "tmp": {
            "pulp_draw_adt_per_h": [0.0, 1e4, 0.0],
            "specific_energy_mwh_per_adt": 1.0,
            "min_refiner_load_mw": 0.0,
            "max_refiner_load_mw": 1.5e4,
            "chest_min_adt": 0.0,
            "chest_max_adt": 2e4,
            "chest_initial_adt": 1e4,
            "chest_terminal_target_adt": 1e4,
            "retention_alpha": 1.0,
        },
        "kiln": {
            "dry_mass_tonnes": 1e5,
            "initial_moisture": 0.50,
            "critical_moisture": 0.25,
            "equilibrium_moisture": 0.05,
            "target_final_moisture": 0.49,
            "min_final_moisture": 0.40,
            "latent_heat_mwh_per_tonne": 1.0,
            "evaporation_efficiency": 1.0,
            "electric_max_thermal_mw": [0.0, 1e4, 1e4],
            "electric_cop": 1.0,
            "gas_max_thermal_mw": 0.0,
            "max_product_temp_c": 1e6,
            "thermal_resistance_c_per_mw": 1.0,
        },
    }
    r1a = optimize_industrial_plant_portfolio(p1a)
    lp1a = _solve_portfolio_highs_lp(p1a)
    assert r1a["kiln"]["optimized"]["total_thermal_mwh"] == pytest.approx(
        1000.0, rel=1e-9
    )
    assert abs(r1a["kpis"]["optimized_cost_eur"] - lp1a) < 1e-9
    assert r1a["kpis"]["optimized_cost_eur"] <= r1a["kpis"]["baseline_cost_eur"] + 1e-12
    assert r1a["kpis"]["moisture_spec_met"] is True
    assert r1a["kpis"]["feeder_cap_met"] is True

    # Counterexample 1B: single-sided E_req=5000 with tiny positive/negative prices near 0
    p1b: dict[str, Any] = {
        "electricity_prices_eur_per_mwh": [1e6, -1e-7, 9e-7],
        "gas_prices_eur_per_mwh": [1e6, 1e6, 1e6],
        "dt_h": 1.0,
        "feeder_cap_mw": [1e4, 1.5e4, 5e5],
        "tmp": {
            "pulp_draw_adt_per_h": [0.0, 1e4, 0.0],
            "specific_energy_mwh_per_adt": 1.0,
            "min_refiner_load_mw": 0.0,
            "max_refiner_load_mw": 1.5e4,
            "chest_min_adt": 0.0,
            "chest_max_adt": 2e4,
            "chest_initial_adt": 1e4,
            "chest_terminal_target_adt": 1e4,
            "retention_alpha": 1.0,
        },
        "kiln": {
            "dry_mass_tonnes": 1e5,
            "initial_moisture": 0.50,
            "critical_moisture": 0.25,
            "equilibrium_moisture": 0.05,
            "target_final_moisture": 0.45,
            "latent_heat_mwh_per_tonne": 1.0,
            "evaporation_efficiency": 1.0,
            "electric_max_thermal_mw": [0.0, 1e4, 4e5],
            "electric_cop": 1.0,
            "gas_max_thermal_mw": 0.0,
            "max_product_temp_c": 1e7,
            "thermal_resistance_c_per_mw": 1.0,
        },
    }
    r1b = optimize_industrial_plant_portfolio(p1b)
    lp1b = _solve_portfolio_highs_lp(p1b)
    assert abs(r1b["kpis"]["optimized_cost_eur"] - lp1b) < 1e-9
    assert r1b["kpis"]["optimized_cost_eur"] <= r1b["kpis"]["baseline_cost_eur"] + 1e-12
    assert r1b["kpis"]["moisture_spec_met"] is True

    # Counterexample 1C: normal prices [500, -4e-10, -10] -> must not drop -4e-10 step or fake gap=0
    p1c: dict[str, Any] = {
        "electricity_prices_eur_per_mwh": [500.0, -4e-10, -10.0],
        "gas_prices_eur_per_mwh": [500.0, 500.0, 500.0],
        "dt_h": 1.0,
        "feeder_cap_mw": [50.0, 50.0, 100.0],
        "tmp": {
            "pulp_draw_adt_per_h": [0.0, 0.0, 50.0],
            "specific_energy_mwh_per_adt": 1.0,
            "min_refiner_load_mw": 0.0,
            "max_refiner_load_mw": 100.0,
            "chest_min_adt": 0.0,
            "chest_max_adt": 100.0,
            "chest_initial_adt": 50.0,
            "chest_terminal_target_adt": 50.0,
            "retention_alpha": 1.0,
        },
        "kiln": {
            "dry_mass_tonnes": 100.0,
            "initial_moisture": 0.50,
            "critical_moisture": 0.25,
            "equilibrium_moisture": 0.05,
            "target_final_moisture": 0.40,
            "latent_heat_mwh_per_tonne": 1.0,
            "evaporation_efficiency": 1.0,
            "electric_max_thermal_mw": [0.0, 50.0, 80.0],
            "electric_cop": 1.0,
            "gas_max_thermal_mw": 0.0,
            "max_product_temp_c": 500.0,
            "thermal_resistance_c_per_mw": 1.0,
        },
    }
    r1c = optimize_industrial_plant_portfolio(p1c)
    lp1c = _solve_portfolio_highs_lp(p1c)
    err1c = abs(r1c["kpis"]["optimized_cost_eur"] - lp1c)
    assert err1c < 1e-12
    assert r1c["duality_gap_bound_eur"] >= 0.0
    assert (
        r1c["kpis"]["optimized_cost_eur"] - lp1c <= r1c["duality_gap_bound_eur"] + 1e-12
    )

    # Counterexample 1D: small-scale tariffs < 1e-12 (unfloored price_scale)
    p1d: dict[str, Any] = {
        "electricity_prices_eur_per_mwh": [1e-13, 8e-13],
        "gas_prices_eur_per_mwh": [1e-12, 1e-12],
        "dt_h": 1.0,
        "feeder_cap_mw": [10.0, 10.0],
        "tmp": {
            "pulp_draw_adt_per_h": 5.0,
            "specific_energy_mwh_per_adt": 1.0,
            "min_refiner_load_mw": 0.0,
            "max_refiner_load_mw": 10.0,
            "chest_min_adt": 0.0,
            "chest_max_adt": 10.0,
            "chest_initial_adt": 5.0,
            "chest_terminal_target_adt": 5.0,
            "retention_alpha": 1.0,
        },
        "kiln": {
            "dry_mass_tonnes": 40.0,
            "initial_moisture": 0.50,
            "critical_moisture": 0.25,
            "equilibrium_moisture": 0.05,
            "target_final_moisture": 0.40,
            "latent_heat_mwh_per_tonne": 1.0,
            "evaporation_efficiency": 1.0,
            "electric_max_thermal_mw": [8.0, 8.0],
            "electric_cop": [2.0, 1.0],
            "gas_max_thermal_mw": 0.0,
            "max_product_temp_c": 200.0,
            "thermal_resistance_c_per_mw": 10.0,
        },
    }
    r1d = optimize_industrial_plant_portfolio(p1d)
    lp1d = _solve_portfolio_highs_lp(p1d)
    assert lp1d == pytest.approx(2.6e-12, rel=1e-12)
    assert r1d["kpis"]["optimized_cost_eur"] == pytest.approx(lp1d, rel=1e-12)
    assert r1d["kpis"]["moisture_spec_met"] is True

    # Counterexample 2: small-alpha large dual multiplier lam* ~ 1e17 (exceeds 2^40 * 10)
    p2: dict[str, Any] = {
        "electricity_prices_eur_per_mwh": [10.0] * 5,
        "gas_prices_eur_per_mwh": [1e20] * 5,
        "dt_h": 1.0,
        "feeder_cap_mw": [1e15, 1e15, 1e15, 1e15, 5.0],
        "tmp": {
            "pulp_draw_adt_per_h": [0.0, 0.0, 0.0, 0.0, 5.0],
            "specific_energy_mwh_per_adt": 1.0,
            "min_refiner_load_mw": 0.0,
            "max_refiner_load_mw": [1e15, 0.0, 0.0, 0.0, 5.0],
            "chest_min_adt": 0.0,
            "chest_max_adt": 1e15,
            "chest_initial_adt": 0.0,
            "chest_terminal_min_adt": 0.0,
            "retention_alpha": 1e-4,
        },
        "kiln": {
            "dry_mass_tonnes": 0.1,
            "initial_moisture": 0.50,
            "critical_moisture": 0.25,
            "equilibrium_moisture": 0.05,
            "target_final_moisture": 0.40,
            "latent_heat_mwh_per_tonne": 1.0,
            "evaporation_efficiency": 1.0,
            "electric_max_thermal_mw": [0.0, 0.0, 0.0, 0.0, 1.0],
            "electric_cop": 1.0,
            "gas_max_thermal_mw": 0.0,
            "max_product_temp_c": 200.0,
            "thermal_resistance_c_per_mw": 10.0,
        },
    }
    r2 = optimize_industrial_plant_portfolio(p2)
    assert r2["kiln"]["optimized"]["total_thermal_mwh"] == pytest.approx(0.01, rel=1e-9)
    assert r2["kpis"]["moisture_spec_met"] is True
    assert r2["kpis"]["feeder_cap_met"] is True
    # Exact analytical optimum: 0.01 / (1e-4)^4 * 10 + 5.0 * 10 = 1e15 + 50 EUR
    assert r2["kpis"]["optimized_cost_eur"] == pytest.approx(1e15 + 50.0, rel=1e-12)
    assert r2["lagrange_multiplier_eur_per_mwh_th"] == pytest.approx(1e17, rel=1e-12)


def test_kiln_cumulative_effort_equals_exact_fsum_of_increments() -> None:
    # The running effort must equal the correctly rounded sum of all past
    # increments (math.fsum), not a drifting float accumulation. Widely spread
    # magnitudes make naive summation diverge from fsum.
    rng = random.Random(357)
    powers = [
        0.0
        if rng.random() < 0.1
        else rng.uniform(0.0, 1.0) * 10.0 ** rng.randint(-6, 3)
        for _ in range(3000)
    ]
    dt_h, dry_mass, h_fg, eta = 0.25, 7.0, 0.627, 0.92
    sim = simulate_kiln_moisture_kinetics(
        {
            "thermal_power_mw": powers,
            "dt_h": dt_h,
            "dry_mass_tonnes": dry_mass,
            "latent_heat_mwh_per_tonne": h_fg,
            "evaporation_efficiency": eta,
        }
    )
    effort_per_mwh = eta / (dry_mass * h_fg)
    increments = [q * dt_h * effort_per_mwh for q in powers]
    expected = [0.0] + [math.fsum(increments[: t + 1]) for t in range(len(powers))]
    assert sim["cumulative_drying_effort"] == expected
