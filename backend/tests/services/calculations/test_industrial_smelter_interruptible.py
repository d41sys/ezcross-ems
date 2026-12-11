"""Unit, physics, LP/MILP cross-check, fuzz, and annual stress tests for
industrial_smelter_interruptible.py.
"""

from __future__ import annotations

import ast
import copy
import math
import random
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from scipy.integrate import solve_ivp  # type: ignore[import-untyped]
from scipy.optimize import (  # type: ignore[import-untyped]
    Bounds,
    LinearConstraint,
    linprog,
    milp,
)

from app.services.calculations import industrial_smelter_interruptible as mod
from app.services.calculations.industrial_smelter_interruptible import (
    evaluate_industrial_interruptible_portfolio,
    evaluate_potline_reserve_headroom_and_freezeout,
    optimize_eaf_batch_schedule,
    optimize_potline_virtual_battery_dispatch,
    simulate_potline_thermal_balance,
)

# ---------------------------------------------------------------------------
# 1. AST Purity, Stdlib-Only Imports, and Zero Bare sum() Guard
# ---------------------------------------------------------------------------


def test_module_ast_purity_stdlib_only_and_no_bare_sum() -> None:
    module_path = Path(mod.__file__ or "")
    source = module_path.read_text(encoding="utf-8")
    tree = ast.parse(source)

    allowed_imports = {
        "__future__",
        "collections.abc",
        "dataclasses",
        "heapq",
        "math",
        "typing",
    }
    forbidden_calls = {"sum", "open", "print", "eval", "exec", "__import__"}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name in allowed_imports, f"Disallowed import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            mod_name = node.module or ""
            assert mod_name in allowed_imports, f"Disallowed import-from: {mod_name}"
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                assert node.func.id not in forbidden_calls, (
                    f"Forbidden call '{node.func.id}' at line {node.lineno}"
                )


# ---------------------------------------------------------------------------
# 2. Potline Thermal ODE vs scipy.integrate.solve_ivp (DOP853)
# ---------------------------------------------------------------------------


def _potline_q_net_independent(
    potline: dict[str, float | int],
    power_ac_mw: float,
) -> float:
    n_pots = int(potline["n_pots"])
    r_pot = float(potline["pot_resistance_ohm"])
    e_emf = float(potline["back_emf_v"])
    eta_rect = float(potline["rectifier_efficiency"])
    eta_ce = float(potline["current_efficiency"])
    dh_mwh_per_t = float(potline["reaction_enthalpy_mwh_per_t_al"])

    if power_ac_mw <= 0.0:
        return 0.0
    p_dc_pot_w = (power_ac_mw * eta_rect * 1e6) / n_pots
    current_a = (-e_emf + math.sqrt(e_emf * e_emf + 4.0 * r_pot * p_dc_pot_w)) / (
        2.0 * r_pot
    )
    p_dc_mw = n_pots * (e_emf * current_a + r_pot * current_a * current_a) * 1e-6
    m_al_t_per_h = (
        n_pots * eta_ce * (26.9815385 * 1e-3 / (3.0 * 96485.33212)) * current_a * 3.6
    )
    q_rxn_mw = m_al_t_per_h * dh_mwh_per_t
    return p_dc_mw - q_rxn_mw


def test_potline_thermal_ode_matches_dop853_under_varying_power_and_dt() -> None:
    potline: dict[str, float | int] = {
        "n_pots": 220,
        "pot_resistance_ohm": 7.2e-6,
        "back_emf_v": 1.78,
        "rectifier_efficiency": 0.978,
        "current_efficiency": 0.945,
        "reaction_enthalpy_mwh_per_t_al": 6.34,
        "thermal_capacitance_mwh_per_c": 13.5,
        "heat_loss_ua_mw_per_c": 0.175,
        "t_freeze_c": 940.0,
        "t_max_c": 980.0,
        "nominal_power_mw": 300.0,
        "min_power_mw": 210.0,
        "max_power_mw": 345.0,
    }
    powers = [300.0, 230.0, 0.0, 340.0, 315.0, 250.0, 290.0, 330.0]
    ambients = [20.0, 15.0, -5.0, 0.0, 10.0, 25.0, 30.0, 18.0]
    dts = [0.25, 0.5, 0.75, 1.0, 1.5, 0.5, 2.0, 0.25]
    t_init = 962.5

    res = simulate_potline_thermal_balance(
        {
            "potline": potline,
            "initial_bath_temp_c": t_init,
            "power_ac_mw": powers,
            "ambient_temp_c": ambients,
            "dt_hours": dts,
        }
    )

    c_th = float(potline["thermal_capacitance_mwh_per_c"])
    ua = float(potline["heat_loss_ua_mw_per_c"])
    t_ref = t_init
    for idx, (p_mw, t_amb, dt) in enumerate(zip(powers, ambients, dts, strict=True)):
        q_net = _potline_q_net_independent(potline, p_mw)

        def rhs(_t: float, y: Any, q: float = q_net, ta: float = t_amb) -> list[float]:
            return [(q - ua * (float(y[0]) - ta)) / c_th]

        sol = solve_ivp(
            rhs,
            (0.0, dt),
            [t_ref],
            method="DOP853",
            rtol=1e-12,
            atol=1e-13,
        )
        assert sol.success
        t_ref = float(sol.y[0, -1])
        assert abs(res["bath_temp_c"][idx + 1] - t_ref) < 1e-7

        # Exact energy conservation check over every step
        d_stored = c_th * (res["bath_temp_c"][idx + 1] - res["bath_temp_c"][idx]) / dt
        assert (
            abs(
                (res["net_thermal_input_mw"][idx] - res["heat_loss_mw"][idx]) - d_stored
            )
            < 1e-10
        )

    # Roundtrip check with line_current_ka input mode
    res_from_i = simulate_potline_thermal_balance(
        {
            "potline": potline,
            "initial_bath_temp_c": t_init,
            "line_current_ka": res["line_current_ka"],
            "ambient_temp_c": ambients,
            "dt_hours": dts,
        }
    )
    for t_a, t_b in zip(res["bath_temp_c"], res_from_i["bath_temp_c"], strict=True):
        assert abs(t_a - t_b) < 1e-10

    # Industrial Hall-Heroult specific energy should be realistic (~12-16 MWh/t Al)
    spec_e = res["specific_energy_mwh_per_t_al"]
    assert spec_e is not None
    assert 11.0 < spec_e < 16.5


def test_potline_thermal_adiabatic_and_zero_gamma_limits() -> None:
    # Adiabatic limit UA == 0
    res_ad = simulate_potline_thermal_balance(
        {
            "heat_loss_ua_mw_per_c": 0.0,
            "thermal_capacitance_mwh_per_c": 10.0,
            "initial_bath_temp_c": 950.0,
            "power_ac_mw": [285.0, 0.0],
            "dt_hours": [0.5, 1.0],
        }
    )
    assert res_ad["equilibrium_temp_c"] is None
    assert res_ad["thermal_time_constant_hours"] is None
    # Zero power at UA == 0 keeps temperature constant
    assert abs(res_ad["bath_temp_c"][2] - res_ad["bath_temp_c"][1]) < 1e-12

    # Quasi-steady-state zero-gamma limit (UA * dt / C_th >= 700)
    res_zg = simulate_potline_thermal_balance(
        {
            "heat_loss_ua_mw_per_c": 1000.0,
            "thermal_capacitance_mwh_per_c": 1.0,
            "initial_bath_temp_c": 960.0,
            "ambient_temp_c": 25.0,
            "power_ac_mw": [285.0],
            "dt_hours": [1.0],
        }
    )
    expected_eq = 25.0 + res_zg["net_thermal_input_mw"][0] / 1000.0
    assert abs(res_zg["bath_temp_c"][1] - expected_eq) < 1e-12
    assert res_zg["specific_energy_mwh_per_t_al"] is not None

    # Zero total aluminum production returns specific_energy = None
    res_zero = simulate_potline_thermal_balance(
        {"power_ac_mw": [0.0, 0.0], "initial_bath_temp_c": 960.0}
    )
    assert res_zero["specific_energy_mwh_per_t_al"] is None


# ---------------------------------------------------------------------------
# 3. Closed-Form Freeze-Out, Recovery, and ENTSO-E Reserve Headroom
# ---------------------------------------------------------------------------


def test_potline_freezeout_recovery_and_entsoe_reserve_headroom_exact() -> None:
    potline = {
        "n_pots": 200,
        "pot_resistance_ohm": 7.5e-6,
        "back_emf_v": 1.75,
        "rectifier_efficiency": 0.975,
        "current_efficiency": 0.94,
        "reaction_enthalpy_mwh_per_t_al": 6.34,
        "thermal_capacitance_mwh_per_c": 14.0,
        "heat_loss_ua_mw_per_c": 0.16,
        "t_freeze_c": 940.0,
        "t_max_c": 980.0,
        "nominal_power_mw": 285.0,
        "min_power_mw": 180.0,
        "max_power_mw": 340.0,
        "ramp_rate_mw_per_min": 80.0,
    }
    res = evaluate_potline_reserve_headroom_and_freezeout(
        {
            "potline": potline,
            "bath_temp_c": 960.0,
            "ambient_temp_c": 25.0,
            "operating_power_mw": 285.0,
            "shed_power_mw": 0.0,
            "post_event_temp_c": 945.0,
            "recovery_target_temp_c": 960.0,
            "recovery_power_mw": 340.0,
        }
    )

    fo = res["freeze_out"]
    assert fo["freeze_out_reachable"] is True
    t_freeze_h = fo["max_safe_trip_duration_hours"]
    assert t_freeze_h is not None and 0.5 < t_freeze_h < 5.0
    assert abs(fo["max_safe_trip_duration_minutes"] - 60.0 * t_freeze_h) < 1e-12

    # Simulate exact freeze-out duration -> bath must land right on t_freeze_c
    sim_fo = simulate_potline_thermal_balance(
        {
            "potline": potline,
            "initial_bath_temp_c": 960.0,
            "ambient_temp_c": 25.0,
            "power_ac_mw": [0.0],
            "dt_hours": [t_freeze_h],
        }
    )
    assert abs(sim_fo["bath_temp_c"][-1] - 940.0) < 1e-9

    # Simulate exact recovery duration -> bath must land right on recovery_target_temp_c
    rec = res["thermal_recovery"]
    assert rec["recovery_feasible"] is True
    t_rec_h = rec["recovery_duration_hours"]
    assert t_rec_h is not None and t_rec_h > 0.0
    sim_rec = simulate_potline_thermal_balance(
        {
            "potline": potline,
            "initial_bath_temp_c": 945.0,
            "ambient_temp_c": 25.0,
            "power_ac_mw": [340.0],
            "dt_hours": [t_rec_h],
        }
    )
    assert abs(sim_rec["bath_temp_c"][-1] - 960.0) < 1e-9
    assert abs(rec["recovery_energy_mwh"] - 340.0 * t_rec_h) < 1e-9
    assert (
        abs(rec["incremental_recovery_energy_mwh"] - (340.0 - 285.0) * t_rec_h) < 1e-9
    )

    # Verify ENTSO-E FCR, aFRR, mFRR thermal & ramp safety by forward simulation
    for prod_name in ("fcr", "afrr", "mfrr"):
        hr = res["reserve_headroom"][prod_name]
        del_h = hr["delivery_duration_hours"]
        p_up = 285.0 - hr["upward_mw"]
        p_down = 285.0 + hr["downward_mw"]
        assert hr["symmetric_mw"] == min(hr["upward_mw"], hr["downward_mw"])
        assert hr["upward_mw"] <= hr["ramp_limited_mw"] + 1e-12
        assert hr["downward_mw"] <= hr["ramp_limited_mw"] + 1e-12

        sim_up = simulate_potline_thermal_balance(
            {
                "potline": potline,
                "initial_bath_temp_c": 960.0,
                "ambient_temp_c": 25.0,
                "power_ac_mw": [p_up],
                "dt_hours": [del_h],
            }
        )
        assert sim_up["bath_temp_c"][-1] >= 940.0 - 1e-9

        sim_down = simulate_potline_thermal_balance(
            {
                "potline": potline,
                "initial_bath_temp_c": 960.0,
                "ambient_temp_c": 25.0,
                "power_ac_mw": [p_down],
                "dt_hours": [del_h],
            }
        )
        assert sim_down["bath_temp_c"][-1] <= 980.0 + 1e-9

    # Verify FCR is ramp-limited at 80 MW/min * 0.5 min = 40 MW
    assert abs(res["reserve_headroom"]["fcr"]["ramp_limited_mw"] - 40.0) < 1e-12
    assert res["reserve_headroom"]["fcr"]["symmetric_mw"] <= 40.0 + 1e-12


