"""Tests for micro-CHP/fuel-cell & residential HEMS bi-level Stackelberg aggregator."""

from __future__ import annotations

import ast
import copy
import inspect
import math
import random
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from scipy.optimize import minimize  # type: ignore[import-untyped]

from app.services.calculations import hems_stackelberg_aggregator as mod
from app.services.calculations.hems_stackelberg_aggregator import (
    solve_hems_follower_response,
    solve_stackelberg_aggregator_game,
)


# ---------------------------------------------------------------------------
# Independent SciPy SLSQP Reference Oracles
# ---------------------------------------------------------------------------
def _slsqp_follower_oracle(
    payload: dict[str, Any],
) -> tuple[float, np.ndarray, np.ndarray]:
    """Independent convex SLSQP solver for a single HEMS follower."""
    prices = np.asarray(payload["prices_eur_per_kwh"], dtype=float)
    n = len(prices)
    dt = float(payload.get("timestep_hours", 1.0))

    pref = np.asarray(payload["preferred_demand_kw"], dtype=float)
    min_d_raw = payload.get("min_demand_kw", 0.0)
    min_d = (
        np.full(n, float(min_d_raw))
        if isinstance(min_d_raw, (int, float))
        else np.asarray(min_d_raw, dtype=float)
    )
    max_d_raw = payload.get("max_demand_kw")
    if max_d_raw is None:
        max_d = np.maximum(np.maximum(2.0 * pref, min_d), 1.0)
    elif isinstance(max_d_raw, (int, float)):
        max_d = np.full(n, float(max_d_raw))
    else:
        max_d = np.asarray(max_d_raw, dtype=float)

    alpha_raw = payload.get("discomfort_weight", 0.15)
    alpha = (
        np.full(n, float(alpha_raw))
        if isinstance(alpha_raw, (int, float))
        else np.asarray(alpha_raw, dtype=float)
    )
    baseload_raw = payload.get("baseload_kw", 0.0)
    baseload = (
        np.full(n, float(baseload_raw))
        if isinstance(baseload_raw, (int, float))
        else np.asarray(baseload_raw, dtype=float)
    )
    pv_raw = payload.get("pv_generation_kw", 0.0)
    pv = (
        np.full(n, float(pv_raw))
        if isinstance(pv_raw, (int, float))
        else np.asarray(pv_raw, dtype=float)
    )
    conserve = bool(payload.get("enforce_energy_conservation", True))
    target_e = payload.get("target_energy_kwh")
    if target_e is None:
        target_e = float(
            np.clip(np.sum(pref) * dt, np.sum(min_d) * dt, np.sum(max_d) * dt)
        )
    else:
        target_e = float(target_e)

    # 1. Solve shiftable demand via SLSQP
    def d_obj(d: np.ndarray) -> float:
        return float(
            np.sum(prices * (d + baseload - pv) + 0.5 * alpha * (d - pref) ** 2) * dt
        )

    def d_jac(d: np.ndarray) -> np.ndarray:
        return np.asarray((prices + alpha * (d - pref)) * dt, dtype=float)

    d_bounds = [(float(min_d[t]), float(max_d[t])) for t in range(n)]
    d_cons: list[dict[str, Any]] = []
    if conserve:
        d_cons.append(
            {
                "type": "eq",
                "fun": lambda d: float(np.sum(d) * dt - target_e),
                "jac": lambda _d: np.full(n, dt),
            }
        )
    d0 = np.clip(pref, min_d, max_d)
    res_d = minimize(
        d_obj,
        d0,
        jac=d_jac,
        method="SLSQP",
        bounds=d_bounds,
        constraints=d_cons,
        options={"ftol": 1e-14, "maxiter": 500},
    )
    assert res_d.success, f"SLSQP demand failed: {res_d.message}"
    d_opt = np.asarray(res_d.x, dtype=float)
    total_obj = float(d_obj(d_opt))

    # 2. Solve CHP via smooth split-variable SLSQP if power-led
    chp = payload.get("chp")
    g_opt = np.zeros(n, dtype=float)
    if chp is not None:
        tech = str(chp.get("technology", "pem")).lower()
        preset = mod._CHP_PRESETS[tech]
        mode = str(chp.get("dispatch_mode", "power_led")).lower()
        eta_e = float(chp.get("eta_e", preset["eta_e"]))
        eta_th = float(chp.get("eta_th", preset["eta_th"]))
        g_min = float(chp.get("min_electric_kw", preset["min_electric_kw"]))
        g_max = float(chp.get("max_electric_kw", preset["max_electric_kw"]))
        g_nom = float(chp.get("nominal_electric_kw", g_min))
        fuel_p = float(chp.get("fuel_price_eur_per_kwh", 0.095))
        om_c = float(chp.get("om_cost_eur_per_kwh_e", preset["om_cost_eur_per_kwh_e"]))
        gamma = float(
            chp.get(
                "modulation_cost_eur_per_kw2h", preset["modulation_cost_eur_per_kw2h"]
            )
        )
        rho = float(chp.get("ramp_cost_eur_per_kw2", 0.0))
        eta_b = float(chp.get("boiler_efficiency", 0.92))
        th_raw = chp.get("thermal_demand_kw", 0.0)
        th = (
            np.full(n, float(th_raw))
            if isinstance(th_raw, (int, float))
            else np.asarray(th_raw, dtype=float)
        )
        allow_dump = bool(chp.get("allow_heat_dump", True))
        hpr = eta_th / eta_e
        if hpr > 0.0:
            g_cap = th / hpr
        elif mode == "heat_led":
            g_cap = np.zeros(n)
        else:
            g_cap = np.full(n, g_max)

        c_gen = fuel_p / eta_e + om_c
        c_credit = (hpr / eta_b) * fuel_p
        c_net = c_gen - c_credit
        boiler_base = float(np.sum(th) * dt / eta_b * fuel_p)

        if mode == "heat_led":
            ramp_lim = chp.get("ramp_limit_kw_per_h")
            for t in range(n):
                val = float(np.clip(g_cap[t], g_min, g_max))
                if t > 0 and ramp_lim is not None:
                    step = float(ramp_lim) * dt
                    val = float(np.clip(val, g_opt[t - 1] - step, g_opt[t - 1] + step))
                    val = float(np.clip(val, g_min, g_max))
                g_opt[t] = val
            q_chp = g_opt * hpr
            aux_q = np.maximum(0.0, th - q_chp)
            chp_cost = (
                float(np.sum(g_opt) * dt * c_gen)
                + float(np.sum(aux_q) * dt / eta_b * fuel_p)
                + float(0.5 * gamma * dt * np.sum((g_opt - g_nom) ** 2))
                + (float(0.5 * rho * np.sum(np.diff(g_opt) ** 2)) if n > 1 else 0.0)
                - float(np.sum(prices * g_opt) * dt)
            )
            total_obj += chp_cost
        else:
            # Smooth split variable: g = g_util + g_dump
            # 0 <= g_util <= g_cap, g_dump >= 0, g_min <= g_util + g_dump <= g_max
            # (when allow_dump=False, g_dump is forced to 0 if g_min <= g_cap,
            #  and g_upper = max(g_min, min(g_max, g_cap)))
            if not allow_dump:
                g_hi = np.maximum(g_min, np.minimum(g_max, g_cap))

                def g_obj_nodump(g: np.ndarray) -> float:
                    val = boiler_base + float(
                        np.sum(
                            (c_net - prices) * g
                            + c_credit * np.maximum(0.0, g - g_cap)
                            + 0.5 * gamma * (g - g_nom) ** 2
                        )
                        * dt
                    )
                    if rho > 0.0 and n > 1:
                        val += float(0.5 * rho * np.sum(np.diff(g) ** 2))
                    return val

                res_g = minimize(
                    g_obj_nodump,
                    np.full(n, g_min),
                    method="SLSQP",
                    bounds=[(g_min, float(g_hi[t])) for t in range(n)],
                    options={"ftol": 1e-14, "maxiter": 600},
                )
                assert res_g.success, f"SLSQP CHP nodump failed: {res_g.message}"
                g_opt = np.asarray(res_g.x, dtype=float)
                total_obj += float(g_obj_nodump(g_opt))
            else:
                # Variables z = [g_util (n), g_dump (n)], smooth C^inf QP!
                def z_obj(z: np.ndarray) -> float:
                    gu = z[:n]
                    gd = z[n:]
                    g = gu + gd
                    val = boiler_base + float(
                        np.sum(
                            (c_net - prices) * gu
                            + (c_gen - prices) * gd
                            + 0.5 * gamma * (g - g_nom) ** 2
                        )
                        * dt
                    )
                    if rho > 0.0 and n > 1:
                        val += float(0.5 * rho * np.sum(np.diff(g) ** 2))
                    return val

                def z_jac(z: np.ndarray) -> np.ndarray:
                    gu = z[:n]
                    gd = z[n:]
                    g = gu + gd
                    quad_grad = gamma * (g - g_nom) * dt
                    if rho > 0.0 and n > 1:
                        ramp_g = np.zeros(n)
                        diff = np.diff(g)
                        ramp_g[:-1] -= rho * diff
                        ramp_g[1:] += rho * diff
                        quad_grad = quad_grad + ramp_g
                    grad_u = (c_net - prices) * dt + quad_grad
                    grad_d = (c_gen - prices) * dt + quad_grad
                    return np.concatenate([grad_u, grad_d])

                z_bounds = [(0.0, float(min(g_max, g_cap[t]))) for t in range(n)] + [
                    (0.0, g_max) for _ in range(n)
                ]
                z_cons = [
                    {
                        "type": "ineq",
                        "fun": lambda z, t=t: float(z[t] + z[n + t] - g_min),
                    }
                    for t in range(n)
                ] + [
                    {
                        "type": "ineq",
                        "fun": lambda z, t=t: float(g_max - (z[t] + z[n + t])),
                    }
                    for t in range(n)
                ]
                gu0 = np.minimum(g_min, np.minimum(g_max, g_cap))
                gd0 = np.maximum(0.0, g_min - gu0)
                res_g = minimize(
                    z_obj,
                    np.concatenate([gu0, gd0]),
                    jac=z_jac,
                    method="SLSQP",
                    bounds=z_bounds,
                    constraints=z_cons,
                    options={"ftol": 1e-14, "maxiter": 800},
                )
                assert res_g.success, f"SLSQP CHP dump failed: {res_g.message}"
                z_opt = np.asarray(res_g.x, dtype=float)
                g_opt = z_opt[:n] + z_opt[n:]
                total_obj += float(z_obj(z_opt))

    return total_obj, d_opt, g_opt


def _slsqp_leader_oracle(
    payload: dict[str, Any],
    extra_starts: list[np.ndarray] | None = None,
) -> tuple[float, np.ndarray]:
    """Independent SciPy SLSQP solver for the bi-level Stackelberg leader problem."""
    w = np.asarray(payload["wholesale_prices_eur_per_kwh"], dtype=float)
    n = len(w)
    dt = float(payload.get("timestep_hours", 1.0))
    beta = float(payload.get("congestion_weight_eur_per_kw2h", 0.01))
    objective = str(payload.get("objective", "profit")).lower()
    grid_co2 = float(payload.get("grid_co2_kg_per_kwh", 0.389))

    p_min_raw = payload.get("p_min_eur_per_kwh", 0.05)
    p_min = (
        np.full(n, float(p_min_raw))
        if isinstance(p_min_raw, (int, float))
        else np.asarray(p_min_raw, dtype=float)
    )
    p_max_raw = payload.get("p_max_eur_per_kwh", 0.60)
    p_max = (
        np.full(n, float(p_max_raw))
        if isinstance(p_max_raw, (int, float))
        else np.asarray(p_max_raw, dtype=float)
    )
    p_avg_max = payload.get("p_avg_max_eur_per_kwh")

    specs = [
        mod._parse_follower_spec(hh, n, dt, grid_co2, f"hh_{i}")
        for i, hh in enumerate(payload["households"])
    ]

    def neg_obj_and_grad(p: np.ndarray) -> tuple[float, np.ndarray]:
        ev = mod._evaluate_leader(
            p.tolist(), specs, w.tolist(), beta, dt, objective, need_gradient=True
        )
        return -ev.objective_eur, -np.asarray(ev.gradient, dtype=float)

    bounds = [(float(p_min[t]), float(p_max[t])) for t in range(n)]
    cons: list[dict[str, Any]] = []
    if p_avg_max is not None:
        cap_sum = float(p_avg_max) * n
        cons.append(
            {
                "type": "ineq",
                "fun": lambda p: float(cap_sum - np.sum(p)),
                "jac": lambda _p: -np.ones(n, dtype=float),
            }
        )

    mid = 0.5 * (p_min + p_max)
    if p_avg_max is not None:
        mid = np.minimum(mid, float(p_avg_max))
        mid = np.maximum(mid, p_min)
    starts: list[np.ndarray] = [
        mid,
        np.clip(w, p_min, p_max),
        np.clip(w + 0.12, p_min, p_max),
        np.clip(p_min + 0.25 * (mid - p_min), p_min, p_max),
    ]
    if extra_starts:
        starts.extend(extra_starts)

    best_obj = -float("inf")
    best_p = mid
    for p0 in starts:
        # Try with analytical jac AND without jac (finite-diff for kink robustness)
        for use_jac in (True, False):
            if use_jac:
                res = minimize(
                    lambda p: neg_obj_and_grad(p)[0],
                    p0,
                    jac=lambda p: neg_obj_and_grad(p)[1],
                    method="SLSQP",
                    bounds=bounds,
                    constraints=cons,
                    options={"ftol": 1e-13, "maxiter": 400},
                )
            else:
                res = minimize(
                    lambda p: neg_obj_and_grad(p)[0],
                    p0,
                    method="SLSQP",
                    bounds=bounds,
                    constraints=cons,
                    options={"ftol": 1e-13, "maxiter": 400},
                )
            p_cand = np.clip(np.asarray(res.x, dtype=float), p_min, p_max)
            if p_avg_max is not None:
                # SLSQP can stop slightly outside the cap (~1e-10 on sum(p)); with a
                # cap multiplier of ~6 kWh that infeasibility alone is worth >1e-9 EUR,
                # so project back onto the feasible set before scoring the reference.
                cap_sum = float(p_avg_max) * n
                for _ in range(n):
                    excess = float(np.sum(p_cand)) - cap_sum
                    free = p_cand > p_min
                    if excess <= 0.0 or not free.any():
                        break
                    p_cand[free] = np.maximum(
                        p_cand[free] - excess / int(free.sum()), p_min[free]
                    )
            val = -neg_obj_and_grad(p_cand)[0]
            if val > best_obj:
                best_obj = val
                best_p = p_cand

    return best_obj, best_p


# ---------------------------------------------------------------------------
# 1. Static Purity (AST stdlib-only & zero bare sum()) and Caller Immutability
# ---------------------------------------------------------------------------
def test_ast_stdlib_only_and_zero_bare_sum() -> None:
    src_path = Path(inspect.getfile(mod))
    source = src_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(src_path))

    stdlib_names = set(sys.stdlib_module_names)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                assert top in stdlib_names, f"Non-stdlib import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "Relative imports not allowed in pure calc module"
            assert node.module is not None
            top = node.module.split(".")[0]
            assert top in stdlib_names, f"Non-stdlib import-from: {node.module}"
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id == "sum":
                raise AssertionError(
                    f"Bare sum() call found at line {node.lineno}; use math.fsum()"
                )


def test_caller_payload_immutability() -> None:
    follower_payload: dict[str, Any] = {
        "household_id": "hh_immut",
        "prices_eur_per_kwh": [0.12, 0.25, 0.40, 0.18],
        "preferred_demand_kw": [1.0, 2.0, 2.5, 1.5],
        "min_demand_kw": [0.4, 0.5, 0.5, 0.4],
        "max_demand_kw": [3.0, 3.0, 3.5, 3.0],
        "discomfort_weight": [0.10, 0.20, 0.15, 0.12],
        "baseload_kw": [0.3, 0.4, 0.4, 0.3],
        "pv_generation_kw": [0.0, 0.5, 1.0, 0.2],
        "chp": {
            "technology": "pem",
            "dispatch_mode": "power_led",
            "thermal_demand_kw": [2.0, 1.5, 1.0, 2.5],
            "ramp_cost_eur_per_kw2": 0.02,
        },
    }
    snap_f = copy.deepcopy(follower_payload)
    solve_hems_follower_response(follower_payload)
    assert follower_payload == snap_f

    game_payload: dict[str, Any] = {
        "wholesale_prices_eur_per_kwh": [0.06, 0.12, 0.22, 0.09],
        "congestion_weight_eur_per_kw2h": 0.02,
        "p_min_eur_per_kwh": 0.08,
        "p_max_eur_per_kwh": 0.45,
        "p_avg_max_eur_per_kwh": 0.25,
        "households": [
            {k: v for k, v in follower_payload.items() if k != "prices_eur_per_kwh"}
        ],
    }
    snap_g = copy.deepcopy(game_payload)
    solve_stackelberg_aggregator_game(game_payload)
    assert game_payload == snap_g


# ---------------------------------------------------------------------------
# 2. >= 100 Randomized Follower KKT Best-Response Checks vs SciPy SLSQP (< 1e-11)
# ---------------------------------------------------------------------------
def test_follower_best_response_120_randomized_vs_slsqp() -> None:
    rng = random.Random(34801)
    n_trials = 120
    max_obj_gap = 0.0
    max_kkt = 0.0

    for trial in range(n_trials):
        horizon = rng.choice([4, 6, 8, 12])
        dt = rng.choice([0.25, 0.5, 1.0])
        prices = [round(rng.uniform(0.03, 0.55), 4) for _ in range(horizon)]
        min_d = [round(rng.uniform(0.1, 0.8), 3) for _ in range(horizon)]
        max_d = [round(min_d[t] + rng.uniform(0.0, 3.0), 3) for t in range(horizon)]
        # Occasionally force a fixed slot min == max
        if trial % 7 == 0:
            max_d[0] = min_d[0]
        pref = [
            round(rng.uniform(min_d[t] - 0.3, max_d[t] + 0.3), 3)
            for t in range(horizon)
        ]
        alphas = [round(rng.uniform(0.05, 0.6), 4) for _ in range(horizon)]
        conserve = (trial % 5) != 0
        min_e = math.fsum(min_d) * dt
        max_e = math.fsum(max_d) * dt
        if trial % 13 == 0:
            target_e = min_e
        elif trial % 17 == 0:
            target_e = max_e
        else:
            frac = rng.uniform(0.05, 0.95)
            target_e = min_e + frac * (max_e - min_e)

        chp: dict[str, Any] | None = None
        if trial % 3 != 0:
            tech = rng.choice(["pem", "sofc", "stirling", "ice"])
            mode = "heat_led" if trial % 9 == 0 else "power_led"
            allow_dump = (trial % 2) == 0
            ramp_cost = (
                round(rng.uniform(0.01, 0.08), 3)
                if (trial % 4 == 0 and mode == "power_led")
                else 0.0
            )
            ramp_lim = (
                round(rng.uniform(0.2, 0.8), 2)
                if (mode == "heat_led" and trial % 18 == 0)
                else None
            )
            chp = {
                "technology": tech,
                "dispatch_mode": mode,
                "thermal_demand_kw": [
                    round(rng.uniform(0.0, 4.0), 3) for _ in range(horizon)
                ],
                "allow_heat_dump": allow_dump,
                "fuel_price_eur_per_kwh": round(rng.uniform(0.06, 0.14), 4),
                "modulation_cost_eur_per_kw2h": round(rng.uniform(0.03, 0.12), 4),
                "ramp_cost_eur_per_kw2": ramp_cost,
                "ramp_limit_kw_per_h": ramp_lim,
                "startup_cost_eur": 0.15 if trial % 6 == 0 else 0.0,
            }

        payload: dict[str, Any] = {
            "household_id": f"hh_{trial}",
            "prices_eur_per_kwh": prices,
            "preferred_demand_kw": pref,
            "min_demand_kw": min_d,
            "max_demand_kw": max_d,
            "discomfort_weight": alphas,
            "target_energy_kwh": target_e,
            "enforce_energy_conservation": conserve,
            "baseload_kw": [round(rng.uniform(0.0, 0.5), 3) for _ in range(horizon)],
            "pv_generation_kw": [
                round(rng.uniform(0.0, 1.0), 3) for _ in range(horizon)
            ],
            "timestep_hours": dt,
            "chp": chp,
        }

        res = solve_hems_follower_response(payload)
        slsqp_obj, slsqp_d, slsqp_g = _slsqp_follower_oracle(payload)

        obj_gap = abs(res["total_objective_eur"] - slsqp_obj)
        max_obj_gap = max(max_obj_gap, obj_gap)
        max_kkt = max(max_kkt, res["max_kkt_residual"])

        assert res["max_kkt_residual"] < 1e-12, (
            f"Trial {trial}: KKT={res['max_kkt_residual']}"
        )
        assert obj_gap < 1e-11, f"Trial {trial}: obj_gap={obj_gap}"
        # Primal parity (tighter tolerance on strictly convex unique minimizer)
        d_diff = float(np.max(np.abs(np.asarray(res["shiftable_demand_kw"]) - slsqp_d)))
        g_diff = float(np.max(np.abs(np.asarray(res["chp_electric_kw"]) - slsqp_g)))
        assert d_diff < 1e-5, f"Trial {trial}: d_diff={d_diff}"
        assert g_diff < 1e-4, f"Trial {trial}: g_diff={g_diff}"

        # Energy & thermal conservation checks
        if conserve:
            assert res["energy_balance_error_kwh"] < 1e-12
        if chp is not None:
            for t in range(horizon):
                q_th = res["chp_thermal_kw"][t]
                q_util = res["chp_heat_utilized_kw"][t]
                q_dump = res["chp_heat_dumped_kw"][t]
                q_aux = res["aux_boiler_thermal_kw"][t]
                h_t = chp["thermal_demand_kw"][t]
                assert q_util + q_dump == pytest.approx(q_th, abs=1e-12)
                assert q_util + q_aux == pytest.approx(h_t, abs=1e-12)

    assert max_kkt < 1e-12
    assert max_obj_gap < 1e-11