def test_potline_headroom_edge_branches() -> None:
    # Already below freeze-out, unreachable freeze-out, adiabatic, infeasible recovery, custom product
    res_frozen = evaluate_potline_reserve_headroom_and_freezeout(
        {
            "bath_temp_c": 938.0,
            "t_freeze_c": 940.0,
            "post_event_temp_c": 965.0,
            "recovery_target_temp_c": 960.0,
            "reserve_products": {
                "custom_ffr": {
                    "delivery_duration_hours": 2.0,
                    "full_activation_time_seconds": 600.0,
                }
            },
        }
    )
    assert res_frozen["freeze_out"]["max_safe_trip_duration_hours"] == 0.0
    assert res_frozen["thermal_recovery"]["recovery_duration_hours"] == 0.0
    assert res_frozen["reserve_headroom"]["custom_ffr"]["upward_mw"] == 0.0

    # High shed power -> freeze-out never reachable
    res_safe = evaluate_potline_reserve_headroom_and_freezeout(
        {
            "bath_temp_c": 960.0,
            "shed_power_mw": 285.0,
            "post_event_temp_c": 945.0,
            "recovery_target_temp_c": 979.0,
            "recovery_power_mw": 100.0,
        }
    )
    assert res_safe["freeze_out"]["freeze_out_reachable"] is False
    assert res_safe["freeze_out"]["max_safe_trip_duration_hours"] is None
    assert res_safe["thermal_recovery"]["recovery_feasible"] is False
    assert res_safe["thermal_recovery"]["recovery_duration_hours"] is None

    # Adiabatic UA == 0 branches (positive recovery, zero-power infeasible recovery, cooling impossible)
    res_ad = evaluate_potline_reserve_headroom_and_freezeout(
        {
            "heat_loss_ua_mw_per_c": 0.0,
            "bath_temp_c": 960.0,
            "shed_power_mw": 0.0,
            "post_event_temp_c": 950.0,
            "recovery_target_temp_c": 960.0,
            "recovery_power_mw": 300.0,
        }
    )
    assert res_ad["freeze_out"]["freeze_out_reachable"] is False
    assert res_ad["thermal_recovery"]["recovery_feasible"] is True
    assert (res_ad["thermal_recovery"]["recovery_duration_hours"] or 0.0) > 0.0

    res_ad_infeas = evaluate_potline_reserve_headroom_and_freezeout(
        {
            "heat_loss_ua_mw_per_c": 0.0,
            "bath_temp_c": 960.0,
            "shed_power_mw": 5.0,  # tiny current near endothermic dip (Q_net < 0)
            "post_event_temp_c": 950.0,
            "recovery_target_temp_c": 960.0,
            "recovery_power_mw": 0.0,
        }
    )
    assert res_ad_infeas["thermal_recovery"]["recovery_feasible"] is False
    assert res_ad_infeas["freeze_out"]["freeze_out_reachable"] is True

    # Thermal-limited headroom check (tight envelope so thermal cap binds before power cap)
    res_tight = evaluate_potline_reserve_headroom_and_freezeout(
        {
            "bath_temp_c": 941.0,
            "t_freeze_c": 940.0,
            "t_max_c": 942.0,
            "operating_power_mw": 285.0,
            "min_power_mw": 0.0,
            "max_power_mw": 350.0,
            "thermal_capacitance_mwh_per_c": 5.0,
            "heat_loss_ua_mw_per_c": 0.16,
            "ramp_rate_mw_per_min": 500.0,
            "reserve_products": {
                "long_mfrr": {
                    "delivery_duration_hours": 1.0,
                    "full_activation_time_seconds": 900.0,
                }
            },
        }
    )
    hr_tight = res_tight["reserve_headroom"]["long_mfrr"]
    assert 0.0 <= hr_tight["upward_mw"] < 285.0
    assert 0.0 <= hr_tight["downward_mw"] < 65.0

    # Superheat already violated at operating power
    res_hot = evaluate_potline_reserve_headroom_and_freezeout(
        {
            "bath_temp_c": 985.0,
            "t_freeze_c": 940.0,
            "t_max_c": 980.0,
        }
    )
    assert res_hot["reserve_headroom"]["mfrr"]["downward_mw"] == 0.0


# ---------------------------------------------------------------------------
# 4. Exact Potline Slope Trick DP vs Dense scipy.optimize.linprog (HiGHS)
# ---------------------------------------------------------------------------


def _solve_potline_dense_lp_reference(payload: dict[str, Any]) -> float:
    """Completely independent dense LP formulation solved with HiGHS."""
    res_meta = optimize_potline_virtual_battery_dispatch(payload)
    beta = float(res_meta["linearized_model"]["thermal_gain_mw_th_per_mw_ac"])
    q0 = float(res_meta["linearized_model"]["thermal_intercept_mw_th"])

    pot = payload.get("potline", payload)
    c_th = float(pot.get("thermal_capacitance_mwh_per_c", 14.0))
    ua = float(pot.get("heat_loss_ua_mw_per_c", 0.156))
    t_freeze = float(pot.get("t_freeze_c", 940.0))
    t_max_pot = float(pot.get("t_max_c", 980.0))
    p_nom_def = float(pot.get("nominal_power_mw", 285.0))
    p_min_def = float(pot.get("min_power_mw", 0.75 * p_nom_def))
    p_max_def = float(pot.get("max_power_mw", 1.15 * p_nom_def))
    ramp_def = float(pot.get("ramp_rate_mw_per_min", 120.0))

    prices = [float(x) for x in payload["electricity_prices_eur_per_mwh"]]
    n = len(prices)

    def _ser(key: str, default: float) -> list[float]:
        val = payload.get(key, default)
        if isinstance(val, (list, tuple)):
            return [float(x) for x in val]
        return [float(val)] * n

    dts = _ser("dt_hours", 1.0)
    ambs = _ser("ambient_temp_c", 25.0)
    p_mins = _ser("min_power_mw", p_min_def)
    p_maxs = _ser("max_power_mw", p_max_def)
    p_noms = _ser("nominal_power_mw", p_nom_def)
    curts = _ser("production_opportunity_cost_eur_per_mwh", 0.0)
    boosts = _ser("overcurrent_wear_cost_eur_per_mwh", 0.0)
    fcr_p = _ser("fcr_capacity_price_eur_per_mw_h", 0.0)
    up_p = _ser("mfrr_up_capacity_price_eur_per_mw_h", 0.0)
    dn_p = _ser("mfrr_down_capacity_price_eur_per_mw_h", 0.0)
    cap_fcr = _ser("fcr_max_mw", min(ramp_def * 0.5, 0.5 * (p_max_def - p_min_def)))
    cap_up = _ser("mfrr_up_max_mw", p_max_def - p_min_def)
    cap_dn = _ser("mfrr_down_max_mw", p_max_def - p_min_def)

    t_init = float(payload.get("initial_bath_temp_c", 960.0))
    margin = float(payload.get("thermal_reserve_margin_c", 0.0))
    t_min_env = float(payload.get("t_min_c", t_freeze)) + margin
    t_max_env = float(payload.get("t_max_c", t_max_pot)) - margin
    t_term_min = float(payload.get("terminal_bath_temp_min_c", t_min_env))
    t_term_max = float(payload.get("terminal_bath_temp_max_c", t_max_env))

    gamma_ov = payload.get("thermal_retention_override")
    gamma_ov_list: list[float] | None = None
    if gamma_ov is not None:
        gamma_ov_list = (
            [float(x) for x in gamma_ov]
            if isinstance(gamma_ov, (list, tuple))
            else [float(gamma_ov)] * n
        )

    # Variables per step t (7*n total):
    # 0: P_t, 1: curt_t, 2: boost_t, 3: r_fcr_t, 4: r_up_t, 5: r_dn_t, 6: T_{t+1}
    n_vars = 7 * n
    c = np.zeros(n_vars, dtype=np.float64)
    bounds: list[tuple[float | None, float | None]] = [(0.0, None)] * n_vars
    a_eq_rows: list[np.ndarray] = []
    b_eq: list[float] = []
    a_ub_rows: list[np.ndarray] = []
    b_ub: list[float] = []

    for t in range(n):
        idx = 7 * t
        dt = dts[t]
        c[idx + 0] = prices[t] * dt
        c[idx + 1] = curts[t] * dt
        c[idx + 2] = boosts[t] * dt
        c[idx + 3] = -fcr_p[t] * dt
        c[idx + 4] = -up_p[t] * dt
        c[idx + 5] = -dn_p[t] * dt
        c[idx + 6] = 0.0

        bounds[idx + 0] = (p_mins[t], p_maxs[t])
        bounds[idx + 1] = (0.0, None)
        bounds[idx + 2] = (0.0, None)
        bounds[idx + 3] = (0.0, cap_fcr[t])
        bounds[idx + 4] = (0.0, cap_up[t])
        bounds[idx + 5] = (0.0, cap_dn[t])
        if t == n - 1:
            bounds[idx + 6] = (t_term_min - t_init, t_term_max - t_init)
        else:
            bounds[idx + 6] = (t_min_env - t_init, t_max_env - t_init)

        # curt_t >= p_nom - P_t  ->  -P_t - curt_t <= -p_nom
        row_c = np.zeros(n_vars, dtype=np.float64)
        row_c[idx + 0] = -1.0
        row_c[idx + 1] = -1.0
        a_ub_rows.append(row_c)
        b_ub.append(-p_noms[t])

        # boost_t >= P_t - p_nom -> P_t - boost_t <= p_nom
        row_b = np.zeros(n_vars, dtype=np.float64)
        row_b[idx + 0] = 1.0
        row_b[idx + 2] = -1.0
        a_ub_rows.append(row_b)
        b_ub.append(p_noms[t])

        # r_fcr + r_up <= P_t - p_min -> -P_t + r_fcr + r_up <= -p_min
        row_u = np.zeros(n_vars, dtype=np.float64)
        row_u[idx + 0] = -1.0
        row_u[idx + 3] = 1.0
        row_u[idx + 4] = 1.0
        a_ub_rows.append(row_u)
        b_ub.append(-p_mins[t])

        # r_fcr + r_dn <= p_max - P_t -> P_t + r_fcr + r_dn <= p_max
        row_d = np.zeros(n_vars, dtype=np.float64)
        row_d[idx + 0] = 1.0
        row_d[idx + 3] = 1.0
        row_d[idx + 5] = 1.0
        a_ub_rows.append(row_d)
        b_ub.append(p_maxs[t])

        # Thermal dynamics: T_{t+1} - gamma * T_t - kappa * P_t = drift
        if ua == 0.0:
            gamma, phi, h = 1.0, 0.0, dt / c_th
        else:
            x = ua * dt / c_th
            if x >= 700.0:
                gamma, phi, h = 0.0, 1.0, 1.0 / ua
            else:
                phi = -math.expm1(-x)
                gamma = math.exp(-x)
                h = phi / ua
        if gamma_ov_list is not None:
            gamma = gamma_ov_list[t]
            phi = 1.0 - gamma
            h = phi / ua if (ua > 0.0 and phi > 0.0) else dt / c_th

        drift = phi * (ambs[t] - t_init) + h * q0
        kappa = h * beta
        row_eq = np.zeros(n_vars, dtype=np.float64)
        row_eq[idx + 6] = 1.0
        row_eq[idx + 0] = -kappa
        if t > 0:
            row_eq[7 * (t - 1) + 6] = -gamma
        b_eq.append(drift)
        a_eq_rows.append(row_eq)

    lp_res = linprog(
        c,
        A_ub=np.vstack(a_ub_rows),
        b_ub=np.array(b_ub, dtype=np.float64),
        A_eq=np.vstack(a_eq_rows),
        b_eq=np.array(b_eq, dtype=np.float64),
        bounds=bounds,
        method="highs",
        options={
            "primal_feasibility_tolerance": 1e-10,
            "dual_feasibility_tolerance": 1e-10,
            "presolve": False,
        },
    )
    assert lp_res.success, f"Reference HiGHS LP failed: {lp_res.message}"
    return math.fsum(float(c[i]) * float(lp_res.x[i]) for i in range(n_vars))