# ---------------------------------------------------------------------------
# 3. Exact Analytical Closed-Form Stackelberg Equilibrium Verification
# ---------------------------------------------------------------------------
def test_analytical_closed_form_stackelberg_profit_and_social_welfare() -> None:
    """For homogeneous interior households without CHP and active average-price
    cap, verify exact analytical closed-form prices & loads to < 1e-11.
    """
    n_steps = 8
    n_hh = 4
    alpha = 0.25
    beta = 0.04
    p_cap = 0.30
    w = [0.06, 0.07, 0.10, 0.16, 0.22, 0.18, 0.11, 0.08]
    ref_single = [0.8, 0.9, 1.2, 1.8, 2.4, 2.0, 1.3, 1.0]

    households = [
        {
            "household_id": f"h_{i}",
            "preferred_demand_kw": ref_single,
            "min_demand_kw": 0.0,
            "max_demand_kw": 10.0,
            "discomfort_weight": alpha,
        }
        for i in range(n_hh)
    ]

    # Profit-maximizing equilibrium
    res = solve_stackelberg_aggregator_game(
        {
            "wholesale_prices_eur_per_kwh": w,
            "households": households,
            "congestion_weight_eur_per_kw2h": beta,
            "p_min_eur_per_kwh": 0.01,
            "p_max_eur_per_kwh": 1.00,
            "p_avg_max_eur_per_kwh": p_cap,
            "objective": "profit",
        }
    )

    q_flat = [n_hh * r for r in ref_single]
    q_mean = math.fsum(q_flat) / n_steps
    w_mean = math.fsum(w) / n_steps
    k_elas = n_hh / alpha  # aggregate price sensitivity N / alpha

    expected_p: list[float] = []
    expected_q: list[float] = []
    for t in range(n_steps):
        dq = q_flat[t] - q_mean
        dw = w[t] - w_mean
        dp = ((1.0 + beta * k_elas) * dq + k_elas * dw) / (
            k_elas * (2.0 + beta * k_elas)
        )
        expected_p.append(p_cap + dp)
        expected_q.append(q_mean + (dq - k_elas * dw) / (2.0 + beta * k_elas))

    assert res["average_price_cap_active"] is True
    assert res["max_follower_kkt_residual"] < 1e-12
    for t in range(n_steps):
        assert res["equilibrium_prices_eur_per_kwh"][t] == pytest.approx(
            expected_p[t], abs=1e-11
        )
        assert res["aggregate_net_load_kw"][t] == pytest.approx(
            expected_q[t], abs=1e-11
        )
    assert res["scorecard"]["par_reduction_pct"] > 20.0

    # Social-welfare equilibrium: Pigouvian marginal-cost pricing p_t - bar_p = (w_t + beta*Q_t) - mean
    res_sw = solve_stackelberg_aggregator_game(
        {
            "wholesale_prices_eur_per_kwh": w,
            "households": households,
            "congestion_weight_eur_per_kw2h": beta,
            "p_min_eur_per_kwh": 0.01,
            "p_max_eur_per_kwh": 1.00,
            "p_avg_max_eur_per_kwh": p_cap,
            "objective": "social_welfare",
        }
    )
    p_sw = res_sw["equilibrium_prices_eur_per_kwh"]
    q_sw = res_sw["aggregate_net_load_kw"]
    mc_sw = [w[t] + beta * q_sw[t] for t in range(n_steps)]
    diffs = [p_sw[t] - mc_sw[t] for t in range(n_steps)]
    mean_diff = math.fsum(diffs) / n_steps
    for d in diffs:
        assert d == pytest.approx(mean_diff, abs=1e-10)
    assert res_sw["social_welfare_eur"] >= res["social_welfare_eur"] - 1e-10


# ---------------------------------------------------------------------------
# 4. >= 50 Randomized Bi-Level Stackelberg Equilibrium Checks vs SLSQP (< 1e-9 EUR)
# ---------------------------------------------------------------------------
def _make_random_community(rng: random.Random, trial: int) -> dict[str, Any]:
    horizon = rng.choice([4, 6, 8])
    dt = rng.choice([0.5, 1.0])
    # Diurnal-like wholesale spot prices
    base_w = rng.uniform(0.05, 0.12)
    amp_w = rng.uniform(0.04, 0.16)
    wholesale = [
        round(
            base_w
            + amp_w * (0.5 + 0.5 * math.sin(2.0 * math.pi * (t - 1) / horizon))
            + rng.uniform(-0.01, 0.01),
            4,
        )
        for t in range(horizon)
    ]

    n_hh = rng.randint(2, 5)
    households: list[dict[str, Any]] = []
    for h_idx in range(n_hh):
        # Peaked preferred demand
        peak_shift = rng.uniform(0.5, 2.2)
        pref = [
            round(
                0.7
                + peak_shift * (0.5 + 0.5 * math.sin(2.0 * math.pi * (t - 1) / horizon))
                + rng.uniform(0.0, 0.4),
                3,
            )
            for t in range(horizon)
        ]
        # Sometimes tight bounds to trigger follower kinks!
        if (trial + h_idx) % 3 == 0:
            min_d = [round(max(0.1, 0.55 * pref[t]), 3) for t in range(horizon)]
            max_d = [round(1.35 * pref[t] + 0.2, 3) for t in range(horizon)]
        else:
            min_d = [0.2] * horizon
            max_d = [4.0] * horizon
        alpha = round(rng.uniform(0.08, 0.40), 3)

        chp: dict[str, Any] | None = None
        if h_idx == 0 and trial % 2 == 0:
            tech = "pem" if trial % 4 == 0 else "sofc"
            chp = {
                "technology": tech,
                "dispatch_mode": "power_led" if trial % 6 != 0 else "heat_led",
                "thermal_demand_kw": [
                    round(rng.uniform(0.5, 3.5), 3) for _ in range(horizon)
                ],
                "allow_heat_dump": (trial % 4) != 0,
                "modulation_cost_eur_per_kw2h": round(rng.uniform(0.05, 0.15), 3),
                "ramp_cost_eur_per_kw2": 0.03 if trial % 10 == 0 else 0.0,
            }

        households.append(
            {
                "household_id": f"hh_{h_idx + 1}",
                "preferred_demand_kw": pref,
                "min_demand_kw": min_d,
                "max_demand_kw": max_d,
                "discomfort_weight": alpha,
                "enforce_energy_conservation": (trial % 11 != 0 or h_idx > 0),
                "baseload_kw": [
                    round(rng.uniform(0.1, 0.4), 3) for _ in range(horizon)
                ],
                "pv_generation_kw": [
                    round(rng.uniform(0.0, 0.6), 3) for _ in range(horizon)
                ],
                "chp": chp,
            }
        )

    p_min = round(rng.uniform(0.04, 0.12), 3)
    p_max = round(rng.uniform(0.28, 0.55), 3)
    # Mix active cap, loose cap, and uncapped cases
    if trial % 5 == 0:
        p_avg_max: float | None = None
    elif trial % 3 == 0:
        # Tight box + cap
        p_max = round(p_min + rng.uniform(0.10, 0.22), 3)
        p_avg_max = round(p_min + 0.55 * (p_max - p_min), 3)
    else:
        p_avg_max = round(rng.uniform(p_min + 0.08, p_max - 0.04), 3)

    objective = "social_welfare" if trial % 7 == 0 else "profit"
    beta = round(rng.uniform(0.005, 0.05), 4)

    return {
        "wholesale_prices_eur_per_kwh": wholesale,
        "households": households,
        "congestion_weight_eur_per_kw2h": beta,
        "p_min_eur_per_kwh": p_min,
        "p_max_eur_per_kwh": p_max,
        "p_avg_max_eur_per_kwh": p_avg_max,
        "objective": objective,
        "timestep_hours": dt,
    }


def test_stackelberg_equilibrium_55_randomized_vs_slsqp() -> None:
    rng = random.Random(34802)
    n_trials = 55
    active_cap_count = 0
    active_box_count = 0
    par_reduced_count = 0

    for trial in range(n_trials):
        payload = _make_random_community(rng, trial)
        res = solve_stackelberg_aggregator_game(payload)

        # Cross-check against independent SciPy SLSQP
        p_ours = np.asarray(res["equilibrium_prices_eur_per_kwh"], dtype=float)
        slsqp_obj, _ = _slsqp_leader_oracle(payload, extra_starts=[p_ours])

        obj_gap = abs(res["leader_objective_eur"] - slsqp_obj)
        assert obj_gap < 1e-9, (
            f"Trial {trial} ({payload['objective']}): "
            f"ours={res['leader_objective_eur']:.12f} vs slsqp={slsqp_obj:.12f}, gap={obj_gap:.3e}"
        )

        # Exact Stackelberg leader dominance
        assert res["leader_dominance_satisfied"] is True
        if payload["objective"] == "profit":
            assert res["leader_profit_eur"] >= res["baseline_leader_profit_eur"] - 1e-11
        else:
            assert (
                res["social_welfare_eur"] >= res["baseline_social_welfare_eur"] - 1e-11
            )

        # Exact follower best-response optimality (br_gap < 1e-11)
        assert res["max_follower_kkt_residual"] < 1e-12
        for hh_idx, hh_raw in enumerate(payload["households"]):
            hh_check = dict(hh_raw)
            hh_check["prices_eur_per_kwh"] = res["equilibrium_prices_eur_per_kwh"]
            hh_check["timestep_hours"] = payload["timestep_hours"]
            br_obj, _, _ = _slsqp_follower_oracle(hh_check)
            br_gap = abs(res["households"][hh_idx]["total_objective_eur"] - br_obj)
            assert br_gap < 1e-11, f"Trial {trial} hh {hh_idx}: br_gap={br_gap}"

        # Track coverage of active constraints and PAR reduction
        if res["average_price_cap_active"]:
            active_cap_count += 1
        p_lo = float(payload["p_min_eur_per_kwh"])
        p_hi = float(payload["p_max_eur_per_kwh"])
        if any(
            p <= p_lo + 1e-6 or p >= p_hi - 1e-6
            for p in res["equilibrium_prices_eur_per_kwh"]
        ):
            active_box_count += 1
        if res["scorecard"]["par_reduction_pct"] > 0.0:
            par_reduced_count += 1

        # Individual rationality under bill-cap protection
        assert (
            res["scorecard"]["individual_rationality_protected_all_satisfied"] is True
        )

    assert active_cap_count >= 15
    assert active_box_count >= 15
    assert par_reduced_count >= 45


# ---------------------------------------------------------------------------
# 5. >= 200 Dominance, Individual Rationality & Edge-Case Fuzz Trials
# ---------------------------------------------------------------------------
def test_stackelberg_210_dominance_and_edge_case_fuzz_trials() -> None:
    rng = random.Random(34803)
    for trial in range(210):
        # Include structured edge cases in the first 10 trials
        if trial == 0:
            # Single timestep T=1
            payload: dict[str, Any] = {
                "wholesale_prices_eur_per_kwh": [0.10],
                "households": [
                    {
                        "preferred_demand_kw": [2.0],
                        "min_demand_kw": [1.0],
                        "max_demand_kw": [3.0],
                        "discomfort_weight": 0.2,
                    }
                ],
                "p_min_eur_per_kwh": 0.15,
                "p_max_eur_per_kwh": 0.40,
                "p_avg_max_eur_per_kwh": 0.30,
            }
        elif trial == 1:
            # Zero flexibility (d_min == d_max) -> LP exact path
            payload = {
                "wholesale_prices_eur_per_kwh": [0.05, 0.15, 0.25, 0.10],
                "households": [
                    {
                        "preferred_demand_kw": [1.0, 2.0, 3.0, 1.5],
                        "min_demand_kw": [1.0, 2.0, 3.0, 1.5],
                        "max_demand_kw": [1.0, 2.0, 3.0, 1.5],
                        "discomfort_weight": 0.2,
                    }
                ],
                "p_min_eur_per_kwh": 0.10,
                "p_max_eur_per_kwh": 0.50,
                "p_avg_max_eur_per_kwh": 0.25,
            }
        elif trial == 2:
            # Degenerate tight retail bounds p_min == p_max
            payload = {
                "wholesale_prices_eur_per_kwh": [0.05, 0.12, 0.20, 0.08],
                "households": [
                    {
                        "preferred_demand_kw": [1.0, 2.0, 2.5, 1.2],
                        "min_demand_kw": 0.3,
                        "max_demand_kw": 4.0,
                    }
                ],
                "p_min_eur_per_kwh": 0.25,
                "p_max_eur_per_kwh": 0.25,
                "p_avg_max_eur_per_kwh": 0.25,
            }
        elif trial == 3:
            # Zero congestion weight beta == 0 & negative wholesale prices
            payload = {
                "wholesale_prices_eur_per_kwh": [-0.04, -0.02, 0.18, 0.25],
                "congestion_weight_eur_per_kw2h": 0.0,
                "households": [
                    {
                        "preferred_demand_kw": [0.8, 1.0, 2.8, 2.2],
                        "min_demand_kw": 0.2,
                        "max_demand_kw": 4.0,
                        "discomfort_weight": 0.15,
                    }
                ],
                "p_min_eur_per_kwh": 0.02,
                "p_max_eur_per_kwh": 0.45,
                "p_avg_max_eur_per_kwh": 0.22,
            }
        elif trial == 4:
            # Net-exporting prosumer community (high PV + CHP -> negative mean load)
            payload = {
                "wholesale_prices_eur_per_kwh": [0.05, 0.08, 0.20, 0.15],
                "households": [
                    {
                        "preferred_demand_kw": [0.5, 0.6, 0.8, 0.5],
                        "min_demand_kw": 0.2,
                        "max_demand_kw": 2.0,
                        "pv_generation_kw": [1.0, 2.5, 2.0, 0.5],
                        "chp": {
                            "technology": "sofc",
                            "dispatch_mode": "power_led",
                            "thermal_demand_kw": [2.0, 2.0, 2.0, 2.0],
                        },
                    }
                ],
                "p_min_eur_per_kwh": 0.05,
                "p_max_eur_per_kwh": 0.40,
                "p_avg_max_eur_per_kwh": 0.22,
            }
        elif trial == 5:
            # All-zero net load (PAR edge case)
            payload = {
                "wholesale_prices_eur_per_kwh": [0.08, 0.10, 0.12, 0.09],
                "households": [
                    {
                        "preferred_demand_kw": [0.0, 0.0, 0.0, 0.0],
                        "min_demand_kw": 0.0,
                        "max_demand_kw": 0.0,
                    }
                ],
                "p_min_eur_per_kwh": 0.10,
                "p_max_eur_per_kwh": 0.30,
                "p_avg_max_eur_per_kwh": 0.20,
            }
        elif trial == 6:
            # Large coupled horizon T=72 exercising Spectral Projected Gradient path (T > 64)
            t_big = 72
            w_big = [
                0.08 + 0.09 * math.sin(2.0 * math.pi * t / 24.0) for t in range(t_big)
            ]
            pref_big = [
                1.5 + 0.9 * math.sin(2.0 * math.pi * (t - 6) / 24.0)
                for t in range(t_big)
            ]
            payload = {
                "wholesale_prices_eur_per_kwh": w_big,
                "households": [
                    {
                        "preferred_demand_kw": pref_big,
                        "min_demand_kw": 0.3,
                        "max_demand_kw": 4.0,
                        "discomfort_weight": 0.18,
                    },
                    {
                        "preferred_demand_kw": [1.2 * x for x in pref_big],
                        "min_demand_kw": 0.4,
                        "max_demand_kw": 5.0,
                        "discomfort_weight": 0.25,
                        "chp": {
                            "technology": "pem",
                            "dispatch_mode": "power_led",
                            "thermal_demand_kw": [2.0] * t_big,
                        },
                    },
                ],
                "congestion_weight_eur_per_kw2h": 0.015,
                "p_min_eur_per_kwh": 0.06,
                "p_max_eur_per_kwh": 0.48,
                "p_avg_max_eur_per_kwh": 0.26,
            }
        elif trial == 7:
            # Time-varying retail bounds p_min[t], p_max[t] without average cap
            payload = {
                "wholesale_prices_eur_per_kwh": [0.04, 0.09, 0.21, 0.14],
                "households": [
                    {
                        "preferred_demand_kw": [1.0, 1.5, 3.0, 2.0],
                        "min_demand_kw": 0.4,
                        "max_demand_kw": 4.0,
                        "discomfort_weight": 0.2,
                    }
                ],
                "p_min_eur_per_kwh": [0.05, 0.08, 0.12, 0.07],
                "p_max_eur_per_kwh": [0.22, 0.30, 0.55, 0.35],
                "flat_tariff_eur_per_kwh": 0.20,
            }
        elif trial == 8:
            # Peak-heavy inflexible household + flexible household -> exercises bill-cap IR rebate
            payload = {
                "wholesale_prices_eur_per_kwh": [0.05, 0.06, 0.24, 0.28],
                "households": [
                    {
                        "household_id": "peak_inflexible",
                        "preferred_demand_kw": [0.2, 0.2, 4.0, 4.0],
                        "min_demand_kw": [0.2, 0.2, 3.9, 3.9],
                        "max_demand_kw": [0.2, 0.2, 4.1, 4.1],
                        "discomfort_weight": 2.0,
                    },
                    {
                        "household_id": "flexible",
                        "preferred_demand_kw": [1.5, 1.5, 2.0, 2.0],
                        "min_demand_kw": 0.2,
                        "max_demand_kw": 5.0,
                        "discomfort_weight": 0.10,
                    },
                ],
                "congestion_weight_eur_per_kw2h": 0.03,
                "p_min_eur_per_kwh": 0.05,
                "p_max_eur_per_kwh": 0.55,
                "p_avg_max_eur_per_kwh": 0.28,
            }
        elif trial == 9:
            # Zero-efficiency thermal (eta_th == 0.0) fuel cell + no heat dump
            payload = {
                "wholesale_prices_eur_per_kwh": [0.06, 0.12, 0.24, 0.14],
                "households": [
                    {
                        "preferred_demand_kw": [1.0, 1.5, 2.5, 1.5],
                        "min_demand_kw": 0.3,
                        "max_demand_kw": 3.5,
                        "chp": {
                            "technology": "custom",
                            "eta_e": 0.50,
                            "eta_th": 0.0,
                            "min_electric_kw": 0.0,
                            "max_electric_kw": 1.5,
                            "dispatch_mode": "power_led",
                            "allow_heat_dump": True,
                            "thermal_demand_kw": [0.0, 0.0, 0.0, 0.0],
                        },
                    }
                ],
                "p_min_eur_per_kwh": 0.08,
                "p_max_eur_per_kwh": 0.45,
                "p_avg_max_eur_per_kwh": 0.25,
            }
        else:
            payload = _make_random_community(rng, trial)

        res = solve_stackelberg_aggregator_game(payload)

        # Leader dominance
        assert res["leader_dominance_satisfied"] is True, (
            f"Trial {trial}: dominance failed"
        )
        # Exact follower KKT
        assert res["max_follower_kkt_residual"] < 1e-12, f"Trial {trial}: KKT failed"
        # Feasibility of retail prices
        p_eq = res["equilibrium_prices_eur_per_kwh"]
        n = len(p_eq)
        p_min_raw = payload.get("p_min_eur_per_kwh", 0.05)
        p_max_raw = payload.get("p_max_eur_per_kwh", 0.60)
        p_lo = (
            [p_min_raw] * n if isinstance(p_min_raw, (int, float)) else list(p_min_raw)
        )
        p_hi = (
            [p_max_raw] * n if isinstance(p_max_raw, (int, float)) else list(p_max_raw)
        )
        for t in range(n):
            assert p_lo[t] - 1e-10 <= p_eq[t] <= p_hi[t] + 1e-10
        cap = payload.get("p_avg_max_eur_per_kwh")
        if cap is not None:
            assert res["average_price_eur_per_kwh"] <= cap + 1e-10

        # Individual rationality under bill-cap protection
        sc = res["scorecard"]
        assert sc["individual_rationality_protected_all_satisfied"] is True
        for hh_d in sc["per_household_deltas"]:
            assert (
                hh_d["bill_stackelberg_protected_eur"] <= hh_d["bill_flat_eur"] + 1e-9
            )
            assert (
                hh_d["total_cost_stackelberg_protected_eur"]
                <= hh_d["total_cost_flat_eur"] + 1e-9
            )
        if trial == 8:
            assert sc["households_needing_bill_cap_count"] >= 1
            assert sc["total_bill_cap_rebate_eur"] > 0.0