def test_potline_slope_trick_matches_highs_lp_across_100_randomized_trials() -> None:
    rng = random.Random(3162026)

    for trial in range(100):
        horizon = rng.randint(6, 24)
        p_nom = rng.uniform(180.0, 340.0)
        p_min = p_nom * rng.uniform(0.65, 0.85)
        p_max = p_nom * rng.uniform(1.10, 1.25)
        c_th = rng.uniform(6.0, 22.0)

        # Mix of normal UA, adiabatic UA == 0, and exact gamma == 0 trials
        mode = trial % 10
        if mode == 0:
            ua = 0.0
        else:
            ua = rng.uniform(0.10, 0.25)

        t_amb_base = rng.uniform(-15.0, 35.0)
        potline: dict[str, Any] = {
            "n_pots": rng.randint(150, 260),
            "pot_resistance_ohm": rng.uniform(6.0e-6, 9.0e-6),
            "back_emf_v": rng.uniform(1.65, 1.85),
            "rectifier_efficiency": rng.uniform(0.95, 0.99),
            "current_efficiency": rng.uniform(0.90, 0.96),
            "reaction_enthalpy_mwh_per_t_al": 6.34,
            "thermal_capacitance_mwh_per_c": c_th,
            "heat_loss_ua_mw_per_c": ua,
            "t_freeze_c": 940.0,
            "t_max_c": 980.0,
            "nominal_power_mw": p_nom,
            "min_power_mw": p_min,
            "max_power_mw": p_max,
            "ramp_rate_mw_per_min": rng.uniform(40.0, 200.0),
        }

        # Pick feasible ambient temperature so nominal power sits nicely inside [945, 975]
        sim_check = simulate_potline_thermal_balance(
            {
                "potline": potline,
                "initial_bath_temp_c": 960.0,
                "ambient_temp_c": t_amb_base,
                "power_ac_mw": [p_nom],
                "dt_hours": [1.0],
            }
        )
        q_nom = float(sim_check["net_thermal_input_mw"][0])
        if ua > 0.0:
            # Set ua so equilibrium at p_nom is near 960 C
            ua = q_nom / (960.0 - t_amb_base)
            potline["heat_loss_ua_mw_per_c"] = ua

        # Variable dt_hours including 15-min, 30-min, 1h, 2h
        dts = [rng.choice([0.25, 0.5, 1.0, 1.5, 2.0]) for _ in range(horizon)]
        ambs = [t_amb_base + rng.uniform(-4.0, 4.0) for _ in range(horizon)]

        # Include negative EPEX prices, tied prices, and spikes
        if mode == 1:
            base_p = rng.uniform(-30.0, 80.0)
            prices = [
                base_p if i % 3 != 0 else base_p + rng.uniform(-50.0, 100.0)
                for i in range(horizon)
            ]
        else:
            prices = [rng.uniform(-60.0, 220.0) for _ in range(horizon)]

        payload: dict[str, Any] = {
            "potline": potline,
            "electricity_prices_eur_per_mwh": prices,
            "dt_hours": dts,
            "ambient_temp_c": ambs,
            "initial_bath_temp_c": rng.uniform(952.0, 968.0),
            "t_min_c": 942.0,
            "t_max_c": 978.0,
            "production_opportunity_cost_eur_per_mwh": [
                rng.uniform(0.0, 35.0) for _ in range(horizon)
            ],
            "overcurrent_wear_cost_eur_per_mwh": [
                rng.uniform(0.0, 25.0) for _ in range(horizon)
            ],
            "fcr_capacity_price_eur_per_mw_h": [
                rng.uniform(0.0, 40.0) for _ in range(horizon)
            ],
            "mfrr_up_capacity_price_eur_per_mw_h": [
                rng.uniform(0.0, 30.0) for _ in range(horizon)
            ],
            "mfrr_down_capacity_price_eur_per_mw_h": [
                rng.uniform(0.0, 25.0) for _ in range(horizon)
            ],
            "fcr_max_mw": rng.uniform(5.0, 0.5 * (p_max - p_min)),
            "mfrr_up_max_mw": rng.uniform(5.0, p_max - p_min),
            "mfrr_down_max_mw": rng.uniform(5.0, p_max - p_min),
            "grid_carbon_intensity_kg_per_mwh": [
                0.0 if pr < 0.0 else rng.uniform(100.0, 450.0) for pr in prices
            ],
        }

        if mode == 2:
            # Exact gamma == 0 mixed steps (first, middle, last)
            ov = [rng.uniform(0.5, 0.98) for _ in range(horizon)]
            ov[0] = 0.0
            ov[horizon // 2] = 0.0
            ov[-1] = 0.0
            payload["thermal_retention_override"] = ov
        elif mode == 3:
            # All steps gamma == 0
            payload["thermal_retention_override"] = 0.0
        elif mode == 4:
            # Very small gamma to force multiple renormalizations even on short horizon
            payload["thermal_retention_override"] = 0.02

        if mode in (5, 6) and ua > 0.0:
            # Tight terminal equality target reachable from nominal
            payload["terminal_bath_temp_min_c"] = 960.0
            payload["terminal_bath_temp_max_c"] = 960.0
        elif ua == 0.0:
            # Adiabatic heats up continuously: widen bounds so trajectory is feasible
            potline["t_freeze_c"] = 800.0
            potline["t_max_c"] = 1800.0
            payload["t_min_c"] = 850.0
            payload["t_max_c"] = 1750.0
            payload["initial_bath_temp_c"] = 960.0

        res = optimize_potline_virtual_battery_dispatch(payload)
        lp_obj = _solve_potline_dense_lp_reference(payload)

        opt_net = res["economics"]["optimized_net_cost_eur"]
        solver_obj = res["economics"]["solver_objective_eur"]
        base_net = res["economics"]["baseline_net_cost_eur"]
        base_same = res["economics"]["baseline_same_objective_cost_eur"]

        assert abs(opt_net - lp_obj) < 1e-9, (
            f"Trial {trial} (mode={mode}): DP={opt_net} vs HiGHS={lp_obj}, "
            f"diff={abs(opt_net - lp_obj)}"
        )
        assert abs(opt_net - lp_obj) / max(1.0, abs(lp_obj)) < 1e-12
        assert res["economics"]["dispatch_economics_parity_error_eur"] < 1e-9
        assert abs(solver_obj - opt_net) < 1e-9

        # Unconditional dominance against constant-power baseline
        assert opt_net <= base_same + 1e-9
        assert opt_net <= base_net + 1e-9

        # Verify bath temperature & terminal bounds
        temps = res["schedule"]["bath_temp_c"]
        t_lo = float(payload["t_min_c"])
        t_hi = float(payload["t_max_c"])
        for temp in temps[1:-1]:
            assert t_lo - 1e-8 <= temp <= t_hi + 1e-8
        term_lo = float(payload.get("terminal_bath_temp_min_c", t_lo))
        term_hi = float(payload.get("terminal_bath_temp_max_c", t_hi))
        assert term_lo - 1e-8 <= temps[-1] <= term_hi + 1e-8

        if mode in (2, 3):
            assert res["kpis"]["zero_gamma_steps"] > 0


def test_potline_slope_trick_renormalization_explicit() -> None:
    # 250 steps with gamma = 0.2 -> 0.2^250 ~ 1e-175 -> forces multiple renormalizations
    horizon = 250
    rng = random.Random(999)
    prices = [rng.uniform(-40.0, 150.0) for _ in range(horizon)]
    payload: dict[str, Any] = {
        "electricity_prices_eur_per_mwh": prices,
        "initial_bath_temp_c": 960.0,
        "t_min_c": 942.0,
        "t_max_c": 978.0,
        "thermal_retention_override": 0.2,
        "fcr_capacity_price_eur_per_mw_h": 15.0,
        "mfrr_up_capacity_price_eur_per_mw_h": 10.0,
        "mfrr_down_capacity_price_eur_per_mw_h": 8.0,
        "production_opportunity_cost_eur_per_mwh": 12.0,
        "overcurrent_wear_cost_eur_per_mwh": 8.0,
    }
    res = optimize_potline_virtual_battery_dispatch(payload)
    lp_obj = _solve_potline_dense_lp_reference(payload)
    assert res["kpis"]["renormalization_count"] >= 3
    opt_net = res["economics"]["optimized_net_cost_eur"]
    assert abs(opt_net - lp_obj) / max(1.0, abs(lp_obj)) < 1e-13
    assert res["economics"]["dispatch_economics_parity_error_eur"] < 1e-9
    assert opt_net <= res["economics"]["baseline_net_cost_eur"] + 1e-9

    # Moderate-scale renormalization stress verifying absolute < 1e-9 EUR parity vs HiGHS
    payload_abs: dict[str, Any] = {
        "electricity_prices_eur_per_mwh": [rng.uniform(-5.0, 12.0) for _ in range(120)],
        "dt_hours": 0.25,
        "initial_bath_temp_c": 960.0,
        "t_min_c": 942.0,
        "t_max_c": 978.0,
        "thermal_retention_override": 0.05,
        "fcr_capacity_price_eur_per_mw_h": 4.0,
        "mfrr_up_capacity_price_eur_per_mw_h": 3.0,
        "mfrr_down_capacity_price_eur_per_mw_h": 2.0,
    }
    res_abs = optimize_potline_virtual_battery_dispatch(payload_abs)
    lp_abs = _solve_potline_dense_lp_reference(payload_abs)
    assert res_abs["kpis"]["renormalization_count"] >= 3
    assert abs(res_abs["economics"]["optimized_net_cost_eur"] - lp_abs) < 1e-9
    assert res_abs["economics"]["dispatch_economics_parity_error_eur"] < 1e-9


def test_potline_dispatch_overrides_zero_band_and_off_nominal_bounds() -> None:
    # Explicit thermal gain & intercept overrides + zero-width power band + p_nom outside [p_min, p_max]
    res = optimize_potline_virtual_battery_dispatch(
        {
            "electricity_prices_eur_per_mwh": [50.0, 120.0, -20.0, 80.0],
            "dt_hours": 0.25,
            "initial_bath_temp_c": 945.0,
            "t_min_c": 940.0,
            "t_max_c": 980.0,
            "min_power_mw": [285.0, 295.0, 220.0, 250.0],
            "max_power_mw": [285.0, 310.0, 270.0, 310.0],
            "nominal_power_mw": 285.0,
            "production_opportunity_cost_eur_per_mwh": 10.0,
            "overcurrent_wear_cost_eur_per_mwh": 8.0,
            "thermal_gain_mw_th_per_mw_ac": 0.65,
            "thermal_intercept_mw_th": -39.0,
            "heat_loss_ua_mw_per_c": 0.0,
            "thermal_retention_override": [1.0, 0.99, 1.0, 1.0],
        }
    )
    assert res["economics"]["dispatch_economics_parity_error_eur"] < 1e-9
    assert (
        res["economics"]["optimized_net_cost_eur"]
        <= res["economics"]["baseline_net_cost_eur"] + 1e-9
    )
    assert abs(res["schedule"]["power_ac_mw"][0] - 285.0) < 1e-12


def test_potline_sub_renorm_gamma_below_1e_50_matches_highs_lp() -> None:
    # Regression for Defect 1: 0 < gamma < 1e-50 (x = UA * dt / C_th = 120 -> gamma = exp(-120))
    ua = 0.156
    c_th = ua / 120.0
    payload: dict[str, Any] = {
        "potline": {
            "heat_loss_ua_mw_per_c": ua,
            "thermal_capacitance_mwh_per_c": c_th,
            "nominal_power_mw": 285.0,
            "min_power_mw": 250.0,
            "max_power_mw": 310.0,
            "t_freeze_c": 940.0,
            "t_max_c": 980.0,
        },
        "electricity_prices_eur_per_mwh": [
            -40.0,
            120.0,
            60.0,
            -25.0,
            180.0,
            45.0,
            90.0,
            10.0,
        ],
        "dt_hours": 1.0,
        "initial_bath_temp_c": 960.0,
        "t_min_c": 940.0,
        "t_max_c": 980.0,
        "fcr_capacity_price_eur_per_mw_h": 14.0,
        "mfrr_up_capacity_price_eur_per_mw_h": 9.0,
        "mfrr_down_capacity_price_eur_per_mw_h": 7.0,
        "production_opportunity_cost_eur_per_mwh": 10.0,
        "overcurrent_wear_cost_eur_per_mwh": 8.0,
    }
    res = optimize_potline_virtual_battery_dispatch(payload)
    lp_obj = _solve_potline_dense_lp_reference(payload)
    opt_net = res["economics"]["optimized_net_cost_eur"]

    assert res["kpis"]["renormalization_count"] >= 1
    assert res["kpis"]["zero_gamma_steps"] == 0
    assert abs(opt_net - lp_obj) < 1e-9
    assert res["economics"]["dispatch_economics_parity_error_eur"] < 1e-9
    assert opt_net <= res["economics"]["baseline_net_cost_eur"] + 1e-9
    assert opt_net <= res["economics"]["baseline_same_objective_cost_eur"] + 1e-9


def test_potline_long_horizon_underflow_and_slope_overflow_retirement() -> None:
    # Regression for Defect 2a: T=8760, dt=1.0, tau=5h, all -100 EUR/MWh, non-binding [500, 1400] C
    ua = 0.156
    c_th_5h = ua * 5.0
    res_2a = optimize_potline_virtual_battery_dispatch(
        {
            "potline": {
                "heat_loss_ua_mw_per_c": ua,
                "thermal_capacitance_mwh_per_c": c_th_5h,
                "nominal_power_mw": 285.0,
                "min_power_mw": 250.0,
                "max_power_mw": 310.0,
                "t_freeze_c": 500.0,
                "t_max_c": 1400.0,
            },
            "electricity_prices_eur_per_mwh": [-100.0] * 8760,
            "dt_hours": 1.0,
            "initial_bath_temp_c": 960.0,
            "t_min_c": 500.0,
            "t_max_c": 1400.0,
        }
    )
    expected_2a = 310.0 * 1.0 * (-100.0) * 8760.0
    assert math.isfinite(res_2a["economics"]["solver_objective_eur"])
    assert abs(res_2a["economics"]["optimized_net_cost_eur"] - expected_2a) < 1e-6
    assert abs(res_2a["schedule"]["power_ac_mw"][0] - 310.0) < 1e-9
    assert all(abs(p - 310.0) < 1e-9 for p in res_2a["schedule"]["power_ac_mw"])
    assert (
        res_2a["economics"]["optimized_net_cost_eur"]
        <= res_2a["economics"]["baseline_net_cost_eur"] + 1e-9
    )
    assert res_2a["economics"]["dispatch_economics_parity_error_eur"] < 1e-7
    assert res_2a["kpis"]["renormalization_count"] >= 5

    # Regression for Defect 2b: T=14300, dt=0.25, [-400] + [50]*14299, thermal_gain=1e-6
    res_2b = optimize_potline_virtual_battery_dispatch(
        {
            "potline": {
                "heat_loss_ua_mw_per_c": ua,
                "thermal_capacitance_mwh_per_c": c_th_5h,
                "nominal_power_mw": 285.0,
                "min_power_mw": 250.0,
                "max_power_mw": 310.0,
                "t_freeze_c": 500.0,
                "t_max_c": 1400.0,
            },
            "electricity_prices_eur_per_mwh": [-400.0] + [50.0] * 14299,
            "dt_hours": 0.25,
            "initial_bath_temp_c": 960.0,
            "t_min_c": 500.0,
            "t_max_c": 1400.0,
            "thermal_gain_mw_th_per_mw_ac": 1e-6,
            "thermal_intercept_mw_th": 146.0,
        }
    )
    expected_2b = math.fsum((310.0 * 0.25 * (-400.0), 250.0 * 0.25 * 50.0 * 14299.0))
    assert math.isfinite(res_2b["economics"]["solver_objective_eur"])
    assert abs(res_2b["economics"]["optimized_net_cost_eur"] - expected_2b) < 1e-6
    assert abs(res_2b["schedule"]["power_ac_mw"][0] - 310.0) < 1e-9
    assert abs(res_2b["schedule"]["power_ac_mw"][-1] - 250.0) < 1e-9
    assert (
        res_2b["economics"]["optimized_net_cost_eur"]
        <= res_2b["economics"]["baseline_net_cost_eur"] + 1e-9
    )
    assert res_2b["economics"]["dispatch_economics_parity_error_eur"] < 1e-7


def test_potline_backward_envelope_equilibrium_boundary_regressions() -> None:
    # Probe linearized (beta, q0) for default potline parameters at ua = 0.156
    ua = 0.156
    probe = optimize_potline_virtual_battery_dispatch(
        {
            "potline": {"heat_loss_ua_mw_per_c": ua, "nominal_power_mw": 285.0},
            "electricity_prices_eur_per_mwh": [50.0],
        }
    )
    beta = float(probe["linearized_model"]["thermal_gain_mw_th_per_mw_ac"])
    q0 = float(probe["linearized_model"]["thermal_intercept_mw_th"])
    t_amb = 25.0
    t_eq_250 = t_amb + (q0 + beta * 250.0) / ua
    t_eq_285 = t_amb + (q0 + beta * 285.0) / ua
    t_eq_310 = t_amb + (q0 + beta * 310.0) / ua

    # Counterexample A: x in {10, 20, 38, 120, 690}, t_init = terminal_max = t_eq(250)
    for x_val in (10.0, 20.0, 38.0, 120.0, 690.0):
        payload_a: dict[str, Any] = {
            "potline": {
                "heat_loss_ua_mw_per_c": ua,
                "thermal_capacitance_mwh_per_c": ua / x_val,
                "nominal_power_mw": 285.0,
                "min_power_mw": 250.0,
                "max_power_mw": 310.0,
                "t_freeze_c": 800.0,
                "t_max_c": 1200.0,
            },
            "electricity_prices_eur_per_mwh": [-50.0] * 4,
            "dt_hours": 1.0,
            "ambient_temp_c": t_amb,
            "initial_bath_temp_c": t_eq_250,
            "t_min_c": 800.0,
            "t_max_c": 1200.0,
            "terminal_bath_temp_max_c": t_eq_250,
        }
        res_a = optimize_potline_virtual_battery_dispatch(payload_a)
        opt_a = res_a["economics"]["optimized_net_cost_eur"]
        assert res_a["economics"]["dispatch_economics_parity_error_eur"] < 1e-9
        assert opt_a <= res_a["economics"]["baseline_net_cost_eur"] + 1e-9
        assert opt_a <= res_a["economics"]["baseline_same_objective_cost_eur"] + 1e-9
        assert res_a["kpis"]["terminal_bath_temp_c"] <= t_eq_250 + 1e-8
        assert res_a["schedule"]["baseline_bath_temp_c"][-1] <= t_eq_250 + 1e-8
        if x_val >= 38.0:
            lp_a = _solve_potline_dense_lp_reference(payload_a)
            assert abs(opt_a - lp_a) < 1e-9
            assert abs(opt_a - (-59_000.0)) < 1e-9
        else:
            # Verify HiGHS parity on well-conditioned terminal cap for moderate x
            payload_a_lp = dict(payload_a)
            payload_a_lp["terminal_bath_temp_max_c"] = t_eq_250 + 1.0
            res_a_lp = optimize_potline_virtual_battery_dispatch(payload_a_lp)
            lp_a_lp = _solve_potline_dense_lp_reference(payload_a_lp)
            assert abs(res_a_lp["economics"]["optimized_net_cost_eur"] - lp_a_lp) < 1e-9

    # Counterexample B: fixed-power equilibrium P = 285 MW, equal_initial terminal [T_eq, T_eq]
    for x_val in (20.0, 30.0, 37.0, 40.0, 116.0, 120.0, 300.0, 690.0):
        payload_b: dict[str, Any] = {
            "potline": {
                "heat_loss_ua_mw_per_c": ua,
                "thermal_capacitance_mwh_per_c": ua / x_val,
                "nominal_power_mw": 285.0,
                "min_power_mw": 285.0,
                "max_power_mw": 285.0,
                "t_freeze_c": 800.0,
                "t_max_c": 1200.0,
            },
            "electricity_prices_eur_per_mwh": [60.0, 80.0, 40.0, 90.0],
            "dt_hours": 1.0,
            "ambient_temp_c": t_amb,
            "initial_bath_temp_c": t_eq_285,
            "t_min_c": 800.0,
            "t_max_c": 1200.0,
            "terminal_bath_temp_min_c": t_eq_285,
            "terminal_bath_temp_max_c": t_eq_285,
        }
        res_b = optimize_potline_virtual_battery_dispatch(payload_b)
        lp_b = _solve_potline_dense_lp_reference(payload_b)
        opt_b = res_b["economics"]["optimized_net_cost_eur"]
        assert abs(opt_b - lp_b) < 1e-9
        assert res_b["economics"]["dispatch_economics_parity_error_eur"] < 1e-9
        assert opt_b <= res_b["economics"]["baseline_net_cost_eur"] + 1e-9
        assert all(abs(p - 285.0) < 1e-12 for p in res_b["schedule"]["power_ac_mw"])

    # Counterexample C: tau = 5h, dt = 1h, T = 200, T_init = terminal_min = T_eq(310)
    payload_c: dict[str, Any] = {
        "potline": {
            "heat_loss_ua_mw_per_c": ua,
            "thermal_capacitance_mwh_per_c": ua * 5.0,
            "nominal_power_mw": 285.0,
            "min_power_mw": 250.0,
            "max_power_mw": 310.0,
            "t_freeze_c": 800.0,
            "t_max_c": 1200.0,
        },
        "electricity_prices_eur_per_mwh": [
            50.0 + 30.0 * math.sin(2.0 * math.pi * k / 24.0) for k in range(200)
        ],
        "dt_hours": 1.0,
        "ambient_temp_c": t_amb,
        "initial_bath_temp_c": t_eq_310,
        "t_min_c": 800.0,
        "t_max_c": 1200.0,
        "terminal_bath_temp_min_c": t_eq_310,
    }
    res_c = optimize_potline_virtual_battery_dispatch(payload_c)
    opt_c = res_c["economics"]["optimized_net_cost_eur"]
    assert math.isfinite(opt_c)
    assert res_c["economics"]["dispatch_economics_parity_error_eur"] < 1e-9
    assert opt_c <= res_c["economics"]["baseline_net_cost_eur"] + 1e-9
    assert opt_c <= res_c["economics"]["baseline_same_objective_cost_eur"] + 1e-9
    assert res_c["kpis"]["terminal_bath_temp_c"] >= t_eq_310 - 1e-8
    assert res_c["schedule"]["baseline_bath_temp_c"][-1] >= t_eq_310 - 1e-8

    # Counterexample C with 1 C interior terminal slack: exact HiGHS LP cross-check
    payload_c_lp = dict(payload_c)
    payload_c_lp["terminal_bath_temp_min_c"] = t_eq_310 - 1.0
    res_c_lp = optimize_potline_virtual_battery_dispatch(payload_c_lp)
    lp_c_lp = _solve_potline_dense_lp_reference(payload_c_lp)
    opt_c_lp = res_c_lp["economics"]["optimized_net_cost_eur"]
    assert abs(opt_c_lp - lp_c_lp) / max(1.0, abs(lp_c_lp)) < 1e-13
    assert res_c_lp["economics"]["dispatch_economics_parity_error_eur"] < 1e-9
    assert opt_c_lp <= res_c_lp["economics"]["baseline_net_cost_eur"] + 1e-9


# ---------------------------------------------------------------------------
# 5. Exact Discrete EAF Batch Scheduler vs Brute-Force & Independent MILP
# ---------------------------------------------------------------------------


def _brute_force_eaf_reference(payload: dict[str, Any]) -> float:
    """Exhaustive recursive enumerator over all valid EAF schedules for small horizons."""
    prices = [float(x) for x in payload["electricity_prices_eur_per_mwh"]]
    n = len(prices)
    dts = (
        [float(x) for x in payload["dt_hours"]]
        if isinstance(payload.get("dt_hours"), (list, tuple))
        else [float(payload.get("dt_hours", 0.25))] * n
    )
    modes = payload["heat_modes"]
    target_heats = int(payload["target_heats"])
    turnaround = int(payload.get("min_turnaround_steps", 0))
    idle_mw = float(payload.get("idle_power_mw", 2.0))
    base_load = (
        [float(x) for x in payload["base_site_load_mw"]]
        if isinstance(payload.get("base_site_load_mw"), (list, tuple))
        else [float(payload.get("base_site_load_mw", 0.0))] * n
    )
    cap_mw = (
        [float(x) for x in payload["transformer_cap_mw"]]
        if isinstance(payload.get("transformer_cap_mw"), (list, tuple))
        else [float(payload.get("transformer_cap_mw", 500.0))] * n
    )
    peak_charge = float(payload.get("peak_demand_charge_eur_per_mw", 0.0))
    ev_mask = list(payload.get("interruptible_event_mask", [False] * n))
    ev_cap = [float(payload.get("event_power_cap_mw", idle_mw))] * n
    ev_pay = [float(payload.get("event_payment_eur_per_mwh", 0.0))] * n
    ev_ref = float(
        payload.get("event_reference_power_mw", max(modes[0]["power_profile_mw"]))
    )
    res_p = [float(payload.get("interruptible_reserve_price_eur_per_mw_h", 0.0))] * n
    min_int = float(payload.get("min_interruptible_power_mw", idle_mw))
    max_int = float(
        payload.get(
            "max_interruptible_mw",
            max(max(m["power_profile_mw"]) for m in modes),
        )
    )

    best_cost = math.inf

    def _eval(heats: list[tuple[int, int]]) -> float:
        p = [idle_mw] * n
        overhead = 0.0
        for st, mi in heats:
            overhead += float(modes[mi].get("overhead_eur", 0.0))
            for k, pw in enumerate(modes[mi]["power_profile_mw"]):
                p[st + k] = float(pw)
        total_p = [base_load[t] + p[t] for t in range(n)]
        for t in range(n):
            if total_p[t] > cap_mw[t] + 1e-9:
                return math.inf
            if ev_mask[t] and p[t] > ev_cap[t] + 1e-9:
                return math.inf
        elec = math.fsum(p[t] * dts[t] * prices[t] for t in range(n))
        rev = 0.0
        for t in range(n):
            if ev_mask[t]:
                rev += ev_pay[t] * dts[t] * max(0.0, ev_ref - p[t])
            else:
                rev += res_p[t] * dts[t] * min(max(0.0, p[t] - min_int), max_int)
        return elec + overhead + peak_charge * max(total_p) - rev

    def _dfs(t: int, h: int, chosen: list[tuple[int, int]]) -> None:
        nonlocal best_cost
        if h == target_heats:
            best_cost = min(best_cost, _eval(chosen))
            return
        if t >= n:
            return
        # Idle
        _dfs(t + 1, h, chosen)
        # Start each mode
        for mi, m in enumerate(modes):
            dur = len(m["power_profile_mw"])
            if t + dur > n:
                continue
            next_t = t + dur if (h + 1 == target_heats) else t + dur + turnaround
            if next_t > n:
                continue
            chosen.append((t, mi))
            _dfs(next_t, h + 1, chosen)
            chosen.pop()

    _dfs(0, 0, [])
    return best_cost


def _solve_eaf_milp_reference(payload: dict[str, Any]) -> float:
    """Independent MILP formulation of EAF batch scheduling solved via scipy.optimize.milp."""
    prices = [float(x) for x in payload["electricity_prices_eur_per_mwh"]]
    n = len(prices)
    dts = (
        [float(x) for x in payload["dt_hours"]]
        if isinstance(payload.get("dt_hours"), (list, tuple))
        else [float(payload.get("dt_hours", 0.25))] * n
    )
    modes = payload["heat_modes"]
    target_heats = int(payload["target_heats"])
    turnaround = int(payload.get("min_turnaround_steps", 0))
    idle_mw = float(payload.get("idle_power_mw", 2.0))
    base_load = (
        [float(x) for x in payload["base_site_load_mw"]]
        if isinstance(payload.get("base_site_load_mw"), (list, tuple))
        else [float(payload.get("base_site_load_mw", 0.0))] * n
    )
    cap_mw = (
        [float(x) for x in payload["transformer_cap_mw"]]
        if isinstance(payload.get("transformer_cap_mw"), (list, tuple))
        else [float(payload.get("transformer_cap_mw", 500.0))] * n
    )
    peak_charge = float(payload.get("peak_demand_charge_eur_per_mw", 0.0))
    ev_mask = list(payload.get("interruptible_event_mask", [False] * n))
    ev_cap = (
        [float(x) for x in payload["event_power_cap_mw"]]
        if isinstance(payload.get("event_power_cap_mw"), (list, tuple))
        else [float(payload.get("event_power_cap_mw", idle_mw))] * n
    )
    ev_pay = (
        [float(x) for x in payload["event_payment_eur_per_mwh"]]
        if isinstance(payload.get("event_payment_eur_per_mwh"), (list, tuple))
        else [float(payload.get("event_payment_eur_per_mwh", 0.0))] * n
    )
    ev_ref = float(
        payload.get("event_reference_power_mw", max(modes[0]["power_profile_mw"]))
    )
    res_p = (
        [float(x) for x in payload["interruptible_reserve_price_eur_per_mw_h"]]
        if isinstance(
            payload.get("interruptible_reserve_price_eur_per_mw_h"), (list, tuple)
        )
        else [float(payload.get("interruptible_reserve_price_eur_per_mw_h", 0.0))] * n
    )
    min_int = float(payload.get("min_interruptible_power_mw", idle_mw))
    max_int = float(
        payload.get(
            "max_interruptible_mw",
            max(max(m["power_profile_mw"]) for m in modes),
        )
    )

    def _slot_net(t: int, pw: float) -> float:
        e = pw * dts[t] * prices[t]
        if ev_mask[t]:
            r = ev_pay[t] * dts[t] * max(0.0, ev_ref - pw)
        else:
            r = res_p[t] * dts[t] * min(max(0.0, pw - min_int), max_int)
        return e - r

    # Binary variable x_{m, s} for each feasible (mode m, start s), plus continuous P_peak
    vars_info: list[tuple[int, int]] = []
    delta_costs: list[float] = []
    for mi, m in enumerate(modes):
        prof = [float(v) for v in m["power_profile_mw"]]
        dur = len(prof)
        oh = float(m.get("overhead_eur", 0.0))
        for s in range(n - dur + 1):
            ok = True
            dc = oh
            for k in range(dur):
                ts = s + k
                if base_load[ts] + prof[k] > cap_mw[ts] + 1e-9:
                    ok = False
                    break
                if ev_mask[ts] and prof[k] > ev_cap[ts] + 1e-9:
                    ok = False
                    break
                dc += _slot_net(ts, prof[k]) - _slot_net(ts, idle_mw)
            if ok:
                vars_info.append((mi, s))
                delta_costs.append(dc)

    n_bin = len(vars_info)
    n_vars = n_bin + 1  # last var is P_peak
    c = np.zeros(n_vars, dtype=np.float64)
    for i, dc in enumerate(delta_costs):
        c[i] = dc
    c[n_bin] = peak_charge

    integrality = np.ones(n_vars, dtype=int)
    integrality[n_bin] = 0
    lb = np.zeros(n_vars, dtype=np.float64)
    ub = np.ones(n_vars, dtype=np.float64)
    ub[n_bin] = np.inf

    rows: list[np.ndarray] = []
    lhs: list[float] = []
    rhs: list[float] = []

    # 1. Exactly target_heats heats
    row_h = np.zeros(n_vars, dtype=np.float64)
    row_h[:n_bin] = 1.0
    rows.append(row_h)
    lhs.append(float(target_heats))
    rhs.append(float(target_heats))

    # 2. Non-overlap + turnaround: for every pair (i, j) that conflicts, x_i + x_j <= 1;
    #    more compactly, at every slot t, sum of heats occupying [s, s + dur + turnaround) <= 1!
    #    Wait: the final heat does NOT need turnaround after n, so at slot t in 0..n-1,
    #    any heat starting at s with s <= t < s + dur + turnaround conflicts with any heat
    #    starting at t! Using slot-covering clique:
    for t in range(n):
        row_ov = np.zeros(n_vars, dtype=np.float64)
        for i, (mi, s) in enumerate(vars_info):
            dur = len(modes[mi]["power_profile_mw"])
            if s <= t < s + dur + turnaround:
                row_ov[i] = 1.0
        rows.append(row_ov)
        lhs.append(-np.inf)
        rhs.append(1.0)

    # 3. Peak power constraint at every slot t:
    #    base_load[t] + idle_mw + sum_{active at t} (prof[t-s] - idle_mw) * x_i <= P_peak
    for t in range(n):
        row_p = np.zeros(n_vars, dtype=np.float64)
        for i, (mi, s) in enumerate(vars_info):
            prof = [float(v) for v in modes[mi]["power_profile_mw"]]
            dur = len(prof)
            if s <= t < s + dur:
                row_p[i] = prof[t - s] - idle_mw
        row_p[n_bin] = -1.0
        rows.append(row_p)
        lhs.append(-np.inf)
        rhs.append(-(base_load[t] + idle_mw))

    res = milp(
        c=c,
        integrality=integrality,
        bounds=Bounds(lb, ub),
        constraints=LinearConstraint(
            np.vstack(rows),
            np.array(lhs, dtype=np.float64),
            np.array(rhs, dtype=np.float64),
        ),
        options={"mip_rel_gap": 0.0},
    )
    assert res.success, f"Reference MILP failed: {res.message}"
    # Evaluate the exact integer MILP solution without HiGHS 1e-7 peak relaxation noise
    p_sched = [idle_mw] * n
    oh_terms: list[float] = []
    for i, (mi, s) in enumerate(vars_info):
        if float(res.x[i]) > 0.5:
            oh_terms.append(float(modes[mi].get("overhead_eur", 0.0)))
            for k, pw in enumerate(modes[mi]["power_profile_mw"]):
                p_sched[s + k] = float(pw)
    slot_cost_sum = math.fsum(_slot_net(t, p_sched[t]) for t in range(n))
    peak_actual = max(base_load[t] + p_sched[t] for t in range(n))
    return math.fsum((slot_cost_sum, math.fsum(oh_terms), peak_charge * peak_actual))


def test_eaf_batch_dp_matches_brute_force_and_milp() -> None:
    rng = random.Random(31699)

    # 12 small horizons checked against BOTH brute-force and MILP
    for trial in range(12):
        n = rng.randint(10, 14)
        modes = [
            {
                "name": "fast",
                "power_profile_mw": [55.0, 95.0, 70.0],
                "overhead_eur": 0.0,
            },
            {
                "name": "low_peak",
                "power_profile_mw": [45.0, 72.0, 72.0, 45.0],
                "overhead_eur": 120.0,
            },
        ]
        ev_mask = [False] * n
        ev_slot = rng.randint(2, n - 3)
        ev_mask[ev_slot] = True
        payload: dict[str, Any] = {
            "electricity_prices_eur_per_mwh": [
                rng.uniform(-40.0, 180.0) for _ in range(n)
            ],
            "dt_hours": 0.25,
            "heat_modes": modes,
            "target_heats": 2,
            "tonnes_per_heat": 100.0,
            "min_turnaround_steps": trial % 2,
            "idle_power_mw": 2.0,
            "base_site_load_mw": [rng.uniform(5.0, 15.0) for _ in range(n)],
            "transformer_cap_mw": 120.0,
            "peak_demand_charge_eur_per_mw": 35.0 if trial % 2 == 0 else 0.0,
            "interruptible_event_mask": ev_mask,
            "event_power_cap_mw": 2.0,
            "event_payment_eur_per_mwh": 250.0,
            "interruptible_reserve_price_eur_per_mw_h": 15.0,
        }
        res = optimize_eaf_batch_schedule(payload)
        bf_obj = _brute_force_eaf_reference(payload)
        milp_obj = _solve_eaf_milp_reference(payload)

        opt_net = res["economics"]["optimized_net_cost_eur"]
        assert abs(opt_net - bf_obj) < 1e-9
        assert abs(opt_net - milp_obj) < 1e-9
        assert res["economics"]["dispatch_economics_parity_error_eur"] < 1e-9
        assert opt_net <= res["economics"]["baseline_net_cost_eur"] + 1e-9
        assert opt_net <= res["economics"]["baseline_same_objective_cost_eur"] + 1e-9
        assert res["kpis"]["scheduled_heats"] == 2
        assert res["kpis"]["produced_tonnes"] == 200.0
        assert res["kpis"]["event_slots_compliant"] == res["kpis"]["total_event_slots"]

    # 30 medium horizons checked against independent MILP
    for trial in range(30):
        n = rng.randint(18, 28)
        modes = [
            {
                "name": "standard",
                "power_profile_mw": [60.0, 100.0, 80.0, 15.0],
                "overhead_eur": 0.0,
            },
            {
                "name": "curtailed_melt",
                "power_profile_mw": [50.0, 75.0, 75.0, 60.0, 15.0],
                "overhead_eur": 150.0,
            },
            {
                "name": "paused_mid_heat",
                "power_profile_mw": [60.0, 95.0, 8.0, 85.0, 15.0],
                "overhead_eur": 220.0,
            },
        ]
        ev_mask = [False] * n
        for _ in range(rng.randint(1, 3)):
            ev_mask[rng.randint(0, n - 1)] = True
        payload = {
            "electricity_prices_eur_per_mwh": [
                rng.uniform(-50.0, 240.0) for _ in range(n)
            ],
            "dt_hours": [rng.choice([0.25, 0.5]) for _ in range(n)],
            "heat_modes": modes,
            "target_heats": rng.randint(2, 3),
            "min_turnaround_steps": rng.randint(0, 1),
            "idle_power_mw": 2.5,
            "base_site_load_mw": [rng.uniform(0.0, 20.0) for _ in range(n)],
            "transformer_cap_mw": [rng.uniform(115.0, 145.0) for _ in range(n)],
            "peak_demand_charge_eur_per_mw": rng.choice([0.0, 20.0, 60.0]),
            "interruptible_event_mask": ev_mask,
            "event_power_cap_mw": 10.0,
            "event_payment_eur_per_mwh": rng.uniform(50.0, 300.0),
            "interruptible_reserve_price_eur_per_mw_h": rng.uniform(0.0, 25.0),
            "grid_carbon_intensity_kg_per_mwh": [
                rng.uniform(50.0, 400.0) for _ in range(n)
            ],
        }
        res = optimize_eaf_batch_schedule(payload)
        milp_obj = _solve_eaf_milp_reference(payload)
        opt_net = res["economics"]["optimized_net_cost_eur"]
        assert abs(opt_net - milp_obj) < 1e-9
        assert res["economics"]["dispatch_economics_parity_error_eur"] < 1e-9
        assert opt_net <= res["economics"]["baseline_net_cost_eur"] + 1e-9


def test_eaf_edge_cases_zero_heats_tonnes_and_fallback_baseline() -> None:
    # target_heats == 0
    res_zero = optimize_eaf_batch_schedule(
        {
            "electricity_prices_eur_per_mwh": [50.0, 60.0, 70.0, 40.0],
            "target_heats": 0,
            "idle_power_mw": 3.0,
        }
    )
    assert res_zero["kpis"]["scheduled_heats"] == 0
    assert res_zero["kpis"]["produced_tonnes"] == 0.0
    assert res_zero["schedule"]["power_mw"] == [3.0, 3.0, 3.0, 3.0]

    # target_tonnes rounds up via ceil, and Mode 0 is blocked by tight cap so baseline falls back to Mode 1
    res_fb = optimize_eaf_batch_schedule(
        {
            "electricity_prices_eur_per_mwh": [80.0] * 10,
            "target_tonnes": 150.0,  # ceil(150 / 100) = 2 heats
            "tonnes_per_heat": 100.0,
            "heat_modes": [
                {"name": "high_power", "power_profile_mw": [120.0, 120.0]},
                {
                    "name": "low_power",
                    "power_profile_mw": [70.0, 70.0, 70.0],
                    "overhead_eur": 50.0,
                },
            ],
            "transformer_cap_mw": 90.0,
        }
    )
    assert res_fb["kpis"]["target_heats"] == 2
    assert res_fb["kpis"]["scheduled_heats"] == 2
    assert (
        res_fb["economics"]["optimized_net_cost_eur"]
        <= res_fb["economics"]["baseline_net_cost_eur"] + 1e-9
    )


# ---------------------------------------------------------------------------
# 6. Annual Stress Runs (8,760h and 35,040-step 15-min MTU) & >= 200 Fuzz Runs
# ---------------------------------------------------------------------------


def test_annual_8760h_and_35040_15min_smelter_zero_drift_stress() -> None:
    # 8,760 hourly steps (full year)
    prices_8760 = [
        65.0
        + 45.0 * math.sin(2.0 * math.pi * h / 24.0)
        + 25.0 * math.cos(2.0 * math.pi * h / 168.0)
        - (90.0 if (h % 24 in (12, 13, 14) and (h // 24) % 7 == 6) else 0.0)
        for h in range(8760)
    ]
    ci_8760 = [
        0.0 if p < 0.0 else 180.0 + 140.0 * max(0.0, math.sin(2.0 * math.pi * h / 24.0))
        for h, p in enumerate(prices_8760)
    ]

    res_8760 = optimize_potline_virtual_battery_dispatch(
        {
            "electricity_prices_eur_per_mwh": prices_8760,
            "dt_hours": 1.0,
            "initial_bath_temp_c": 960.0,
            "t_min_c": 943.0,
            "t_max_c": 977.0,
            "terminal_bath_temp_min_c": 960.0,
            "terminal_bath_temp_max_c": 960.0,
            "fcr_capacity_price_eur_per_mw_h": 14.0,
            "mfrr_up_capacity_price_eur_per_mw_h": 8.0,
            "mfrr_down_capacity_price_eur_per_mw_h": 6.0,
            "production_opportunity_cost_eur_per_mwh": 10.0,
            "overcurrent_wear_cost_eur_per_mwh": 8.0,
            "grid_carbon_intensity_kg_per_mwh": ci_8760,
        }
    )
    assert len(res_8760["schedule"]["power_ac_mw"]) == 8760
    assert len(res_8760["schedule"]["bath_temp_c"]) == 8761
    # Annual cost ~1.5e8 EUR -> relative parity < 1e-13 (abs < 1e-6 EUR, zero drift)
    opt_8760 = res_8760["economics"]["optimized_net_cost_eur"]
    assert (
        res_8760["economics"]["dispatch_economics_parity_error_eur"]
        / max(1.0, abs(opt_8760))
        < 1e-13
    )
    assert res_8760["economics"]["net_cost_savings_eur"] > 0.0
    assert res_8760["economics"]["total_reserve_revenue_eur"] > 0.0
    assert res_8760["economics"]["negative_price_absorption_mwh"] > 0.0
    assert res_8760["kpis"]["freeze_out_safety_margin_c"] >= 3.0 - 1e-7
    assert abs(res_8760["kpis"]["terminal_bath_temp_c"] - 960.0) < 1e-7

    # 35,040 quarter-hourly (15-min MTU) steps (full year)
    prices_35040 = [
        60.0
        + 50.0 * math.sin(2.0 * math.pi * q / 96.0)
        - (80.0 if (q % 96 in (48, 49, 50, 51) and (q // 96) % 7 == 0) else 0.0)
        for q in range(35040)
    ]
    res_35040 = optimize_potline_virtual_battery_dispatch(
        {
            "electricity_prices_eur_per_mwh": prices_35040,
            "dt_hours": 0.25,
            "initial_bath_temp_c": 960.0,
            "t_min_c": 945.0,
            "t_max_c": 975.0,
            "terminal_bath_temp_min_c": 958.0,
            "terminal_bath_temp_max_c": 962.0,
            "fcr_capacity_price_eur_per_mw_h": 12.0,
            "mfrr_up_capacity_price_eur_per_mw_h": 7.0,
            "mfrr_down_capacity_price_eur_per_mw_h": 5.0,
            "production_opportunity_cost_eur_per_mwh": 15.0,
            "overcurrent_wear_cost_eur_per_mwh": 10.0,
        }
    )
    assert len(res_35040["schedule"]["power_ac_mw"]) == 35040
    assert len(res_35040["schedule"]["bath_temp_c"]) == 35041
    opt_35040 = res_35040["economics"]["optimized_net_cost_eur"]
    assert (
        res_35040["economics"]["dispatch_economics_parity_error_eur"]
        / max(1.0, abs(opt_35040))
        < 1e-13
    )
    assert res_35040["economics"]["net_cost_savings_eur"] > 0.0
    assert res_35040["kpis"]["min_bath_temp_c"] >= 945.0 - 1e-7
    assert res_35040["kpis"]["max_bath_temp_c"] <= 975.0 + 1e-7
    assert 958.0 - 1e-7 <= res_35040["kpis"]["terminal_bath_temp_c"] <= 962.0 + 1e-7
    assert res_35040["kpis"]["renormalization_count"] >= 0


def test_randomized_fuzz_220_trials_smelter_and_eaf() -> None:
    rng = random.Random(20260316)

    # 120 randomized smelter virtual-battery fuzz trials
    for _ in range(120):
        n = rng.randint(4, 48)
        p_nom = rng.uniform(150.0, 350.0)
        p_min = p_nom * rng.uniform(0.6, 0.9)
        p_max = p_nom * rng.uniform(1.05, 1.3)
        t_amb = rng.uniform(-20.0, 40.0)
        pot = {
            "n_pots": rng.randint(120, 280),
            "pot_resistance_ohm": rng.uniform(5.5e-6, 9.5e-6),
            "back_emf_v": rng.uniform(1.6, 1.9),
            "rectifier_efficiency": rng.uniform(0.94, 0.995),
            "current_efficiency": rng.uniform(0.88, 0.97),
            "thermal_capacitance_mwh_per_c": rng.uniform(8.0, 25.0),
            "heat_loss_ua_mw_per_c": 0.16,
            "t_freeze_c": 940.0,
            "t_max_c": 980.0,
            "nominal_power_mw": p_nom,
            "min_power_mw": p_min,
            "max_power_mw": p_max,
        }
        sim0 = simulate_potline_thermal_balance(
            {"potline": pot, "power_ac_mw": [p_nom], "ambient_temp_c": t_amb}
        )
        pot["heat_loss_ua_mw_per_c"] = float(sim0["net_thermal_input_mw"][0]) / (
            960.0 - t_amb
        )
        res = optimize_potline_virtual_battery_dispatch(
            {
                "potline": pot,
                "electricity_prices_eur_per_mwh": [
                    rng.uniform(-100.0, 300.0) for _ in range(n)
                ],
                "dt_hours": [rng.choice([0.25, 0.5, 1.0]) for _ in range(n)],
                "ambient_temp_c": t_amb,
                "initial_bath_temp_c": rng.uniform(950.0, 970.0),
                "t_min_c": 941.0,
                "t_max_c": 979.0,
                "fcr_capacity_price_eur_per_mw_h": rng.uniform(0.0, 50.0),
                "mfrr_up_capacity_price_eur_per_mw_h": rng.uniform(0.0, 40.0),
                "mfrr_down_capacity_price_eur_per_mw_h": rng.uniform(0.0, 40.0),
                "production_opportunity_cost_eur_per_mwh": rng.uniform(0.0, 40.0),
                "overcurrent_wear_cost_eur_per_mwh": rng.uniform(0.0, 40.0),
            }
        )
        assert res["economics"]["dispatch_economics_parity_error_eur"] < 1e-9
        assert (
            res["economics"]["optimized_net_cost_eur"]
            <= res["economics"]["baseline_net_cost_eur"] + 1e-9
        )
        assert res["economics"]["total_reserve_revenue_eur"] >= -1e-12
        assert res["kpis"]["freeze_out_safety_margin_c"] >= 1.0 - 1e-8
        assert res["kpis"]["superheat_safety_margin_c"] >= 1.0 - 1e-8

    # 100 randomized EAF batch fuzz trials
    for _ in range(100):
        n = rng.randint(12, 32)
        ev_mask = [rng.random() < 0.12 for _ in range(n)]
        # Ensure enough non-event slots to fit 2 heats of length 3
        if ev_mask.count(False) < 8:
            ev_mask = [False] * n
        res_eaf = optimize_eaf_batch_schedule(
            {
                "electricity_prices_eur_per_mwh": [
                    rng.uniform(-80.0, 260.0) for _ in range(n)
                ],
                "dt_hours": rng.choice([0.25, 0.5]),
                "heat_modes": [
                    {"name": "std", "power_profile_mw": [50.0, 90.0, 65.0]},
                    {
                        "name": "gentle",
                        "power_profile_mw": [40.0, 68.0, 68.0, 35.0],
                        "overhead_eur": rng.uniform(0.0, 200.0),
                    },
                ],
                "target_heats": 2,
                "min_turnaround_steps": 0,
                "idle_power_mw": 2.0,
                "transformer_cap_mw": 130.0,
                "peak_demand_charge_eur_per_mw": rng.choice([0.0, 25.0]),
                "interruptible_event_mask": ev_mask,
                "event_power_cap_mw": 2.0,
                "event_payment_eur_per_mwh": rng.uniform(0.0, 300.0),
                "interruptible_reserve_price_eur_per_mw_h": rng.uniform(0.0, 30.0),
            }
        )
        assert res_eaf["economics"]["dispatch_economics_parity_error_eur"] < 1e-9
        assert (
            res_eaf["economics"]["optimized_net_cost_eur"]
            <= res_eaf["economics"]["baseline_net_cost_eur"] + 1e-9
        )
        assert res_eaf["kpis"]["scheduled_heats"] == 2
        assert (
            res_eaf["kpis"]["event_slots_compliant"]
            == res_eaf["kpis"]["total_event_slots"]
        )


# ---------------------------------------------------------------------------
# 7. Integrated Portfolio Orchestrator & Caller Immutability
# ---------------------------------------------------------------------------


def test_portfolio_orchestrator_and_caller_immutability() -> None:
    smelter_cfg: dict[str, Any] = {
        "electricity_prices_eur_per_mwh": [
            120.0,
            140.0,
            40.0,
            -25.0,
            -10.0,
            60.0,
            150.0,
            110.0,
        ],
        "dt_hours": 1.0,
        "initial_bath_temp_c": 960.0,
        "min_power_mw": [215.0] * 8,
        "max_power_mw": [325.0] * 8,
        "fcr_capacity_price_eur_per_mw_h": 15.0,
        "mfrr_up_capacity_price_eur_per_mw_h": 10.0,
        "grid_carbon_intensity_kg_per_mwh": [
            350.0,
            380.0,
            150.0,
            0.0,
            0.0,
            200.0,
            400.0,
            300.0,
        ],
    }
    eaf_cfg: dict[str, Any] = {
        "electricity_prices_eur_per_mwh": [
            120.0,
            140.0,
            40.0,
            -25.0,
            -10.0,
            60.0,
            150.0,
            110.0,
        ],
        "dt_hours": 1.0,
        "heat_power_profile_mw": [60.0, 95.0],
        "target_heats": 2,
        "peak_demand_charge_eur_per_mw": 40.0,
        "interruptible_event_mask": [
            False,
            True,
            False,
            False,
            False,
            False,
            True,
            False,
        ],
        "event_payment_eur_per_mwh": 200.0,
    }
    portfolio_in: dict[str, Any] = {
        "smelter": smelter_cfg,
        "eaf": eaf_cfg,
    }
    snapshot = copy.deepcopy(portfolio_in)

    out = evaluate_industrial_interruptible_portfolio(portfolio_in)
    assert portfolio_in == snapshot  # Zero caller mutation

    kpi = out["portfolio_kpis"]
    assert kpi["net_cost_savings_eur"] > 0.0
    assert kpi["total_reserve_and_interruptible_revenue_eur"] > 0.0
    assert kpi["freeze_out_safety_margin_c"] is not None
    assert kpi["max_dispatch_economics_parity_error_eur"] < 1e-9

    # Non-matching horizon lengths portfolio (smelter 8 steps, eaf 4 steps)
    out_mismatch = evaluate_industrial_interruptible_portfolio(
        {
            "smelter": smelter_cfg,
            "smelter_headroom": {"bath_temp_c": 960.0},
            "eaf": {
                "electricity_prices_eur_per_mwh": [80.0, 20.0, 90.0, 30.0],
                "heat_power_profile_mw": [70.0],
                "target_heats": 2,
            },
        }
    )
    assert out_mismatch["portfolio_kpis"]["net_cost_savings_eur"] >= -1e-9

    # EAF-only portfolio
    out_eaf_only = evaluate_industrial_interruptible_portfolio({"eaf": eaf_cfg})
    assert out_eaf_only["smelter"] is None
    assert out_eaf_only["portfolio_kpis"]["freeze_out_safety_margin_c"] is None

    # Smelter-only with nested potline + sequence ambient
    out_smelter_only = evaluate_industrial_interruptible_portfolio(
        {
            "smelter": {
                "potline": {"nominal_power_mw": 285.0},
                "electricity_prices_eur_per_mwh": [50.0, 100.0, 30.0, 80.0],
                "ambient_temp_c": [20.0, 22.0, 25.0, 21.0],
            }
        }
    )
    assert out_smelter_only["eaf"] is None
    assert out_smelter_only["smelter_headroom"] is not None


# ---------------------------------------------------------------------------
# 8. Exhaustive Input Validation (NaN, +-Inf, bool, Range, Infeasibility)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_val",
    [math.nan, math.inf, -math.inf, True, False, "100"],
)
def test_rejects_nan_inf_bool_and_non_numeric(bad_val: Any) -> None:
    with pytest.raises(ValueError):
        simulate_potline_thermal_balance(
            {"power_ac_mw": [285.0], "initial_bath_temp_c": bad_val}
        )
    with pytest.raises(ValueError):
        optimize_potline_virtual_battery_dispatch(
            {"electricity_prices_eur_per_mwh": [bad_val]}
        )
    with pytest.raises(ValueError):
        optimize_eaf_batch_schedule(
            {"electricity_prices_eur_per_mwh": [bad_val], "target_heats": 1}
        )


def test_exhaustive_validation_and_infeasibility_errors() -> None:
    # Non-mapping root
    with pytest.raises(ValueError):
        simulate_potline_thermal_balance(["not-a-dict"])  # type: ignore[arg-type]

    # Must specify exactly one of power_ac_mw or line_current_ka
    with pytest.raises(ValueError):
        simulate_potline_thermal_balance({})
    with pytest.raises(ValueError):
        simulate_potline_thermal_balance(
            {"power_ac_mw": [285.0], "line_current_ka": [330.0]}
        )

    # Empty / mismatched / non-sequence series
    with pytest.raises(ValueError):
        simulate_potline_thermal_balance({"power_ac_mw": []})
    with pytest.raises(ValueError):
        simulate_potline_thermal_balance({"power_ac_mw": "285"})
    with pytest.raises(ValueError):
        simulate_potline_thermal_balance(
            {"power_ac_mw": [285.0, 285.0], "dt_hours": [1.0]}
        )
    with pytest.raises(ValueError):
        simulate_potline_thermal_balance({"power_ac_mw": [285.0], "dt_hours": "1.0"})

    # Invalid potline parameter bounds & bools
    with pytest.raises(ValueError):
        simulate_potline_thermal_balance({"power_ac_mw": [285.0], "n_pots": True})
    with pytest.raises(ValueError):
        simulate_potline_thermal_balance({"power_ac_mw": [285.0], "n_pots": 0})
    with pytest.raises(ValueError):
        simulate_potline_thermal_balance(
            {"power_ac_mw": [285.0], "t_freeze_c": 980.0, "t_max_c": 980.0}
        )
    with pytest.raises(ValueError):
        simulate_potline_thermal_balance(
            {"power_ac_mw": [285.0], "min_power_mw": 300.0, "nominal_power_mw": 285.0}
        )
    with pytest.raises(ValueError):
        simulate_potline_thermal_balance(
            {"power_ac_mw": [285.0], "rectifier_efficiency": 1.5}
        )
    with pytest.raises(ValueError):
        simulate_potline_thermal_balance(
            {"power_ac_mw": [285.0], "pot_resistance_ohm": 0.0}
        )

    # Non-positive thermal gain at extreme endothermic enthalpy
    with pytest.raises(ValueError):
        optimize_potline_virtual_battery_dispatch(
            {
                "electricity_prices_eur_per_mwh": [50.0],
                "reaction_enthalpy_mwh_per_t_al": 100.0,
            }
        )

    # Empty envelope from oversized thermal_reserve_margin_c or out-of-envelope initial temp
    with pytest.raises(ValueError):
        optimize_potline_virtual_battery_dispatch(
            {
                "electricity_prices_eur_per_mwh": [50.0],
                "thermal_reserve_margin_c": 25.0,
            }
        )
    with pytest.raises(ValueError):
        optimize_potline_virtual_battery_dispatch(
            {
                "electricity_prices_eur_per_mwh": [50.0],
                "initial_bath_temp_c": 930.0,
            }
        )

    # min_power_mw > max_power_mw in time series
    with pytest.raises(ValueError):
        optimize_potline_virtual_battery_dispatch(
            {
                "electricity_prices_eur_per_mwh": [50.0, 50.0],
                "min_power_mw": [250.0, 310.0],
                "max_power_mw": [300.0, 300.0],
            }
        )

    # Infeasible potline thermal trajectory (impossible terminal temp jump in 1 step)
    with pytest.raises(ValueError, match="Infeasible"):
        optimize_potline_virtual_battery_dispatch(
            {
                "electricity_prices_eur_per_mwh": [50.0],
                "dt_hours": 0.1,
                "initial_bath_temp_c": 945.0,
                "terminal_bath_temp_min_c": 979.0,
                "terminal_bath_temp_max_c": 980.0,
            }
        )

    # Infeasible zero-gamma potline step
    with pytest.raises(ValueError, match="Infeasible"):
        optimize_potline_virtual_battery_dispatch(
            {
                "electricity_prices_eur_per_mwh": [50.0],
                "thermal_retention_override": [0.0],
                "min_power_mw": [220.0],
                "max_power_mw": [240.0],
                "terminal_bath_temp_min_c": 979.5,
                "terminal_bath_temp_max_c": 980.0,
            }
        )

    # Reserve product validation
    with pytest.raises(ValueError):
        evaluate_potline_reserve_headroom_and_freezeout(
            {
                "reserve_products": {
                    "": {
                        "delivery_duration_hours": 0.25,
                        "full_activation_time_seconds": 30.0,
                    }
                }
            }
        )

    # EAF validation errors
    with pytest.raises(ValueError):
        optimize_eaf_batch_schedule({"electricity_prices_eur_per_mwh": [50.0]})
    with pytest.raises(ValueError):
        optimize_eaf_batch_schedule(
            {
                "electricity_prices_eur_per_mwh": [50.0],
                "target_heats": 1,
                "target_tonnes": 100.0,
            }
        )
    with pytest.raises(ValueError):
        optimize_eaf_batch_schedule(
            {
                "electricity_prices_eur_per_mwh": [50.0],
                "target_heats": 1,
                "heat_modes": [],
            }
        )
    with pytest.raises(ValueError):
        optimize_eaf_batch_schedule(
            {
                "electricity_prices_eur_per_mwh": [50.0],
                "target_heats": 1,
                "heat_modes": "bad",
            }
        )
    with pytest.raises(ValueError):
        optimize_eaf_batch_schedule(
            {
                "electricity_prices_eur_per_mwh": [50.0],
                "target_heats": 1,
                "heat_modes": [{"name": "", "power_profile_mw": [50.0]}],
            }
        )
    with pytest.raises(ValueError):
        optimize_eaf_batch_schedule(
            {
                "electricity_prices_eur_per_mwh": [50.0, 50.0],
                "target_heats": 1,
                "interruptible_event_mask": [True],
            }
        )
    with pytest.raises(ValueError):
        optimize_eaf_batch_schedule(
            {
                "electricity_prices_eur_per_mwh": [50.0, 50.0],
                "target_heats": 1,
                "interruptible_event_mask": [1, 0],
            }
        )
    with pytest.raises(ValueError):
        optimize_eaf_batch_schedule(
            {
                "electricity_prices_eur_per_mwh": [50.0, 50.0],
                "target_heats": 1,
                "interruptible_event_mask": "TF",
            }
        )
    with pytest.raises(ValueError, match="Infeasible"):
        optimize_eaf_batch_schedule(
            {
                "electricity_prices_eur_per_mwh": [50.0, 50.0, 50.0],
                "heat_power_profile_mw": [60.0, 90.0],
                "target_heats": 3,
            }
        )

    # Portfolio requires at least one asset
    with pytest.raises(ValueError):
        evaluate_industrial_interruptible_portfolio({})