# ---------------------------------------------------------------------------
# 6. 8,760-Hour Annual Multi-Day Run (365 days x 24h)
# ---------------------------------------------------------------------------
def test_annual_8760h_multi_day_stackelberg_simulation() -> None:
    horizon = 8760
    days = 365

    # Deterministic realistic seasonal EPEX spot prices + diurnal residential loads
    wholesale: list[float] = []
    pref_ev_hvac: list[float] = []
    pref_pem: list[float] = []
    pref_sofc: list[float] = []
    pref_pv: list[float] = []
    thermal_winter_profile: list[float] = []
    pv_profile: list[float] = []

    for h in range(horizon):
        day = h // 24
        hour = h % 24
        season = math.cos(2.0 * math.pi * (day - 15) / days)  # +1 Jan, -1 Jul
        diurnal = 0.5 - 0.5 * math.cos(2.0 * math.pi * (hour - 4) / 24.0)
        evening_peak = math.exp(-0.5 * ((hour - 19) / 2.5) ** 2)
        morning_peak = math.exp(-0.5 * ((hour - 8) / 2.0) ** 2)

        w_t = 0.075 + 0.025 * season + 0.055 * evening_peak + 0.025 * morning_peak
        wholesale.append(round(w_t, 5))

        pref_ev_hvac.append(round(0.9 + 1.8 * evening_peak + 0.7 * morning_peak, 4))
        pref_pem.append(round(0.7 + 1.1 * evening_peak + 0.5 * diurnal, 4))
        pref_sofc.append(round(0.8 + 1.0 * evening_peak + 0.4 * morning_peak, 4))
        pref_pv.append(round(0.6 + 1.2 * evening_peak + 0.3 * diurnal, 4))

        # Heating demand highest in winter & mornings/evenings
        th_t = max(
            0.2, (2.2 + 1.6 * season) * (0.6 + 0.4 * (morning_peak + evening_peak))
        )
        thermal_winter_profile.append(round(th_t, 4))

        # Solar PV highest in summer midday
        solar_el = (
            max(0.0, math.sin(math.pi * (hour - 6) / 12.0)) if 6 <= hour <= 18 else 0.0
        )
        pv_profile.append(round((1.8 - 1.1 * season) * solar_el, 4))

    res = solve_stackelberg_aggregator_game(
        {
            "wholesale_prices_eur_per_kwh": wholesale,
            "congestion_weight_eur_per_kw2h": 0.018,
            "p_min_eur_per_kwh": 0.08,
            "p_max_eur_per_kwh": 0.52,
            "p_avg_max_eur_per_kwh": 0.28,
            "block_hours": 24,
            "households": [
                {
                    "household_id": "hh_ev_hvac",
                    "preferred_demand_kw": pref_ev_hvac,
                    "min_demand_kw": 0.3,
                    "max_demand_kw": 4.5,
                    "discomfort_weight": 0.14,
                    "baseload_kw": 0.25,
                },
                {
                    "household_id": "hh_pem_chp",
                    "preferred_demand_kw": pref_pem,
                    "min_demand_kw": 0.2,
                    "max_demand_kw": 3.5,
                    "discomfort_weight": 0.20,
                    "chp": {
                        "technology": "pem",
                        "dispatch_mode": "power_led",
                        "thermal_demand_kw": thermal_winter_profile,
                    },
                },
                {
                    "household_id": "hh_sofc_heat_led",
                    "preferred_demand_kw": pref_sofc,
                    "min_demand_kw": 0.25,
                    "max_demand_kw": 3.5,
                    "discomfort_weight": 0.22,
                    "chp": {
                        "technology": "sofc",
                        "dispatch_mode": "heat_led",
                        "thermal_demand_kw": thermal_winter_profile,
                    },
                },
                {
                    "household_id": "hh_pv_prosumer",
                    "preferred_demand_kw": pref_pv,
                    "min_demand_kw": 0.2,
                    "max_demand_kw": 3.5,
                    "discomfort_weight": 0.16,
                    "pv_generation_kw": pv_profile,
                },
            ],
        }
    )

    assert res["horizon_steps"] == 8760
    assert res["num_blocks"] == 365
    assert len(res["equilibrium_prices_eur_per_kwh"]) == 8760
    assert len(res["aggregate_net_load_kw"]) == 8760
    assert res["max_follower_kkt_residual"] < 1e-12
    assert res["leader_dominance_satisfied"] is True
    assert res["average_price_eur_per_kwh"] <= 0.28 + 1e-10

    sc = res["scorecard"]
    assert sc["aggregator_profit_delta_eur"] > 0.0
    assert sc["par_reduction_pct"] > 5.0
    assert sc["feeder_peak_reduction_kw"] > 0.5
    assert sc["chp_electric_generation_stackelberg_kwh"] > 0.0
    assert sc["chp_thermal_generation_stackelberg_kwh"] > 0.0
    assert sc["chp_fuel_stackelberg_kwh"] > 0.0
    assert sc["individual_rationality_protected_all_satisfied"] is True


def test_multi_day_with_explicit_daily_and_scalar_target_energy() -> None:
    """Exercise multi-day slicing with daily_target_energy_kwh and scalar target_energy_kwh."""
    wholesale = [0.08, 0.18, 0.22, 0.10, 0.09, 0.20, 0.25, 0.11]
    res = solve_stackelberg_aggregator_game(
        {
            "wholesale_prices_eur_per_kwh": wholesale,
            "block_hours": 4,
            "p_min_eur_per_kwh": 0.08,
            "p_max_eur_per_kwh": 0.45,
            "p_avg_max_eur_per_kwh": 0.26,
            "households": [
                {
                    "household_id": "hh_daily_list",
                    "preferred_demand_kw": [1.0, 2.0, 2.5, 1.0, 1.0, 2.2, 2.6, 1.2],
                    "min_demand_kw": 0.3,
                    "max_demand_kw": 4.0,
                    "daily_target_energy_kwh": [6.5, 7.0],
                },
                {
                    "household_id": "hh_scalar_target",
                    "preferred_demand_kw": [1.0, 1.5, 2.0, 1.0, 1.0, 1.5, 2.0, 1.0],
                    "min_demand_kw": 0.2,
                    "target_energy_kwh": 11.0,
                },
                {
                    "household_id": "hh_zero_pref_scalar",
                    "preferred_demand_kw": [0.0] * 8,
                    "min_demand_kw": 0.0,
                    "max_demand_kw": 2.0,
                    "target_energy_kwh": 4.0,
                },
            ],
        }
    )
    assert res["num_blocks"] == 2
    assert res["max_follower_kkt_residual"] < 1e-12
    assert res["households"][0]["total_shiftable_energy_kwh"] == pytest.approx(
        13.5, abs=1e-10
    )
    assert res["households"][1]["total_shiftable_energy_kwh"] == pytest.approx(
        11.0, abs=1e-10
    )
    assert res["households"][2]["total_shiftable_energy_kwh"] == pytest.approx(
        4.0, abs=1e-10
    )


# ---------------------------------------------------------------------------
# 7. Validation & Error Handling Tests
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("bad_payload", "match"),
    [
        ("not-a-dict", "payload must be a mapping"),
        ({"prices_eur_per_kwh": "bad"}, "non-empty sequence"),
        ({"prices_eur_per_kwh": []}, "non-empty"),
        (
            {
                "prices_eur_per_kwh": [float("nan")],
                "preferred_demand_kw": [1.0],
            },
            "finite",
        ),
        (
            {
                "prices_eur_per_kwh": [True],
                "preferred_demand_kw": [1.0],
            },
            "finite number",
        ),
        (
            {
                "prices_eur_per_kwh": [0.2],
                "preferred_demand_kw": [1.0],
                "timestep_hours": 0.0,
            },
            "timestep_hours",
        ),
        (
            {
                "prices_eur_per_kwh": [0.2],
                "preferred_demand_kw": [1.0],
                "grid_co2_kg_per_kwh": -0.1,
            },
            "grid_co2",
        ),
        (
            {
                "prices_eur_per_kwh": [0.2, 0.3],
                "preferred_demand_kw": [1.0],
            },
            "length 2",
        ),
        (
            {
                "prices_eur_per_kwh": [0.2],
                "preferred_demand_kw": [1.0],
                "min_demand_kw": 2.0,
                "max_demand_kw": 1.0,
            },
            "max_demand_kw",
        ),
        (
            {
                "prices_eur_per_kwh": [0.2],
                "preferred_demand_kw": [1.0],
                "discomfort_weight": 0.0,
            },
            "discomfort_weight",
        ),
        (
            {
                "prices_eur_per_kwh": [0.2, 0.3],
                "preferred_demand_kw": [1.0, 1.0],
                "min_demand_kw": 0.5,
                "max_demand_kw": 1.5,
                "target_energy_kwh": 5.0,
            },
            "outside feasible range",
        ),
        (
            {
                "prices_eur_per_kwh": [0.2],
                "preferred_demand_kw": [1.0],
                "pv_generation_kw": [-0.5],
            },
            "pv_generation_kw",
        ),
        (
            {
                "prices_eur_per_kwh": [0.2],
                "preferred_demand_kw": [1.0],
                "chp": "invalid",
            },
            "chp must be a mapping",
        ),
        (
            {
                "prices_eur_per_kwh": [0.2],
                "preferred_demand_kw": [1.0],
                "chp": {"technology": "nuclear"},
            },
            "Unsupported chp technology",
        ),
        (
            {
                "prices_eur_per_kwh": [0.2],
                "preferred_demand_kw": [1.0],
                "chp": {"dispatch_mode": "random"},
            },
            "Unsupported chp dispatch_mode",
        ),
        (
            {
                "prices_eur_per_kwh": [0.2],
                "preferred_demand_kw": [1.0],
                "chp": {"eta_e": 1.2},
            },
            "eta_e",
        ),
        (
            {
                "prices_eur_per_kwh": [0.2],
                "preferred_demand_kw": [1.0],
                "chp": {"eta_th": -0.1},
            },
            "eta_th",
        ),
        (
            {
                "prices_eur_per_kwh": [0.2],
                "preferred_demand_kw": [1.0],
                "chp": {"eta_e": 0.6, "eta_th": 0.5},
            },
            "eta_e \\+ chp.eta_th",
        ),
        (
            {
                "prices_eur_per_kwh": [0.2],
                "preferred_demand_kw": [1.0],
                "chp": {"min_electric_kw": -0.5},
            },
            "min_electric_kw",
        ),
        (
            {
                "prices_eur_per_kwh": [0.2],
                "preferred_demand_kw": [1.0],
                "chp": {"min_electric_kw": 2.0, "max_electric_kw": 1.0},
            },
            "max_electric_kw",
        ),
        (
            {
                "prices_eur_per_kwh": [0.2],
                "preferred_demand_kw": [1.0],
                "chp": {"nominal_electric_kw": -1.0},
            },
            "nominal_electric_kw",
        ),
        (
            {
                "prices_eur_per_kwh": [0.2],
                "preferred_demand_kw": [1.0],
                "chp": {"fuel_price_eur_per_kwh": -0.1},
            },
            "fuel_price",
        ),
        (
            {
                "prices_eur_per_kwh": [0.2],
                "preferred_demand_kw": [1.0],
                "chp": {"om_cost_eur_per_kwh_e": -0.1},
            },
            "om_cost",
        ),
        (
            {
                "prices_eur_per_kwh": [0.2],
                "preferred_demand_kw": [1.0],
                "chp": {"modulation_cost_eur_per_kw2h": 0.0},
            },
            "modulation_cost",
        ),
        (
            {
                "prices_eur_per_kwh": [0.2],
                "preferred_demand_kw": [1.0],
                "chp": {"ramp_cost_eur_per_kw2": -0.1},
            },
            "ramp_cost",
        ),
        (
            {
                "prices_eur_per_kwh": [0.2],
                "preferred_demand_kw": [1.0],
                "chp": {"ramp_limit_kw_per_h": -0.5},
            },
            "ramp_limit",
        ),
        (
            {
                "prices_eur_per_kwh": [0.2],
                "preferred_demand_kw": [1.0],
                "chp": {"startup_cost_eur": -1.0},
            },
            "startup_cost",
        ),
        (
            {
                "prices_eur_per_kwh": [0.2],
                "preferred_demand_kw": [1.0],
                "chp": {"boiler_efficiency": 0.0},
            },
            "boiler_efficiency",
        ),
        (
            {
                "prices_eur_per_kwh": [0.2],
                "preferred_demand_kw": [1.0],
                "chp": {"fuel_co2_kg_per_kwh": -0.1},
            },
            "fuel_co2",
        ),
        (
            {
                "prices_eur_per_kwh": [0.2],
                "preferred_demand_kw": [1.0],
                "chp": {"thermal_demand_kw": [-1.0]},
            },
            "thermal_demand_kw",
        ),
        (
            {
                "prices_eur_per_kwh": [0.2],
            },
            "is required",
        ),
        (
            {
                "prices_eur_per_kwh": [0.2],
                "preferred_demand_kw": "bad",
            },
            "sequence of floats",
        ),
        (
            {
                "prices_eur_per_kwh": [0.2],
                "preferred_demand_kw": [1.0],
                "enforce_energy_conservation": "yes",
            },
            "must be a bool",
        ),
    ],
)
def test_follower_validation_errors(bad_payload: Any, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        solve_hems_follower_response(bad_payload)


def test_chp_strong_ramp_regime_transitions_and_direct_helpers() -> None:
    """Exercise strong quadratic ramp coupling across all 5 CHP regimes and verify vs SLSQP."""
    payload: dict[str, Any] = {
        "household_id": "hh_ramp_heavy",
        "prices_eur_per_kwh": [0.02, 0.55, 0.04, 0.48, 0.25, 0.02, 0.60, 0.03],
        "preferred_demand_kw": [1.0, 2.0, 1.5, 2.2, 1.8, 1.0, 2.4, 1.2],
        "min_demand_kw": 0.2,
        "max_demand_kw": 4.0,
        "discomfort_weight": 0.18,
        "chp": {
            "technology": "pem",
            "dispatch_mode": "power_led",
            "min_electric_kw": 0.2,
            "max_electric_kw": 1.6,
            "nominal_electric_kw": 0.2,
            "fuel_price_eur_per_kwh": 0.095,
            "modulation_cost_eur_per_kw2h": 0.05,
            "ramp_cost_eur_per_kw2": 0.40,
            "thermal_demand_kw": [0.0, 1.4, 0.8, 1.2, 1.0, 0.0, 1.3, 0.5],
            "allow_heat_dump": True,
        },
    }
    res = solve_hems_follower_response(payload)
    slsqp_obj, slsqp_d, slsqp_g = _slsqp_follower_oracle(payload)
    assert res["max_kkt_residual"] < 1e-12
    assert abs(res["total_objective_eur"] - slsqp_obj) < 1e-11
    assert (
        float(np.max(np.abs(np.asarray(res["shiftable_demand_kw"]) - slsqp_d))) < 1e-5
    )
    assert float(np.max(np.abs(np.asarray(res["chp_electric_kw"]) - slsqp_g))) < 1e-4

    # Also test strong ramp with allow_heat_dump=False and zero thermal slot (hi == g_min)
    payload_nodump = copy.deepcopy(payload)
    payload_nodump["chp"]["allow_heat_dump"] = False
    res_nd = solve_hems_follower_response(payload_nodump)
    slsqp_obj_nd, _, _ = _slsqp_follower_oracle(payload_nodump)
    assert res_nd["max_kkt_residual"] < 1e-12
    assert abs(res_nd["total_objective_eur"] - slsqp_obj_nd) < 1e-11

    # Exercise direct kink polish helper on a slightly perturbed interior/kink point
    w = [0.06, 0.14, 0.28, 0.10]
    specs = [
        mod._parse_follower_spec(
            {
                "household_id": "h1",
                "preferred_demand_kw": [0.8, 1.6, 2.6, 1.0],
                "min_demand_kw": 0.3,
                "max_demand_kw": 3.5,
                "discomfort_weight": 0.15,
                "chp": {
                    "technology": "pem",
                    "dispatch_mode": "power_led",
                    "thermal_demand_kw": [1.0, 1.2, 0.8, 1.0],
                },
            },
            4,
            1.0,
            0.389,
            "h1",
        )
    ]
    p_min = [0.08] * 4
    p_max = [0.50] * 4
    # Uncapped polish (coordinate branch)
    ev0 = mod._evaluate_leader([0.20, 0.20, 0.20, 0.20], specs, w, 0.02, 1.0, "profit")
    pol_uncapped = mod._kink_polish_leader(
        ev0, specs, w, 0.02, 1.0, p_min, p_max, None, "profit"
    )
    assert pol_uncapped.objective_eur >= ev0.objective_eur
    # Capped polish (pairwise branch)
    ev1 = mod._evaluate_leader([0.25, 0.25, 0.25, 0.25], specs, w, 0.02, 1.0, "profit")
    pol_capped = mod._kink_polish_leader(
        ev1, specs, w, 0.02, 1.0, p_min, p_max, 1.0, "profit"
    )
    assert pol_capped.objective_eur >= ev1.objective_eur

    # Time-varying disjoint retail bounds (max(p_min) > min(p_max)) with p_avg_max
    res_disjoint = solve_stackelberg_aggregator_game(
        {
            "wholesale_prices_eur_per_kwh": [0.05, 0.25],
            "households": [{"preferred_demand_kw": [1.0, 2.0]}],
            "p_min_eur_per_kwh": [0.05, 0.30],
            "p_max_eur_per_kwh": [0.20, 0.50],
            "p_avg_max_eur_per_kwh": 0.25,
        }
    )
    assert res_disjoint["max_follower_kkt_residual"] < 1e-12
    assert res_disjoint["average_price_eur_per_kwh"] <= 0.25 + 1e-10


@pytest.mark.parametrize(
    ("bad_payload", "match"),
    [
        ("bad", "payload must be a mapping"),
        (
            {"wholesale_prices_eur_per_kwh": "bad", "households": [{}]},
            "non-empty sequence",
        ),
        ({"wholesale_prices_eur_per_kwh": [], "households": [{}]}, "non-empty"),
        (
            {"wholesale_prices_eur_per_kwh": [0.1], "households": "bad"},
            "non-empty sequence",
        ),
        ({"wholesale_prices_eur_per_kwh": [0.1], "households": []}, "non-empty"),
        (
            {"wholesale_prices_eur_per_kwh": [0.1], "households": ["bad"]},
            "must be a mapping",
        ),
        (
            {
                "wholesale_prices_eur_per_kwh": [0.1],
                "households": [{"preferred_demand_kw": [1.0]}],
                "timestep_hours": -1.0,
            },
            "timestep_hours",
        ),
        (
            {
                "wholesale_prices_eur_per_kwh": [0.1],
                "households": [{"preferred_demand_kw": [1.0]}],
                "congestion_weight_eur_per_kw2h": -0.01,
            },
            "congestion_weight",
        ),
        (
            {
                "wholesale_prices_eur_per_kwh": [0.1],
                "households": [{"preferred_demand_kw": [1.0]}],
                "objective": "revenue",
            },
            "Unsupported objective",
        ),
        (
            {
                "wholesale_prices_eur_per_kwh": [0.1],
                "households": [{"preferred_demand_kw": [1.0]}],
                "grid_co2_kg_per_kwh": -0.2,
            },
            "grid_co2",
        ),
        (
            {
                "wholesale_prices_eur_per_kwh": [0.1],
                "households": [{"preferred_demand_kw": [1.0]}],
                "p_min_eur_per_kwh": 0.4,
                "p_max_eur_per_kwh": 0.2,
            },
            "p_max_eur_per_kwh",
        ),
        (
            {
                "wholesale_prices_eur_per_kwh": [0.1, 0.2],
                "households": [{"preferred_demand_kw": [1.0, 1.0]}],
                "p_min_eur_per_kwh": 0.2,
                "p_max_eur_per_kwh": 0.5,
                "p_avg_max_eur_per_kwh": 0.15,
            },
            "below average",
        ),
        (
            {
                "wholesale_prices_eur_per_kwh": [0.1, 0.2],
                "households": [{"preferred_demand_kw": [1.0, 1.0]}],
                "block_hours": 0.0,
            },
            "block_hours",
        ),
        (
            {
                "wholesale_prices_eur_per_kwh": [0.1, 0.2],
                "households": [{"preferred_demand_kw": [1.0, 1.0]}],
                "timestep_hours": 1.0,
                "block_hours": 1.5,
            },
            "integer multiple",
        ),
        (
            {
                "wholesale_prices_eur_per_kwh": [0.1, 0.2, 0.3, 0.4],
                "households": [{"preferred_demand_kw": [1.0, 1.0]}],
                "block_hours": 2,
            },
            "length 4",
        ),
        (
            {
                "wholesale_prices_eur_per_kwh": [0.1, 0.2, 0.3, 0.4],
                "households": [
                    {
                        "preferred_demand_kw": [1.0, 1.0, 1.0, 1.0],
                        "daily_target_energy_kwh": "bad",
                    }
                ],
                "block_hours": 2,
            },
            "daily_target_energy_kwh",
        ),
        (
            {
                "wholesale_prices_eur_per_kwh": [0.1, 0.2, 0.3, 0.4],
                "households": [
                    {
                        "preferred_demand_kw": [1.0, 1.0, 1.0, 1.0],
                        "chp": {"thermal_demand_kw": [1.0, 1.0]},
                    }
                ],
                "block_hours": 2,
            },
            "thermal_demand_kw",
        ),
        (
            {
                "wholesale_prices_eur_per_kwh": [0.1, 0.2, 0.3, 0.4],
                "households": [
                    {
                        "preferred_demand_kw": [1.0, 1.0, 1.0, 1.0],
                        "baseload_kw": "bad",
                    }
                ],
                "block_hours": 2,
            },
            "float or sequence",
        ),
        (
            {
                "wholesale_prices_eur_per_kwh": [0.1, 0.2, 0.3, 0.4],
                "households": [
                    {
                        "preferred_demand_kw": [1.0, 1.0, 1.0, 1.0],
                        "chp": "bad",
                    }
                ],
                "block_hours": 2,
            },
            "chp must be a mapping",
        ),
        (
            {
                "wholesale_prices_eur_per_kwh": [0.1, 0.2],
                "households": [
                    {
                        "preferred_demand_kw": [1.0, 1.0],
                        "grid_co2_kg_per_kwh": -0.5,
                    }
                ],
            },
            "grid_co2",
        ),
    ],
)
def test_game_validation_errors(bad_payload: Any, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        solve_stackelberg_aggregator_game(bad_payload)


# ---------------------------------------------------------------------------
# 8. R2 Regression Tests for Verifier-Identified Edge Cases
# ---------------------------------------------------------------------------
def test_r2_regression_t1_non_conserving_demand_bound_kink() -> None:
    """T=1 non-conserving follower clamped at d_min at p=p_avg_max must find
    the strictly better interior optimum p ≈ 0.26976744 (profit ≈ 0.091163).
    """
    payload: dict[str, Any] = {
        "wholesale_prices_eur_per_kwh": [0.12],
        "congestion_weight_eur_per_kw2h": 0.03,
        "p_min_eur_per_kwh": 0.05,
        "p_max_eur_per_kwh": 0.40,
        "p_avg_max_eur_per_kwh": 0.30,
        "households": [
            {
                "household_id": "hh_elastic_t1",
                "preferred_demand_kw": [2.0],
                "min_demand_kw": [0.5],
                "max_demand_kw": [3.0],
                "discomfort_weight": 0.20,
                "enforce_energy_conservation": False,
            }
        ],
    }
    res = solve_stackelberg_aggregator_game(payload)
    p_ours = np.asarray(res["equilibrium_prices_eur_per_kwh"], dtype=float)
    slsqp_obj, _ = _slsqp_leader_oracle(payload, extra_starts=[p_ours])

    assert res["equilibrium_prices_eur_per_kwh"][0] == pytest.approx(
        11.6 / 43.0, abs=1e-7
    )
    assert res["leader_profit_eur"] == pytest.approx(0.0911627907, abs=1e-7)
    assert res["leader_profit_eur"] > res["baseline_leader_profit_eur"] + 4.9e-3
    assert abs(res["leader_objective_eur"] - slsqp_obj) < 1e-9
    assert res["max_follower_kkt_residual"] < 1e-12


def test_r2_regression_social_welfare_sofc_power_led_uncapped() -> None:
    """Uncapped social_welfare with SOFC power-led CHP must escape the high-price
    CHP-saturated plateau and match multi-start SciPy SLSQP to < 1e-9 EUR.
    """
    payload: dict[str, Any] = {
        "wholesale_prices_eur_per_kwh": [0.05, 0.09, 0.16, 0.14, 0.12, 0.05],
        "congestion_weight_eur_per_kw2h": 0.0,
        "p_min_eur_per_kwh": 0.10,
        "p_max_eur_per_kwh": 0.54,
        "p_avg_max_eur_per_kwh": None,
        "objective": "social_welfare",
        "households": [
            {
                "household_id": "hh_sofc_1",
                "preferred_demand_kw": [1.0, 1.4, 2.2, 2.0, 1.6, 1.1],
                "min_demand_kw": 0.2,
                "max_demand_kw": 4.0,
                "discomfort_weight": 0.20,
                "chp": {
                    "technology": "sofc",
                    "dispatch_mode": "power_led",
                    "thermal_demand_kw": [1.5, 1.8, 2.0, 1.6, 1.4, 1.2],
                    "allow_heat_dump": True,
                },
            },
            {
                "household_id": "hh_sofc_2",
                "preferred_demand_kw": [0.8, 1.2, 2.5, 2.1, 1.5, 0.9],
                "min_demand_kw": 0.2,
                "max_demand_kw": 4.0,
                "discomfort_weight": 0.18,
                "chp": {
                    "technology": "sofc",
                    "dispatch_mode": "power_led",
                    "thermal_demand_kw": [1.2, 1.5, 1.8, 1.5, 1.3, 1.0],
                    "allow_heat_dump": True,
                },
            },
        ],
    }
    res = solve_stackelberg_aggregator_game(payload)
    p_ours = np.asarray(res["equilibrium_prices_eur_per_kwh"], dtype=float)
    slsqp_obj, _ = _slsqp_leader_oracle(payload, extra_starts=[p_ours])

    # Must strictly beat the flat/saturated baseline and match SLSQP to < 1e-9 EUR
    assert res["social_welfare_eur"] > res["baseline_social_welfare_eur"] + 0.1
    assert abs(res["leader_objective_eur"] - slsqp_obj) < 1e-9
    assert res["max_follower_kkt_residual"] < 1e-12


def test_r2_regression_bimodal_non_concave_chp_kink_profit() -> None:
    """Non-concave power-led CHP turn-on kink with negative wholesale margin
    and binding average-price cap must find the global optimum matching SLSQP < 1e-9 EUR.
    """
    payload: dict[str, Any] = {
        "wholesale_prices_eur_per_kwh": [0.06, 0.28, 0.34, 0.08],
        "congestion_weight_eur_per_kw2h": 0.015,
        "p_min_eur_per_kwh": 0.08,
        "p_max_eur_per_kwh": 0.42,
        "p_avg_max_eur_per_kwh": 0.22,
        "objective": "profit",
        "households": [
            {
                "household_id": "hh_bimodal_chp",
                "preferred_demand_kw": [1.0, 2.2, 2.6, 1.2],
                "min_demand_kw": 0.3,
                "max_demand_kw": 4.0,
                "discomfort_weight": 0.25,
                "chp": {
                    "technology": "sofc",
                    "dispatch_mode": "power_led",
                    "min_electric_kw": 0.2,
                    "max_electric_kw": 1.6,
                    "fuel_price_eur_per_kwh": 0.11,
                    "modulation_cost_eur_per_kw2h": 0.04,
                    "thermal_demand_kw": [0.4, 0.5, 0.4, 0.4],
                    "allow_heat_dump": True,
                },
            },
            {
                "household_id": "hh_shiftable",
                "preferred_demand_kw": [0.9, 1.8, 2.1, 1.0],
                "min_demand_kw": 0.2,
                "max_demand_kw": 3.5,
                "discomfort_weight": 0.18,
            },
        ],
    }
    res = solve_stackelberg_aggregator_game(payload)
    p_ours = np.asarray(res["equilibrium_prices_eur_per_kwh"], dtype=float)
    slsqp_obj, _ = _slsqp_leader_oracle(payload, extra_starts=[p_ours])

    assert abs(res["leader_objective_eur"] - slsqp_obj) < 1e-9
    assert res["leader_dominance_satisfied"] is True
    assert res["max_follower_kkt_residual"] < 1e-12


def test_r2_regression_pure_electric_fuel_cell_no_heat_dump() -> None:
    """Pure-electric fuel cell (eta_th == 0.0) produces zero heat so
    allow_heat_dump == False must NOT disable power-led generation, while
    heat_led still clamps to g_min.
    """
    payload_power_led: dict[str, Any] = {
        "household_id": "hh_pure_elec_fc",
        "prices_eur_per_kwh": [0.45, 0.45],
        "preferred_demand_kw": [1.5, 1.5],
        "min_demand_kw": 0.5,
        "max_demand_kw": 3.0,
        "chp": {
            "technology": "custom",
            "dispatch_mode": "power_led",
            "eta_e": 0.55,
            "eta_th": 0.0,
            "min_electric_kw": 0.0,
            "max_electric_kw": 1.5,
            "fuel_price_eur_per_kwh": 0.09,
            "om_cost_eur_per_kwh_e": 0.01,
            "modulation_cost_eur_per_kw2h": 0.04,
            "thermal_demand_kw": [0.0, 0.0],
            "allow_heat_dump": False,
        },
    }
    res = solve_hems_follower_response(payload_power_led)
    slsqp_obj, _, slsqp_g = _slsqp_follower_oracle(payload_power_led)

    assert res["chp_electric_kw"] == pytest.approx([1.5, 1.5], abs=1e-12)
    assert res["chp_thermal_kw"] == pytest.approx([0.0, 0.0], abs=1e-12)
    assert res["chp_heat_dumped_kw"] == pytest.approx([0.0, 0.0], abs=1e-12)
    assert res["max_kkt_residual"] < 1e-12
    assert abs(res["total_objective_eur"] - slsqp_obj) < 1e-11
    assert float(np.max(np.abs(np.asarray(res["chp_electric_kw"]) - slsqp_g))) < 1e-6

    # Heat-led with eta_th == 0.0 must still track thermal (clamped at g_min)
    payload_heat_led = copy.deepcopy(payload_power_led)
    payload_heat_led["chp"]["dispatch_mode"] = "heat_led"
    payload_heat_led["chp"]["min_electric_kw"] = 0.2
    res_hl = solve_hems_follower_response(payload_heat_led)
    assert res_hl["chp_electric_kw"] == pytest.approx([0.2, 0.2], abs=1e-12)


# ---------------------------------------------------------------------------
# 9. R3 Regression Tests for Upper-Bound, Multi-Pass & Ramp-Coupled Kinks
# ---------------------------------------------------------------------------
def test_r3_regression_t1_upper_bound_demand_clamped_global_optimum() -> None:
    """T=1 uncapped non-conserving profit maximization where the d_min-clamped
    upper boundary p=[0.90] (profit=0.36875) beats the interior local max.
    """
    payload: dict[str, Any] = {
        "wholesale_prices_eur_per_kwh": [0.15],
        "congestion_weight_eur_per_kw2h": 0.05,
        "p_min_eur_per_kwh": 0.05,
        "p_max_eur_per_kwh": 0.90,
        "p_avg_max_eur_per_kwh": None,
        "objective": "profit",
        "households": [
            {
                "household_id": "hh_upper_clamp",
                "preferred_demand_kw": [2.0],
                "min_demand_kw": [0.5],
                "max_demand_kw": [3.0],
                "discomfort_weight": [0.35],
                "enforce_energy_conservation": False,
                "baseload_kw": [0.0],
            }
        ],
    }
    res = solve_stackelberg_aggregator_game(payload)
    p_ours = np.asarray(res["equilibrium_prices_eur_per_kwh"], dtype=float)
    slsqp_obj, _ = _slsqp_leader_oracle(
        payload, extra_starts=[p_ours, np.array([0.90])]
    )

    assert res["converged"] is True
    assert res["equilibrium_prices_eur_per_kwh"][0] == pytest.approx(0.90, abs=1e-8)
    assert res["leader_profit_eur"] == pytest.approx(0.36875, abs=1e-8)
    assert abs(res["leader_objective_eur"] - slsqp_obj) < 1e-8
    assert res["max_follower_kkt_residual"] < 1e-12


def test_r3_regression_multi_slot_pure_electric_fc_chp_kink_basins() -> None:
    """4-slot pure-electric fuel cell with non-concave saturation kinks across
    multiple slots must match multi-start SciPy SLSQP to < 1e-8 EUR.
    """
    payload: dict[str, Any] = {
        "wholesale_prices_eur_per_kwh": [0.08, 0.15, 0.35, 0.12],
        "congestion_weight_eur_per_kw2h": 0.02,
        "p_min_eur_per_kwh": 0.05,
        "p_max_eur_per_kwh": 0.65,
        "p_avg_max_eur_per_kwh": 0.35,
        "objective": "profit",
        "households": [
            {
                "household_id": "hh_pure_fc_4",
                "preferred_demand_kw": [2.0, 2.5, 3.5, 2.0],
                "min_demand_kw": 0.5,
                "max_demand_kw": 5.0,
                "discomfort_weight": 0.15,
                "chp": {
                    "technology": "custom",
                    "dispatch_mode": "power_led",
                    "eta_e": 0.60,
                    "eta_th": 0.0,
                    "min_electric_kw": 0.0,
                    "max_electric_kw": 2.0,
                    "fuel_price_eur_per_kwh": 0.10,
                    "om_cost_eur_per_kwh_e": 0.01,
                    "modulation_cost_eur_per_kw2h": 0.03,
                    "thermal_demand_kw": [0.0, 0.0, 0.0, 0.0],
                    "allow_heat_dump": False,
                },
            }
        ],
    }
    res = solve_stackelberg_aggregator_game(payload)
    p_ours = np.asarray(res["equilibrium_prices_eur_per_kwh"], dtype=float)
    slsqp_obj, _ = _slsqp_leader_oracle(payload, extra_starts=[p_ours])

    assert res["converged"] is True
    assert res["leader_profit_eur"] == pytest.approx(0.41274178, abs=1e-7)
    assert abs(res["leader_objective_eur"] - slsqp_obj) < 1e-8
    assert res["max_follower_kkt_residual"] < 1e-12


def test_r3_regression_ramp_coupled_pem_chp_leaves_cap_and_converges() -> None:
    """4-slot PEM CHP with rho > 0 whose true optimum leaves the average-price
    cap (sum(p) < 1.0) on a coupled ramp kink must converge and match SLSQP < 1e-8 EUR.
    """
    payload: dict[str, Any] = {
        "wholesale_prices_eur_per_kwh": [0.48, 0.42, 0.06, 0.05],
        "congestion_weight_eur_per_kw2h": 0.025,
        "p_min_eur_per_kwh": 0.05,
        "p_max_eur_per_kwh": 0.65,
        "p_avg_max_eur_per_kwh": 0.25,
        "flat_tariff_eur_per_kwh": 0.25,
        "objective": "profit",
        "households": [
            {
                "household_id": "hh_ramp_pem",
                "preferred_demand_kw": [3.0, 2.8, 1.2, 1.0],
                "min_demand_kw": 0.3,
                "max_demand_kw": 5.0,
                "discomfort_weight": 0.20,
                "chp": {
                    "technology": "pem",
                    "dispatch_mode": "power_led",
                    "min_electric_kw": 0.2,
                    "max_electric_kw": 2.5,
                    "modulation_cost_eur_per_kw2h": 0.015,
                    "ramp_cost_eur_per_kw2": 0.02,
                    "fuel_price_eur_per_kwh": 0.095,
                    "thermal_demand_kw": [4.0, 4.0, 2.0, 2.0],
                    "allow_heat_dump": True,
                },
            }
        ],
    }
    res = solve_stackelberg_aggregator_game(payload)
    p_ours = np.asarray(res["equilibrium_prices_eur_per_kwh"], dtype=float)
    slsqp_obj, _ = _slsqp_leader_oracle(payload, extra_starts=[p_ours])

    assert res["converged"] is True
    assert math.fsum(res["equilibrium_prices_eur_per_kwh"]) < 1.0 - 1e-3
    assert res["leader_profit_eur"] == pytest.approx(0.15819995, abs=1e-7)
    assert abs(res["leader_objective_eur"] - slsqp_obj) < 1e-8
    assert res["max_follower_kkt_residual"] < 1e-12


def test_daily_target_uses_block_ordinal_when_last_block_is_partial() -> None:
    """A 30-step horizon with 24 h blocks has a 6-step final day; its target is entry 1.

    Indexing by ``start // len(this block)`` gave 24 // 6 = 4 and picked the wrong day.
    """
    horizon = 30
    household = {
        "preferred_demand_kw": [1.0] * horizon,
        "min_demand_kw": 0.0,
        "max_demand_kw": 3.0,
        "daily_target_energy_kwh": [20.0, 5.0],
    }
    res = solve_stackelberg_aggregator_game(
        {
            "wholesale_prices_eur_per_kwh": [0.1] * horizon,
            "households": [household],
            "block_hours": 24.0,
        }
    )
    demand = res["households"][0]["shiftable_demand_kw"]
    assert res["num_blocks"] == 2
    assert math.fsum(demand[:24]) == pytest.approx(20.0, abs=1e-9)
    assert math.fsum(demand[24:]) == pytest.approx(5.0, abs=1e-9)


@pytest.mark.parametrize("targets", [[20.0], [20.0, 5.0, 11.0, 13.0, 7.0]])
def test_daily_target_count_must_match_block_count(targets: list[float]) -> None:
    with pytest.raises(ValueError, match="one entry per block"):
        solve_stackelberg_aggregator_game(
            {
                "wholesale_prices_eur_per_kwh": [0.1] * 30,
                "households": [
                    {
                        "preferred_demand_kw": [1.0] * 30,
                        "max_demand_kw": 3.0,
                        "daily_target_energy_kwh": targets,
                    }
                ],
                "block_hours": 24.0,
            }
        )


@pytest.mark.parametrize("flag", ["false", "0", 0, None])
def test_chp_allow_heat_dump_rejects_non_bool(flag: Any) -> None:
    """Truthiness coercion made the string "false" enable heat dumping."""
    with pytest.raises(ValueError, match="allow_heat_dump must be a bool"):
        solve_hems_follower_response(
            {
                "prices_eur_per_kwh": [0.45, 0.45],
                "preferred_demand_kw": [1.0, 1.0],
                "chp": {
                    "technology": "sofc",
                    "thermal_demand_kw": [0.1, 0.1],
                    "allow_heat_dump": flag,
                },
            }
        )
