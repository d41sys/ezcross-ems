"""Comprehensive tests for corporate_goo_portfolio calculation module.

Covers:
- Multi-site corporate 24/7 hourly vs monthly vs annual GoO accounting,
  additionality & bidding-zone correlation, greenwashing gaps, RFNBO compliance,
  and Marginal Abatement Cost (MAC).
- >= 100 randomized & adversarial HiGHS LP parity checks (< 1e-9 EUR), including
  alpha == 0.0, subnormal alpha (< 1e-300), tiny coupled alpha (1e-15..1.11e-16),
  near-unity alpha (nextafter(1, 0)), T = 400 heavy decay, negative prices,
  charge-only negative-price branches, equilibrium boundary trajectories, and
  all terminal modes (free / cyclic / fixed / bounds).
- >= 200 baseline-dominance & edge-case fuzz trials.
- 8,760-step (hourly) and 35,040-step (15-min MTU) annual runs including heavy
  decay where alpha**T < 1e-308.
- AST stdlib-only & zero bare sum() verification, plus caller immutability.
"""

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
from scipy.optimize import linprog  # type: ignore[import-untyped]
from scipy.sparse import csc_matrix  # type: ignore[import-untyped]

from app.services.calculations.corporate_goo_portfolio import (
    _ConvexPWL,
    evaluate_corporate_goo_portfolio,
    solve_optimal_temporal_shift,
)

_MODULE_PATH = (
    Path(__file__).resolve().parents[3]
    / "app"
    / "services"
    / "calculations"
    / "corporate_goo_portfolio.py"
)


# ---------------------------------------------------------------------------
# Reference LP oracle (HiGHS via scipy.optimize.linprog)
# ---------------------------------------------------------------------------
def _solve_highs_lp(params: dict[str, Any]) -> float:
    """Solve the exact temporal-shifting LP with scipy HiGHS and return optimal EUR cost."""
    net_load = [float(x) for x in params["net_load_mwh"]]
    horizon = len(net_load)

    raw_imp = params.get("import_price_eur_mwh", 0.0)
    imp_p = (
        [float(raw_imp)] * horizon
        if isinstance(raw_imp, (int, float))
        else [float(x) for x in raw_imp]
    )
    raw_exp = params.get("export_price_eur_mwh")
    if raw_exp is None:
        exp_p = list(imp_p)
    elif isinstance(raw_exp, (int, float)):
        exp_p = [float(raw_exp)] * horizon
    else:
        exp_p = [float(x) for x in raw_exp]

    e_max = float(params.get("energy_capacity_mwh", 0.0))
    e_min = float(params.get("min_soc_mwh", 0.0))
    e_init = float(params.get("initial_soc_mwh", e_min))

    raw_cmax = params.get("max_charge_mwh", 0.0)
    c_max = (
        [float(raw_cmax)] * horizon
        if isinstance(raw_cmax, (int, float))
        else [float(x) for x in raw_cmax]
    )
    raw_dmax = params.get("max_discharge_mwh", 0.0)
    d_max = (
        [float(raw_dmax)] * horizon
        if isinstance(raw_dmax, (int, float))
        else [float(x) for x in raw_dmax]
    )

    eta_c = float(params.get("charge_efficiency", 0.95))
    eta_d = float(params.get("discharge_efficiency", 0.95))
    alpha = float(params.get("retention_per_step", 1.0))
    c_cost = float(params.get("charge_cost_eur_mwh", 0.0))
    d_cost = float(params.get("discharge_cost_eur_mwh", 0.0))

    mode = str(params.get("terminal_mode", "free"))
    if mode == "free":
        e_tmin, e_tmax = e_min, e_max
    elif mode == "cyclic":
        e_tmin, e_tmax = e_init, e_init
    elif mode == "fixed":
        tgt = float(params["terminal_soc_mwh"])
        e_tmin, e_tmax = tgt, tgt
    elif mode == "bounds":
        e_tmin = float(params.get("terminal_min_soc_mwh", e_min))
        e_tmax = float(params.get("terminal_max_soc_mwh", e_max))
    else:
        raise ValueError(mode)

    # Variables per step t in 0..T-1: c_t, d_t, u_t, s_t; plus e_1..e_T.
    # For 1e-16 <= alpha < 1e-8, factor alpha = sqrt(alpha) * sqrt(alpha) via auxiliary
    # variables z_1..z_{T-1} so every LP matrix coefficient stays >> HiGHS's 1e-9 drop tol.
    split_alpha = 1e-14 <= alpha < 1e-8 and horizon > 1
    n_aux = (horizon - 1) if split_alpha else 0
    n_vars = 5 * horizon + n_aux
    c_obj = np.zeros(n_vars, dtype=np.float64)
    bounds: list[tuple[float | None, float | None]] = []

    for t in range(horizon):
        c_obj[t] = c_cost
        bounds.append((0.0, c_max[t]))
    for t in range(horizon):
        c_obj[horizon + t] = d_cost
        bounds.append((0.0, d_max[t]))
    for t in range(horizon):
        c_obj[2 * horizon + t] = imp_p[t]
        bounds.append((0.0, None))
    for t in range(horizon):
        c_obj[3 * horizon + t] = -exp_p[t]
        bounds.append((0.0, None))
    for t in range(horizon):
        if t == horizon - 1:
            bounds.append((e_tmin, e_tmax))
        else:
            bounds.append((e_min, e_max))
    for _ in range(n_aux):
        bounds.append((0.0, None))

    rows: list[int] = []
    cols: list[int] = []
    vals: list[float] = []
    n_rows = 2 * horizon + n_aux
    b_eq = np.zeros(n_rows, dtype=np.float64)
    inv_eta_d = 1.0 / eta_d
    sqrt_alpha = math.sqrt(alpha) if split_alpha else 0.0

    # Equality 1 (rows 0..T-1): u_t - s_t - c_t + d_t = net_load[t]
    for t in range(horizon):
        rows.extend([t, t, t, t])
        cols.extend([2 * horizon + t, 3 * horizon + t, t, horizon + t])
        vals.extend([1.0, -1.0, -1.0, 1.0])
        b_eq[t] = net_load[t]

    # Equality 2 (rows T..2T-1): e_{t+1} - alpha * e_t - eta_c * c_t + (1/eta_d) * d_t = 0
    for t in range(horizon):
        r = horizon + t
        rows.extend([r, r, r])
        cols.extend([4 * horizon + t, t, horizon + t])
        vals.extend([1.0, -eta_c, inv_eta_d])
        if t == 0:
            b_eq[r] = alpha * e_init
        elif split_alpha:
            z_col = 5 * horizon + (t - 1)
            rows.append(r)
            cols.append(z_col)
            vals.append(-sqrt_alpha)
            b_eq[r] = 0.0
            # z_t - sqrt(alpha) * e_t = 0
            r_aux = 2 * horizon + (t - 1)
            rows.extend([r_aux, r_aux])
            cols.extend([z_col, 4 * horizon + t - 1])
            vals.extend([1.0, -sqrt_alpha])
            b_eq[r_aux] = 0.0
        else:
            if alpha != 0.0:
                rows.append(r)
                cols.append(4 * horizon + t - 1)
                vals.append(-alpha)
            b_eq[r] = 0.0

    a_eq = csc_matrix((vals, (rows, cols)), shape=(n_rows, n_vars))
    res = linprog(
        c_obj,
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
    return float(res.fun)


def _assert_primal_feasible(params: dict[str, Any], out: dict[str, Any]) -> None:
    """Verify all primal constraints and baseline dominance on a solver result."""
    net_load = [float(x) for x in params["net_load_mwh"]]
    horizon = len(net_load)
    e_max = float(params.get("energy_capacity_mwh", 0.0))
    e_min = float(params.get("min_soc_mwh", 0.0))
    e_init = float(params.get("initial_soc_mwh", e_min))
    eta_c = float(params.get("charge_efficiency", 0.95))
    eta_d = float(params.get("discharge_efficiency", 0.95))
    alpha = float(params.get("retention_per_step", 1.0))

    raw_cmax = params.get("max_charge_mwh", 0.0)
    c_max = (
        [float(raw_cmax)] * horizon
        if isinstance(raw_cmax, (int, float))
        else [float(x) for x in raw_cmax]
    )
    raw_dmax = params.get("max_discharge_mwh", 0.0)
    d_max = (
        [float(raw_dmax)] * horizon
        if isinstance(raw_dmax, (int, float))
        else [float(x) for x in raw_dmax]
    )

    soc = out["soc_mwh"]
    chg = out["charge_mwh"]
    dis = out["discharge_mwh"]
    assert len(soc) == horizon + 1
    assert math.isclose(soc[0], e_init, abs_tol=1e-9)
    assert math.isfinite(out["optimized_cost_eur"])
    assert math.isfinite(out["baseline_cost_eur"])
    assert out["optimized_cost_eur"] <= out["baseline_cost_eur"] + 1e-12

    tol = 1e-8 * max(1.0, e_max)
    for t in range(horizon):
        assert -tol <= chg[t] <= c_max[t] + tol
        assert -tol <= dis[t] <= d_max[t] + tol
        assert e_min - tol <= soc[t + 1] <= e_max + tol
        expected_soc = alpha * soc[t] + eta_c * chg[t] - dis[t] / eta_d
        assert abs(soc[t + 1] - expected_soc) <= tol

    mode = str(params.get("terminal_mode", "free"))
    if mode == "cyclic":
        assert abs(soc[-1] - e_init) <= tol
    elif mode == "fixed":
        assert abs(soc[-1] - float(params["terminal_soc_mwh"])) <= tol
    elif mode == "bounds":
        assert float(params.get("terminal_min_soc_mwh", e_min)) - tol <= soc[-1]
        assert soc[-1] <= float(params.get("terminal_max_soc_mwh", e_max)) + tol


# ---------------------------------------------------------------------------
# 1. Code hygiene: AST stdlib-only, zero bare sum(), caller immutability
# ---------------------------------------------------------------------------
def test_module_is_stdlib_only_and_uses_no_bare_sum() -> None:
    source = _MODULE_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source)

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top_mod = alias.name.split(".")[0]
                assert top_mod in sys.stdlib_module_names, (
                    f"Non-stdlib import: {alias.name}"
                )
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, (
                "Relative imports not allowed in pure stdlib calc module"
            )
            assert node.module is not None
            top_mod = node.module.split(".")[0]
            assert top_mod in sys.stdlib_module_names, (
                f"Non-stdlib import: {node.module}"
            )
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id == "sum":
                raise AssertionError(f"Bare sum() call found at line {node.lineno}")


def test_caller_inputs_are_never_mutated() -> None:
    payload: dict[str, Any] = {
        "dt_hours": 1.0,
        "load_sites": [
            {
                "site_id": "dc-ams",
                "bidding_zone": "NL",
                "load_mw": [10.0, 12.0, 8.0, 14.0],
            },
            {
                "site_id": "dc-rtm",
                "bidding_zone": "NL",
                "load_mw": [5.0, 5.0, 6.0, 6.0],
            },
        ],
        "renewable_assets": [
            {
                "asset_id": "pv-nl",
                "technology": "solar",
                "bidding_zone": "NL",
                "generation_mw": [0.0, 30.0, 25.0, 0.0],
                "additional": True,
                "ppa_price_eur_mwh": 52.0,
            }
        ],
        "market": {
            "wholesale_price_eur_mwh": [90.0, -10.0, 20.0, 140.0],
            "export_price_eur_mwh": [85.0, -12.0, 18.0, 130.0],
            "residual_mix_gco2_kwh": [420.0, 200.0, 250.0, 480.0],
            "carbon_price_eur_tco2": 85.0,
            "goo_shortfall_penalty_eur_mwh": 12.0,
        },
        "storage": {
            "energy_capacity_mwh": 40.0,
            "min_soc_mwh": 4.0,
            "initial_soc_mwh": 10.0,
            "max_charge_mw": 20.0,
            "max_discharge_mw": 20.0,
            "charge_efficiency": 0.94,
            "discharge_efficiency": 0.94,
            "retention_per_step": 0.995,
            "throughput_cost_eur_mwh": 2.0,
            "terminal_mode": "cyclic",
        },
        "compliance": {
            "target_cfe_score": 0.85,
            "require_bidding_zone_match": True,
            "require_additionality": True,
        },
    }
    snapshot = copy.deepcopy(payload)
    result = evaluate_corporate_goo_portfolio(payload)
    assert payload == snapshot
    assert (
        result["economics"]["optimized_cost_eur"]
        <= result["economics"]["baseline_cost_eur"]
    )


# ---------------------------------------------------------------------------
# 2. >= 100 Randomized + Adversarial HiGHS LP Parity Checks (< 1e-9 EUR)
# ---------------------------------------------------------------------------
def test_highs_lp_parity_100_randomized_trials() -> None:
    rng = random.Random(20260341)
    alpha_pool = [
        0.0,
        1e-315,
        1e-305,
        1e-299,
        1e-100,
        1e-15,
        1.11e-16,
        1e-12,
        1e-6,
        0.25,
        0.5,
        0.85,
        0.99,
        0.9999,
        math.nextafter(1.0, 0.0),
        1.0,
    ]
    terminal_modes = ["free", "cyclic", "fixed", "bounds"]

    for trial in range(110):
        horizon = rng.randint(4, 48)
        alpha = (
            alpha_pool[trial % len(alpha_pool)]
            if trial < 48
            else rng.choice(alpha_pool)
        )

        e_min = rng.uniform(0.0, 5.0)
        e_max = e_min + rng.uniform(5.0, 80.0)
        e_init = rng.uniform(e_min, e_max)

        eta_c = 1.0 if trial % 11 == 0 else rng.uniform(0.75, 0.99)
        eta_d = 1.0 if trial % 13 == 0 else rng.uniform(0.75, 0.99)

        c_cap = rng.uniform(2.0, 30.0)
        d_cap = 0.0 if trial % 17 == 0 else rng.uniform(2.0, 30.0)

        # Ensure cyclic/fixed/bounds can reach terminal if e_min > 0 with heavy decay
        if alpha < 1.0 and e_min > 0.0:
            min_needed_c = (e_min * (1.0 - alpha)) / eta_c + 1.0
            c_cap = max(c_cap, min_needed_c)

        # Optionally vary max_charge per step (simulates renewable-only charging)
        if trial % 7 == 0 and alpha > 0.5 and e_min == 0.0:
            max_c_series: list[float] | float = [
                rng.uniform(0.0, c_cap) if rng.random() > 0.3 else 0.0
                for _ in range(horizon)
            ]
        else:
            max_c_series = c_cap

        net_load = [rng.uniform(-25.0, 25.0) for _ in range(horizon)]

        # Include negative prices, high spreads, and identical import/export prices
        imp_prices = [rng.uniform(-80.0, 220.0) for _ in range(horizon)]
        if trial % 3 == 0:
            exp_prices = list(imp_prices)
        else:
            exp_prices = [p - rng.uniform(0.0, 45.0) for p in imp_prices]

        c_cost = 0.0 if trial % 5 == 0 else rng.uniform(0.0, 8.0)
        d_cost = 0.0 if trial % 6 == 0 else rng.uniform(0.0, 8.0)

        # Determine a guaranteed-feasible terminal mode using contractive forward envelope
        c_list = (
            [max_c_series] * horizon
            if isinstance(max_c_series, float)
            else max_c_series
        )
        f_lo, f_hi = e_init, e_init
        for t in range(horizon):
            f_lo = max(e_min, alpha * f_lo - d_cap / eta_d)
            f_hi = min(e_max, alpha * f_hi + eta_c * c_list[t])
        if f_lo > f_hi:
            e_min = 0.0
            e_init = min(e_max, e_init)
            f_lo, f_hi = e_init, e_init
            for t in range(horizon):
                f_lo = max(e_min, alpha * f_lo - d_cap / eta_d)
                f_hi = min(e_max, alpha * f_hi + eta_c * c_list[t])

        mode = terminal_modes[trial % len(terminal_modes)]
        params: dict[str, Any] = {
            "net_load_mwh": net_load,
            "import_price_eur_mwh": imp_prices,
            "export_price_eur_mwh": exp_prices,
            "energy_capacity_mwh": e_max,
            "min_soc_mwh": e_min,
            "initial_soc_mwh": e_init,
            "max_charge_mwh": max_c_series,
            "max_discharge_mwh": d_cap,
            "charge_efficiency": eta_c,
            "discharge_efficiency": eta_d,
            "retention_per_step": alpha,
            "charge_cost_eur_mwh": c_cost,
            "discharge_cost_eur_mwh": d_cost,
            "terminal_mode": mode,
        }
        if mode == "cyclic":
            if not (f_lo <= e_init <= f_hi):
                params["terminal_mode"] = "fixed"
                params["terminal_soc_mwh"] = 0.5 * (f_lo + f_hi)
        elif mode == "fixed":
            params["terminal_soc_mwh"] = rng.uniform(f_lo, f_hi)
        elif mode == "bounds":
            a = rng.uniform(f_lo, f_hi)
            b = rng.uniform(f_lo, f_hi)
            params["terminal_min_soc_mwh"] = min(a, b)
            params["terminal_max_soc_mwh"] = max(a, b)

        out = solve_optimal_temporal_shift(params)
        _assert_primal_feasible(params, out)
        lp_opt = _solve_highs_lp(params)

        diff = abs(out["optimized_cost_eur"] - lp_opt)
        assert diff < 1e-9, (
            f"Trial {trial} (alpha={alpha}, mode={params['terminal_mode']}, T={horizon}): "
            f"DP={out['optimized_cost_eur']:.12f} vs LP={lp_opt:.12f}, diff={diff:.3e}"
        )


@pytest.mark.parametrize(
    "alpha,horizon",
    [
        (0.5, 400),
        (0.1, 400),
        (0.85, 400),
        (1e-15, 60),
        (1.11e-16, 60),
        (1e-315, 60),
        (0.0, 60),
        (math.nextafter(1.0, 0.0), 120),
    ],
)
def test_highs_lp_parity_adversarial_decay_and_extreme_alpha(
    alpha: float, horizon: int
) -> None:
    rng = random.Random(
        int(horizon * 1000 + (0 if alpha == 0 else abs(math.log10(alpha)) * 10))
    )
    params: dict[str, Any] = {
        "net_load_mwh": [rng.uniform(-15.0, 20.0) for _ in range(horizon)],
        "import_price_eur_mwh": [rng.uniform(-60.0, 180.0) for _ in range(horizon)],
        "export_price_eur_mwh": [
            rng.uniform(-90.0, -60.0) if t % 5 == 0 else 0.0 for t in range(horizon)
        ],
        "energy_capacity_mwh": 50.0,
        "min_soc_mwh": 0.0,
        "initial_soc_mwh": 15.0,
        "max_charge_mwh": 12.0,
        "max_discharge_mwh": 12.0,
        "charge_efficiency": 0.92,
        "discharge_efficiency": 0.90,
        "retention_per_step": alpha,
        "charge_cost_eur_mwh": 1.5,
        "discharge_cost_eur_mwh": 1.5,
        "terminal_mode": "free",
    }
    # Ensure export <= import everywhere
    params["export_price_eur_mwh"] = [
        min(p, p - rng.uniform(0.0, 20.0)) for p in params["import_price_eur_mwh"]
    ]
    out = solve_optimal_temporal_shift(params)
    _assert_primal_feasible(params, out)
    lp_opt = _solve_highs_lp(params)
    assert abs(out["optimized_cost_eur"] - lp_opt) < 1e-9


def test_highs_lp_parity_negative_price_charge_only_and_tiny_alpha() -> None:
    """Negative prices with discharge disabled (charge_only) across tiny & normal alpha."""
    for alpha in [0.0, 1e-315, 1e-15, 1.11e-16, 1e-12, 0.5, 0.99, 1.0]:
        params: dict[str, Any] = {
            "net_load_mwh": [-10.0, 5.0, -8.0, 12.0, -20.0, 4.0],
            "import_price_eur_mwh": [-50.0, -30.0, -100.0, -10.0, -120.0, 40.0],
            "export_price_eur_mwh": [-60.0, -40.0, -110.0, -20.0, -130.0, 30.0],
            "energy_capacity_mwh": 25.0,
            "min_soc_mwh": 2.0 if alpha == 1.0 else 0.0,
            "initial_soc_mwh": 5.0,
            "max_charge_mwh": 10.0,
            "max_discharge_mwh": 0.0,  # strict charge_only
            "charge_efficiency": 0.9,
            "discharge_efficiency": 0.9,
            "retention_per_step": alpha,
            "charge_cost_eur_mwh": 1.0,
            "discharge_cost_eur_mwh": 1.0,
            "terminal_mode": "free",
        }
        out = solve_optimal_temporal_shift(params)
        _assert_primal_feasible(params, out)
        lp_opt = _solve_highs_lp(params)
        assert abs(out["optimized_cost_eur"] - lp_opt) < 1e-9


def test_tiny_coupled_alpha_after_zero_power_step_keeps_lp_optimum() -> None:
    """A zero-power step must not wipe the value function at tiny coupled alpha.

    Exporting 5 MWh at 50 EUR/MWh earns 250 EUR and charging 1 MWh in each of
    the two -20 EUR/MWh steps earns 40 EUR more (the SoC decays by alpha in
    between, so the second charge is never blocked): LP optimum -290 EUR.
    With alpha=1e-200, alpha * (alpha * dE) underflows after the zero-power
    step, which used to wipe the value function and return -270 EUR.
    """
    alpha = 1e-200
    prices = [-20.0, 10.0, -20.0, 50.0]
    params: dict[str, Any] = {
        "net_load_mwh": [0.0, 0.0, 0.0, -5.0],
        "import_price_eur_mwh": prices,
        "export_price_eur_mwh": prices,
        "energy_capacity_mwh": 1.0,
        "min_soc_mwh": 0.0,
        "initial_soc_mwh": 0.0,
        "max_charge_mwh": [1.0, 0.0, 1.0, 1.0],
        "max_discharge_mwh": 0.0,
        "charge_efficiency": 0.5,
        "discharge_efficiency": 0.5,
        "retention_per_step": alpha,
        "terminal_mode": "free",
    }
    out = solve_optimal_temporal_shift(params)
    _assert_primal_feasible(params, out)
    assert out["optimized_cost_eur"] == pytest.approx(-290.0, abs=1e-9)
    assert abs(out["optimized_cost_eur"] - _solve_highs_lp(params)) < 1e-9


def test_highs_lp_parity_equilibrium_boundary_trajectories() -> None:
    """Exact equilibrium boundary trajectories (alpha * e_eq + delta_plus == e_eq)."""
    # Upper-charge equilibrium: alpha=0.9, e_eq=50, delta_plus=5.0 => 0.9*50 + 5 = 50 exactly!
    horizon = 120
    rng = random.Random(9991)
    params_upper: dict[str, Any] = {
        "net_load_mwh": [rng.uniform(-10.0, 10.0) for _ in range(horizon)],
        "import_price_eur_mwh": [rng.uniform(-40.0, 150.0) for _ in range(horizon)],
        "energy_capacity_mwh": 60.0,
        "min_soc_mwh": 0.0,
        "initial_soc_mwh": 50.0,
        "max_charge_mwh": 5.0 / 0.9,  # eta_c * c_max == 5.0 exactly
        "max_discharge_mwh": 10.0,
        "charge_efficiency": 0.9,
        "discharge_efficiency": 0.9,
        "retention_per_step": 0.9,
        "charge_cost_eur_mwh": 0.5,
        "discharge_cost_eur_mwh": 0.5,
        "terminal_mode": "cyclic",  # forces staying right on e_t == 50.0!
    }
    out_u = solve_optimal_temporal_shift(params_upper)
    _assert_primal_feasible(params_upper, out_u)
    lp_u = _solve_highs_lp(params_upper)
    assert abs(out_u["optimized_cost_eur"] - lp_u) < 1e-9

    # Lower-discharge pinned trajectory: alpha=1.0, e_init=0, terminal_soc=e_max at exact max ramp
    params_ramp: dict[str, Any] = {
        "net_load_mwh": [5.0] * 10,
        "import_price_eur_mwh": [
            10.0,
            50.0,
            20.0,
            80.0,
            15.0,
            60.0,
            30.0,
            90.0,
            25.0,
            70.0,
        ],
        "energy_capacity_mwh": 50.0,
        "min_soc_mwh": 0.0,
        "initial_soc_mwh": 0.0,
        "max_charge_mwh": 5.0,
        "max_discharge_mwh": 5.0,
        "charge_efficiency": 1.0,
        "discharge_efficiency": 1.0,
        "retention_per_step": 1.0,
        "terminal_mode": "fixed",
        "terminal_soc_mwh": 50.0,
    }
    out_r = solve_optimal_temporal_shift(params_ramp)
    _assert_primal_feasible(params_ramp, out_r)
    lp_r = _solve_highs_lp(params_ramp)
    assert abs(out_r["optimized_cost_eur"] - lp_r) < 1e-9


def test_highs_lp_parity_simultaneous_charge_discharge_extreme_negative_prices() -> (
    None
):
    """Under extreme negative prices, DP lower convex hull matches LP simultaneous burn."""
    params: dict[str, Any] = {
        "net_load_mwh": [0.0, -5.0, 10.0, 0.0],
        "import_price_eur_mwh": [-200.0, -250.0, 100.0, -300.0],
        "export_price_eur_mwh": [-200.0, -250.0, 90.0, -300.0],
        "energy_capacity_mwh": 10.0,
        "min_soc_mwh": 0.0,
        "initial_soc_mwh": 0.0,
        "max_charge_mwh": 10.0,
        "max_discharge_mwh": 10.0,
        "charge_efficiency": 0.85,
        "discharge_efficiency": 0.85,
        "retention_per_step": 0.98,
        "charge_cost_eur_mwh": 1.0,
        "discharge_cost_eur_mwh": 1.0,
        "terminal_mode": "cyclic",
    }
    out = solve_optimal_temporal_shift(params)
    _assert_primal_feasible(params, out)
    lp_opt = _solve_highs_lp(params)
    assert abs(out["optimized_cost_eur"] - lp_opt) < 1e-9
    # Verify DP beats baseline significantly by capturing negative-price revenues
    assert out["optimized_cost_eur"] < out["baseline_cost_eur"]


def test_highs_lp_parity_multi_block_seasonal_storage_and_forced_discharge_baseline() -> (
    None
):
    """Exercise multi-block _ConvexPWL splitting, multi-block trims, keep_left, and zero-power steps."""
    rng = random.Random(777341)
    # 1. Seasonal storage (e_max=6000, p_max=2, T=450) builds >400 unique slope segments (>5 blocks)
    #    and triggers multi-block splits, multi-block trims, keep_left, and multi-block _materialize!
    for alpha, mode, term_soc in [
        (0.999, "free", None),
        (0.6, "free", None),
        (0.999, "fixed", 500.0),
    ]:
        horizon = 450
        params: dict[str, Any] = {
            "net_load_mwh": [rng.uniform(-10.0, 10.0) for _ in range(horizon)],
            "import_price_eur_mwh": [rng.uniform(-30.0, 180.0) for _ in range(horizon)],
            "export_price_eur_mwh": [rng.uniform(-40.0, -30.0) for _ in range(horizon)],
            "energy_capacity_mwh": 6000.0,
            "min_soc_mwh": 0.0,
            "initial_soc_mwh": 2500.0,
            "max_charge_mwh": [
                0.0 if t % 50 == 0 else (3000.0 if t == 1 else 2.0)
                for t in range(horizon)
            ],
            "max_discharge_mwh": [
                0.0 if t % 50 == 0 else (3000.0 if t == 1 else 2.0)
                for t in range(horizon)
            ],
            "charge_efficiency": 0.93,
            "discharge_efficiency": 0.91,
            "retention_per_step": alpha,
            "charge_cost_eur_mwh": 1.0,
            "discharge_cost_eur_mwh": 1.0,
            "terminal_mode": mode,
        }
        params["export_price_eur_mwh"] = [
            p - rng.uniform(5.0, 20.0) for p in params["import_price_eur_mwh"]
        ]
        if term_soc is not None:
            params["terminal_soc_mwh"] = term_soc
        out = solve_optimal_temporal_shift(params)
        _assert_primal_feasible(params, out)
        lp_opt = _solve_highs_lp(params)
        assert abs(out["optimized_cost_eur"] - lp_opt) < 1e-9

    # Also exercise multi-block keep_left directly via a sharp step-1 capacity squeeze
    horizon_sq = 320
    params_sq: dict[str, Any] = {
        "net_load_mwh": [rng.uniform(-5.0, 5.0) for _ in range(horizon_sq)],
        "import_price_eur_mwh": [rng.uniform(-20.0, 160.0) for _ in range(horizon_sq)],
        "energy_capacity_mwh": 4000.0,
        "min_soc_mwh": 0.0,
        "initial_soc_mwh": 100.0,
        "max_charge_mwh": [2.0 if t > 0 else 1000.0 for t in range(horizon_sq)],
        "max_discharge_mwh": [2.0 if t > 0 else 1000.0 for t in range(horizon_sq)],
        "charge_efficiency": 0.94,
        "discharge_efficiency": 0.94,
        "retention_per_step": 0.2,
        "terminal_mode": "free",
    }
    params_sq["export_price_eur_mwh"] = [
        p - 10.0 for p in params_sq["import_price_eur_mwh"]
    ]
    out_sq = solve_optimal_temporal_shift(params_sq)
    _assert_primal_feasible(params_sq, out_sq)
    assert abs(out_sq["optimized_cost_eur"] - _solve_highs_lp(params_sq)) < 1e-9

    # 2. Forced-discharge baseline (e_init=80, alpha=1.0, terminal_soc=10 => baseline must discharge)
    params_dis: dict[str, Any] = {
        "net_load_mwh": [20.0, 20.0, 20.0, 20.0],
        "import_price_eur_mwh": [50.0, 120.0, 40.0, 150.0],
        "energy_capacity_mwh": 100.0,
        "min_soc_mwh": 0.0,
        "initial_soc_mwh": 80.0,
        "max_charge_mwh": 25.0,
        "max_discharge_mwh": 25.0,
        "charge_efficiency": 0.95,
        "discharge_efficiency": 0.95,
        "retention_per_step": 1.0,
        "terminal_mode": "fixed",
        "terminal_soc_mwh": 10.0,
    }
    out_dis = solve_optimal_temporal_shift(params_dis)
    _assert_primal_feasible(params_dis, out_dis)
    assert math.fsum(out_dis["baseline_discharge_mwh"]) > 0.0
    lp_dis = _solve_highs_lp(params_dis)
    assert abs(out_dis["optimized_cost_eur"] - lp_dis) < 1e-9


def test_convex_pwl_multiblock_trim_keep_and_materialize() -> None:
    """Directly verify multi-block split, materialize, compensated left trim, keep_left, trim_right."""
    pwl = _ConvexPWL(0.0)
    assert pwl.total_width() == 0.0
    pwl.insert_segment(1.0, 0.0)  # zero-width no-op
    assert pwl.total_width() == 0.0

    # Insert 260 distinct slopes of width 1.0 => creates >= 3 blocks (_BLOCK_TARGET=64)
    for k in range(260):
        pwl.insert_segment(float(k), 1.0)
    assert math.isclose(pwl.total_width(), 260.0, rel_tol=1e-12)

    # Trigger multi-block _materialize via extreme contractive scale
    pwl.scale_state(1e-60)
    assert math.isclose(pwl.total_width(), 260.0 / 1e-60, rel_tol=1e-12)

    # Rebuild fresh 260-segment multi-block PWL and exercise multi-block left trim + right trim
    pwl2 = _ConvexPWL(0.0)
    for k in range(260):
        pwl2.insert_segment(float(k), 1.0)
    # Trim 90 from left (drops whole block 0 + partial block 1) and keep 100 (>= 0.5*170 -> trim_right drops block)
    pwl2.clip_domain(y_raw_lo=0.0, y_lo=90.0, target_width=100.0)
    assert math.isclose(pwl2.total_width(), 100.0, rel_tol=1e-12)
    assert math.isclose(pwl2.query_prefix_width(140.0), 50.0, rel_tol=1e-12)

    # Rebuild fresh 260-segment multi-block PWL and exercise multi-block keep_left (< 0.5*rem)
    pwl3 = _ConvexPWL(0.0)
    for k in range(260):
        pwl3.insert_segment(float(k), 1.0)
    # Trim 0 from left, keep 100 (< 0.5 * 260) => walks across block 0 into block 1 and drops trailing blocks
    pwl3.clip_domain(y_raw_lo=0.0, y_lo=0.0, target_width=100.0)
    assert math.isclose(pwl3.total_width(), 100.0, rel_tol=1e-12)
    assert math.isclose(pwl3.query_prefix_width(75.0), 75.0, rel_tol=1e-12)

    # Trim entire width from left -> empty PWL
    pwl3.clip_domain(y_raw_lo=0.0, y_lo=100.0, target_width=1.0)
    assert pwl3.total_width() == 0.0

    # Zero-power coupled step (k == 0 in _median_sorted_merge)
    params_zp: dict[str, Any] = {
        "net_load_mwh": [10.0, 5.0],
        "import_price_eur_mwh": [50.0, 100.0],
        "energy_capacity_mwh": 20.0,
        "min_soc_mwh": 0.0,
        "initial_soc_mwh": 10.0,
        "max_charge_mwh": [0.0, 5.0],
        "max_discharge_mwh": [0.0, 5.0],
        "retention_per_step": 0.9,
        "terminal_mode": "free",
    }
    out_zp = solve_optimal_temporal_shift(params_zp)
    _assert_primal_feasible(params_zp, out_zp)
    assert abs(out_zp["optimized_cost_eur"] - _solve_highs_lp(params_zp)) < 1e-9


# ---------------------------------------------------------------------------
# 3. >= 200 Baseline-Dominance & Edge-Case Fuzz Trials
# ---------------------------------------------------------------------------
def test_220_baseline_dominance_and_portfolio_fuzz_trials() -> None:
    rng = random.Random(3412026)
    alphas = [0.0, 1e-315, 1e-15, 1e-8, 0.4, 0.9, 0.999, math.nextafter(1.0, 0.0), 1.0]

    for idx in range(220):
        horizon = rng.randint(2, 36)
        dt = rng.choice([0.25, 0.5, 1.0])
        alpha = rng.choice(alphas)
        zones = ["NL", "BE"] if idx % 3 == 0 else ["NL"]
        require_zone = idx % 5 != 0
        require_add = idx % 7 != 0

        sites = [
            {
                "site_id": f"s-{z}-{k}",
                "bidding_zone": z,
                "load_mw": [rng.uniform(0.0, 25.0) for _ in range(horizon)],
            }
            for k, z in enumerate(zones)
        ]
        assets = [
            {
                "asset_id": f"a-{j}",
                "technology": rng.choice(["solar", "wind_onshore", "hydro"]),
                "bidding_zone": rng.choice(["NL", "BE", "DE-LU"]),
                "generation_mw": [rng.uniform(0.0, 35.0) for _ in range(horizon)],
                "additional": rng.random() > 0.2,
                "ppa_price_eur_mwh": rng.uniform(0.0, 75.0),
            }
            for j in range(rng.randint(0, 3))
        ]

        wholesale = [rng.uniform(-50.0, 200.0) for _ in range(horizon)]
        export = [p - rng.uniform(0.0, 25.0) for p in wholesale]
        ef = [rng.uniform(0.0, 500.0) for _ in range(horizon)]
        e_cap = rng.uniform(0.0, 120.0)
        e_init = rng.uniform(0.0, e_cap) if e_cap > 0 else 0.0
        p_cap = rng.uniform(0.0, 40.0)
        renewable_only = idx % 4 == 0

        # Pick a feasible terminal mode
        mode = rng.choice(["free", "cyclic", "bounds"])
        if mode == "cyclic" and (alpha < 1.0 and (p_cap == 0.0 or renewable_only)):
            mode = "free"
        if mode == "cyclic" and alpha < 1.0:
            # Verify cyclic is feasible before passing
            eta_c = 0.92
            e_reach = e_init
            for _ in range(horizon):
                e_reach = min(e_cap, alpha * e_reach + eta_c * p_cap * dt)
            if e_reach < e_init - 1e-9:
                mode = "free"

        storage_cfg: dict[str, Any] | None = (
            None
            if idx % 19 == 0
            else {
                "bidding_zone": zones[0] if require_zone else None,
                "energy_capacity_mwh": e_cap,
                "min_soc_mwh": 0.0,
                "initial_soc_mwh": e_init,
                "max_charge_mw": p_cap,
                "max_discharge_mw": p_cap,
                "charge_efficiency": 0.92,
                "discharge_efficiency": 0.92,
                "retention_per_step": alpha,
                "throughput_cost_eur_mwh": rng.uniform(0.0, 5.0),
                "terminal_mode": mode,
                "renewable_only_charging": renewable_only,
            }
        )
        if storage_cfg is not None and mode == "bounds":
            storage_cfg["terminal_min_soc_mwh"] = 0.0
            storage_cfg["terminal_max_soc_mwh"] = e_cap

        res = evaluate_corporate_goo_portfolio(
            {
                "dt_hours": dt,
                "load_sites": sites,
                "renewable_assets": assets,
                "market": {
                    "wholesale_price_eur_mwh": wholesale,
                    "export_price_eur_mwh": export,
                    "residual_mix_gco2_kwh": ef,
                    "carbon_price_eur_tco2": rng.uniform(0.0, 120.0),
                    "goo_shortfall_penalty_eur_mwh": rng.uniform(0.0, 30.0),
                },
                "storage": storage_cfg,
                "compliance": {
                    "target_cfe_score": 0.90,
                    "require_bidding_zone_match": require_zone,
                    "require_additionality": require_add,
                },
                "include_timeseries": False,
            }
        )

        econ = res["economics"]
        acct = res["accounting"]
        assert math.isfinite(econ["optimized_cost_eur"])
        assert math.isfinite(econ["baseline_cost_eur"])
        assert econ["optimized_cost_eur"] <= econ["baseline_cost_eur"] + 1e-10
        assert econ["cost_savings_eur"] >= 0.0
        assert 0.0 <= acct["baseline_hourly_cfe_score"] <= 1.0
        assert 0.0 <= acct["optimized_hourly_cfe_score"] <= 1.0
        assert 0.0 <= acct["monthly_matching_score"] <= 1.0
        assert 0.0 <= acct["annual_volumetric_score"] <= 1.0
        if storage_cfg is not None and renewable_only:
            assert res["storage_dispatch"]["grid_charged_mwh"] <= 1e-9


# ---------------------------------------------------------------------------
# 4. Annual 8,760h & 35,040-step (15-min MTU) Runs (including alpha**T < 1e-308)
# ---------------------------------------------------------------------------
def test_annual_8760h_corporate_portfolio_and_heavy_decay() -> None:
    horizon = 8760
    load_dc = [10.0 + 2.0 * math.sin(2.0 * math.pi * t / 24.0) for t in range(horizon)]
    solar = [
        22.0
        * max(0.0, math.sin(math.pi * ((t % 24) - 6) / 12.0))
        * (0.5 + 0.5 * math.sin(2.0 * math.pi * (t - 2000) / 8760.0))
        for t in range(horizon)
    ]
    wind = [5.0 + 4.0 * math.cos(2.0 * math.pi * t / 72.0) for t in range(horizon)]
    wholesale = [
        65.0 + 45.0 * math.sin(2.0 * math.pi * (t - 8) / 24.0) for t in range(horizon)
    ]
    ef = [
        360.0 - 120.0 * max(0.0, math.sin(math.pi * ((t % 24) - 6) / 12.0))
        for t in range(horizon)
    ]

    res = evaluate_corporate_goo_portfolio(
        {
            "dt_hours": 1.0,
            "load_sites": [
                {"site_id": "nl-dc-1", "bidding_zone": "NL", "load_mw": load_dc},
            ],
            "renewable_assets": [
                {
                    "asset_id": "nl-solar-ppa",
                    "technology": "solar",
                    "bidding_zone": "NL",
                    "generation_mw": solar,
                    "additional": True,
                },
                {
                    "asset_id": "nl-wind-ppa",
                    "technology": "wind_offshore",
                    "bidding_zone": "NL",
                    "generation_mw": wind,
                    "additional": True,
                },
            ],
            "market": {
                "wholesale_price_eur_mwh": wholesale,
                "residual_mix_gco2_kwh": ef,
                "carbon_price_eur_tco2": 90.0,
                "goo_shortfall_penalty_eur_mwh": 15.0,
            },
            "storage": {
                "energy_capacity_mwh": 80.0,
                "min_soc_mwh": 0.0,
                "initial_soc_mwh": 20.0,
                "max_charge_mw": 20.0,
                "max_discharge_mw": 20.0,
                "charge_efficiency": 0.94,
                "discharge_efficiency": 0.94,
                "retention_per_step": 0.9995,
                "throughput_cost_eur_mwh": 1.0,
                "terminal_mode": "cyclic",
                "renewable_only_charging": True,
                "annualized_capex_eur": 120_000.0,
            },
            "compliance": {"target_cfe_score": 0.85},
            "include_timeseries": False,
        }
    )

    assert res["horizon_steps"] == 8760
    assert len(res["accounting"]["monthly_breakdown"]) == 12
    assert res["accounting"]["cfe_uplift_pp"] > 0.0
    assert res["accounting"]["avoided_emissions_tco2"] > 0.0
    assert res["accounting"]["hourly_vs_monthly_greenwashing_gap_pp"] > 0.0
    assert (
        res["economics"]["optimized_cost_eur"] < res["economics"]["baseline_cost_eur"]
    )
    assert res["economics"]["effective_mac_eur_per_tco2"] is not None
    assert math.isfinite(res["economics"]["effective_mac_eur_per_tco2"])


def test_annual_35040_step_15min_mtu_with_underflowing_alpha_pow_t() -> None:
    """35,040-step (15-min MTU) run where alpha**T == 0.0 < 1e-308 in float64."""
    horizon = 35040
    alpha = 0.9  # 0.9 ** 35040 == 0.0 in IEEE-754 float64!
    assert alpha**horizon == 0.0

    load = [8.0 + 1.5 * math.sin(2.0 * math.pi * t / 96.0) for t in range(horizon)]
    solar = [
        18.0 * max(0.0, math.sin(math.pi * ((t % 96) - 24) / 48.0))
        for t in range(horizon)
    ]
    wholesale = [
        50.0 + 40.0 * math.cos(2.0 * math.pi * t / 96.0) for t in range(horizon)
    ]
    ef = [300.0] * horizon

    res = evaluate_corporate_goo_portfolio(
        {
            "dt_hours": 0.25,
            "load_sites": [
                {"site_id": "p2x-h2", "bidding_zone": "NL", "load_mw": load}
            ],
            "renewable_assets": [
                {
                    "asset_id": "pv-direct",
                    "technology": "solar",
                    "bidding_zone": "NL",
                    "generation_mw": solar,
                    "additional": True,
                }
            ],
            "market": {
                "wholesale_price_eur_mwh": wholesale,
                "residual_mix_gco2_kwh": ef,
                "carbon_price_eur_tco2": 80.0,
                "goo_shortfall_penalty_eur_mwh": 10.0,
            },
            "storage": {
                "energy_capacity_mwh": 40.0,
                "min_soc_mwh": 0.0,
                "initial_soc_mwh": 5.0,
                "max_charge_mw": 20.0,
                "max_discharge_mw": 20.0,
                "charge_efficiency": 0.92,
                "discharge_efficiency": 0.92,
                "retention_per_step": alpha,
                "throughput_cost_eur_mwh": 1.0,
                "terminal_mode": "free",
            },
            "include_timeseries": False,
        }
    )

    assert res["horizon_steps"] == 35040
    assert len(res["accounting"]["monthly_breakdown"]) == 12
    assert math.isfinite(res["economics"]["optimized_cost_eur"])
    assert (
        res["economics"]["optimized_cost_eur"] <= res["economics"]["baseline_cost_eur"]
    )
    assert res["accounting"]["cfe_uplift_pp"] >= 0.0


# ---------------------------------------------------------------------------
# 5. Domain Accounting, Eligibility, Greenwashing Gap, RFNBO & MAC Tests
# ---------------------------------------------------------------------------
def test_multi_site_accounting_greenwashing_gap_and_eligibility() -> None:
    # 4 hours in month 1: solar produces 20 MWh during midday (h1,h2) while load is flat 10 MW
    # Monthly total load = 40 MWh, monthly total solar = 40 MWh => 100% monthly matching!
    # Hourly matched = 0 + 10 + 10 + 0 = 20 MWh => 50% hourly 24/7 CFE => 50 pp greenwashing gap!
    res = evaluate_corporate_goo_portfolio(
        {
            "dt_hours": 1.0,
            "month_indices": [1, 1, 1, 1],
            "load_sites": [
                {
                    "site_id": "site-nl-1",
                    "bidding_zone": "NL",
                    "load_mw": [6.0, 6.0, 6.0, 6.0],
                },
                {
                    "site_id": "site-nl-2",
                    "bidding_zone": "NL",
                    "load_mw": [4.0, 4.0, 4.0, 4.0],
                },
            ],
            "renewable_assets": [
                {
                    "asset_id": "nl-solar-new",
                    "technology": "solar",
                    "bidding_zone": "NL",
                    "generation_mw": [0.0, 20.0, 20.0, 0.0],
                    "additional": True,
                    "ppa_price_eur_mwh": 50.0,
                },
                {
                    "asset_id": "nl-legacy-hydro",
                    "technology": "hydro",
                    "bidding_zone": "NL",
                    "generation_mw": [5.0, 5.0, 5.0, 5.0],
                    "additional": False,  # excluded by additionality
                },
                {
                    "asset_id": "es-solar-uncorrelated",
                    "technology": "solar",
                    "bidding_zone": "ES",
                    "generation_mw": [3.0, 3.0, 3.0, 3.0],
                    "additional": True,  # excluded by bidding-zone mismatch
                },
                {
                    "asset_id": "fr-legacy-mismatch",
                    "technology": "nuclear",
                    "bidding_zone": "FR",
                    "generation_mw": [2.0, 2.0, 2.0, 2.0],
                    "additional": False,  # fails both
                },
            ],
            "market": {
                "wholesale_price_eur_mwh": [100.0, 10.0, 10.0, 100.0],
                "residual_mix_gco2_kwh": 400.0,
                "carbon_price_eur_tco2": 100.0,
                "goo_shortfall_penalty_eur_mwh": 20.0,
            },
            "storage": {
                "energy_capacity_mwh": 20.0,
                "min_soc_mwh": 0.0,
                "initial_soc_mwh": 0.0,
                "max_charge_mw": 10.0,
                "max_discharge_mw": 10.0,
                "charge_efficiency": 1.0,
                "discharge_efficiency": 1.0,
                "retention_per_step": 1.0,
                "terminal_mode": "free",
            },
            "compliance": {
                "target_cfe_score": 0.70,
                "require_bidding_zone_match": True,
                "require_additionality": True,
                "rfnbo_temporal_mode": "hourly",
            },
        }
    )

    port = res["portfolio"]
    acct = res["accounting"]
    comp = res["compliance"]

    assert port["total_load_mwh"] == pytest.approx(40.0)
    assert port["total_eligible_renewable_mwh"] == pytest.approx(40.0)
    assert port["additionality_ineligible_mwh"] == pytest.approx(28.0)  # 20 + 8
    assert port["zone_mismatch_mwh"] == pytest.approx(12.0)  # ES only
    assert port["total_ineligible_mwh"] == pytest.approx(40.0)
    assert port["ppa_fixed_cost_eur"] == pytest.approx(2000.0)

    # Check exact ineligibility reasons on assets
    reasons = {a["asset_id"]: a["ineligibility_reason"] for a in port["assets"]}
    assert reasons["nl-solar-new"] is None
    assert reasons["nl-legacy-hydro"] == "non_additional"
    assert reasons["es-solar-uncorrelated"] == "zone_mismatch"
    assert reasons["fr-legacy-mismatch"] == "non_additional_and_zone_mismatch"

    assert acct["baseline_hourly_cfe_score"] == pytest.approx(0.50)
    assert acct["monthly_matching_score"] == pytest.approx(1.00)
    assert acct["annual_volumetric_score"] == pytest.approx(1.00)
    assert acct["hourly_vs_monthly_greenwashing_gap_pp"] == pytest.approx(50.0)
    assert acct["unmatched_volume_hidden_by_monthly_mwh"] == pytest.approx(20.0)

    # With 10 MW / 20 MWh lossless battery starting at 0, can shift 10 MWh from h1+h2 to h3:
    # h0 still has 10 MWh deficit (e_init=0), h1 charges 10, h2 has 0 net, h3 discharges 10!
    # Wait: at h1 surplus=10 (charge 10), at h2 surplus=10 (charge 10? no, h3 only needs 10,
    # and price at h2 is 10 vs export 10 so remaining stored energy has 0 salvage value, optimal charges 10 total).
    assert acct["optimized_hourly_cfe_score"] == pytest.approx(0.75)
    assert acct["cfe_uplift_pp"] == pytest.approx(25.0)
    assert acct["baseline_residual_emissions_tco2"] == pytest.approx(
        8.0
    )  # 20 MWh * 0.4 t/MWh
    assert acct["optimized_residual_emissions_tco2"] == pytest.approx(
        4.0
    )  # 10 MWh * 0.4 t/MWh
    assert acct["avoided_emissions_tco2"] == pytest.approx(4.0)

    assert comp["baseline_meets_cfe_target"] is False
    assert comp["optimized_meets_cfe_target"] is True
    assert comp["rfnbo_compliant"] is True
    assert comp["rfnbo_non_compliance_reasons"] == []
    assert "timeseries" in res
    assert len(res["timeseries"]["storage_soc_mwh"]) == 5


def test_multi_zone_interconnected_direct_connection_and_cross_zone_stranded() -> None:
    res = evaluate_corporate_goo_portfolio(
        {
            "dt_hours": 1.0,
            "load_sites": [
                {"site_id": "nl-hq", "bidding_zone": "NL", "load_mw": [10.0, 10.0]},
                {"site_id": "be-plant", "bidding_zone": "BE", "load_mw": [5.0, 5.0]},
            ],
            "renewable_assets": [
                {
                    "asset_id": "nl-wind",
                    "bidding_zone": "NL",
                    "generation_mw": [
                        15.0,
                        0.0,
                    ],  # 5 MWh surplus at t=0 while BE has deficit!
                    "additional": True,
                },
                {
                    "asset_id": "de-interconnected",
                    "bidding_zone": "DE-LU",
                    "generation_mw": [0.0, 5.0],
                    "additional": True,
                },
                {
                    "asset_id": "onsite-direct",
                    "bidding_zone": "OFFGRID",
                    "generation_mw": [0.0, 2.0],
                    "direct_connection": True,
                    "additional": True,
                },
            ],
            "market": {
                "wholesale_price_eur_mwh": [80.0, 80.0],
                "residual_mix_gco2_kwh": {"NL": 350.0, "default": 200.0},
                "carbon_price_eur_tco2": 50.0,
            },
            "storage": None,
            "compliance": {
                "target_cfe_score": 0.90,
                "require_bidding_zone_match": True,
                "require_additionality": True,
                "interconnected_zones": {"DE-LU": ["BE"]},
                "rfnbo_temporal_mode": "monthly",
                "rfnbo_target_score": 0.95,
            },
        }
    )

    # At t=0: NL has 5 MWh surplus, BE has 5 MWh deficit => 5 MWh cross-zone stranded surplus!
    assert res["portfolio"]["cross_zone_stranded_surplus_mwh"] == pytest.approx(5.0)
    assert res["portfolio"]["zone_mismatch_mwh"] == pytest.approx(0.0)
    # BE gets DE-LU interconnected 5 MWh at t=1 => BE unmatched is 5 MWh at t=0, 0 at t=1
    # NL gets 15 at t=0 (matched 10, surplus 5) and 2 direct at t=1 (unmatched 8)
    assert res["accounting"]["baseline_unmatched_residual_mwh"] == pytest.approx(13.0)
    # Emissions: NL 8 MWh * 0.35 = 2.8 tCO2, BE 5 MWh * 0.20 = 1.0 tCO2 => 3.8 tCO2
    assert res["accounting"]["baseline_residual_emissions_tco2"] == pytest.approx(3.8)
    # No storage => avoided CO2 = 0 => MAC is None
    assert res["economics"]["effective_mac_eur_per_tco2"] is None
    assert res["compliance"]["rfnbo_compliant"] is False
    assert (
        "monthly_matching_below_target"
        in res["compliance"]["rfnbo_non_compliance_reasons"]
    )


def test_rfnbo_non_compliance_flags_and_zero_load_edge_case() -> None:
    res = evaluate_corporate_goo_portfolio(
        {
            "load_sites": [
                {"site_id": "idle", "bidding_zone": "NL", "load_mw": [0.0, 0.0]}
            ],
            "renewable_assets": [],
            "compliance": {
                "require_additionality": False,
                "require_bidding_zone_match": False,
                "target_cfe_score": 0.95,
            },
        }
    )
    assert res["accounting"]["baseline_hourly_cfe_score"] == 1.0
    assert res["accounting"]["monthly_matching_score"] == 1.0
    assert res["accounting"]["annual_volumetric_score"] == 1.0
    assert res["compliance"]["rfnbo_compliant"] is False
    assert set(res["compliance"]["rfnbo_non_compliance_reasons"]) == {
        "additionality_rule_disabled",
        "bidding_zone_correlation_disabled",
    }


def test_explicit_storage_zone_and_default_fallback() -> None:
    res = evaluate_corporate_goo_portfolio(
        {
            "load_sites": [
                {"site_id": "nl", "bidding_zone": "NL", "load_mw": [10.0, 10.0]},
                {"site_id": "be", "bidding_zone": "BE", "load_mw": [2.0, 2.0]},
            ],
            "renewable_assets": [
                {
                    "asset_id": "be-pv",
                    "bidding_zone": "BE",
                    "generation_mw": [4.0, 0.0],
                },
            ],
            "market": {
                "wholesale_price_eur_mwh": [20.0, 100.0],
                "residual_mix_gco2_kwh": 300.0,
            },
            "storage": {
                "bidding_zone": "BE",
                "energy_capacity_mwh": 10.0,
                "max_charge_mw": 5.0,
                "max_discharge_mw": 5.0,
            },
        }
    )
    assert res["storage_dispatch"]["bidding_zone"] == "BE"
    assert (
        res["economics"]["optimized_cost_eur"] < res["economics"]["baseline_cost_eur"]
    )


def test_require_bidding_zone_match_false_preserves_per_zone_residual_mix_ef() -> None:
    """Regression test: require_bidding_zone_match=False must resolve per-zone EF on real site zones."""
    # Single physical zone ("NL") with 20 MWh unmatched load, EF=400 g/kWh, carbon=100 EUR/tCO2
    res_single = evaluate_corporate_goo_portfolio(
        {
            "dt_hours": 1.0,
            "load_sites": [
                {"site_id": "nl-1", "bidding_zone": "NL", "load_mw": [10.0, 10.0]},
            ],
            "renewable_assets": [],
            "market": {
                "wholesale_price_eur_mwh": [50.0, 50.0],
                "residual_mix_gco2_kwh": {"NL": 400.0},
                "carbon_price_eur_tco2": 100.0,
            },
            "compliance": {
                "require_bidding_zone_match": False,
                "require_additionality": True,
            },
        }
    )
    assert res_single["accounting"][
        "baseline_residual_emissions_tco2"
    ] == pytest.approx(8.0)
    assert res_single["economics"]["baseline_breakdown"][
        "carbon_cost_eur"
    ] == pytest.approx(800.0)
    assert res_single["economics"]["optimized_breakdown"][
        "carbon_cost_eur"
    ] == pytest.approx(800.0)

    # Multi-zone load-weighted EF:
    # Step 0: NL load=15 (EF=400), BE load=5 (EF=200) -> weighted EF = (6000+1000)/20 = 350 g/kWh
    #         20 MWh unmatched -> 7.0 tCO2 -> 700 EUR carbon cost
    # Step 1: NL load=0, BE load=0 -> unweighted mean EF = (400+200)/2 = 300 g/kWh (0 unmatched)
    # Step 2: NL load=5 (EF=400), BE load=5 (EF=200) -> weighted EF = 300 g/kWh, 10 MWh -> 3.0 tCO2
    # Total emissions = 10.0 tCO2, total carbon cost = 1000.0 EUR
    res_multi = evaluate_corporate_goo_portfolio(
        {
            "dt_hours": 1.0,
            "load_sites": [
                {"site_id": "nl-1", "bidding_zone": "NL", "load_mw": [15.0, 0.0, 5.0]},
                {"site_id": "be-1", "bidding_zone": "BE", "load_mw": [5.0, 0.0, 5.0]},
            ],
            "renewable_assets": [],
            "market": {
                "wholesale_price_eur_mwh": [50.0, 50.0, 50.0],
                "residual_mix_gco2_kwh": {"NL": 400.0, "BE": 200.0},
                "carbon_price_eur_tco2": 100.0,
            },
            "compliance": {
                "require_bidding_zone_match": False,
                "require_additionality": True,
            },
        }
    )
    assert res_multi["accounting"]["baseline_residual_emissions_tco2"] == pytest.approx(
        10.0
    )
    assert res_multi["economics"]["baseline_breakdown"][
        "carbon_cost_eur"
    ] == pytest.approx(1000.0)


def test_asset_failing_both_additionality_and_zone_sets_both_compliance_flags_false() -> (
    None
):
    """Regression test: dual-failing asset must set all_contracted_assets_zone_matched=False without double-counting."""
    res = evaluate_corporate_goo_portfolio(
        {
            "dt_hours": 1.0,
            "load_sites": [
                {"site_id": "nl-dc", "bidding_zone": "NL", "load_mw": [10.0, 10.0]},
            ],
            "renewable_assets": [
                {
                    "asset_id": "fr-legacy-wind",
                    "technology": "wind_onshore",
                    "bidding_zone": "FR",
                    "generation_mw": [5.0, 5.0],
                    "additional": False,
                },
            ],
            "market": {
                "wholesale_price_eur_mwh": [80.0, 80.0],
                "residual_mix_gco2_kwh": {"NL": 400.0},
                "carbon_price_eur_tco2": 100.0,
            },
            "compliance": {
                "require_bidding_zone_match": True,
                "require_additionality": True,
            },
        }
    )
    port = res["portfolio"]
    comp = res["compliance"]
    assert (
        port["assets"][0]["ineligibility_reason"] == "non_additional_and_zone_mismatch"
    )
    assert port["additionality_ineligible_mwh"] == pytest.approx(10.0)
    assert port["zone_mismatch_mwh"] == pytest.approx(0.0)
    assert port["total_ineligible_mwh"] == pytest.approx(10.0)
    assert comp["all_contracted_assets_additional"] is False
    assert comp["all_contracted_assets_zone_matched"] is False

    # Also verify physical zone-mismatch flag stays False even when require_bidding_zone_match=False
    res_relaxed = evaluate_corporate_goo_portfolio(
        {
            "dt_hours": 1.0,
            "load_sites": [
                {"site_id": "nl-dc", "bidding_zone": "NL", "load_mw": [10.0, 10.0]},
            ],
            "renewable_assets": [
                {
                    "asset_id": "fr-new-wind",
                    "bidding_zone": "FR",
                    "generation_mw": [5.0, 5.0],
                    "additional": True,
                },
            ],
            "compliance": {
                "require_bidding_zone_match": False,
                "require_additionality": True,
            },
        }
    )
    assert res_relaxed["compliance"]["all_contracted_assets_additional"] is True
    assert res_relaxed["compliance"]["all_contracted_assets_zone_matched"] is False


# ---------------------------------------------------------------------------
# 6. Strict Input Validation Tests
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "bad_params",
    [
        {"net_load_mwh": []},
        {"net_load_mwh": "not-a-seq"},
        {"net_load_mwh": [float("nan")]},
        {"net_load_mwh": [True]},
        {
            "net_load_mwh": [1.0],
            "import_price_eur_mwh": [10.0],
            "export_price_eur_mwh": [20.0],
        },
        {"net_load_mwh": [1.0], "energy_capacity_mwh": -1.0},
        {"net_load_mwh": [1.0], "energy_capacity_mwh": 5.0, "min_soc_mwh": 6.0},
        {"net_load_mwh": [1.0], "energy_capacity_mwh": 5.0, "initial_soc_mwh": 6.0},
        {"net_load_mwh": [1.0], "charge_efficiency": 0.0},
        {"net_load_mwh": [1.0], "discharge_efficiency": 1.5},
        {"net_load_mwh": [1.0], "retention_per_step": -0.1},
        {"net_load_mwh": [1.0], "retention_per_step": 1.01},
        {"net_load_mwh": [1.0], "terminal_mode": "unknown"},
        {"net_load_mwh": [1.0], "terminal_mode": "fixed"},
        {
            "net_load_mwh": [1.0],
            "energy_capacity_mwh": 10.0,
            "terminal_mode": "fixed",
            "terminal_soc_mwh": 20.0,
        },
        {
            "net_load_mwh": [1.0],
            "energy_capacity_mwh": 10.0,
            "terminal_mode": "bounds",
            "terminal_min_soc_mwh": 8.0,
            "terminal_max_soc_mwh": 4.0,
        },
        # Infeasible terminal reachability (forward pass)
        {
            "net_load_mwh": [1.0],
            "energy_capacity_mwh": 10.0,
            "initial_soc_mwh": 0.0,
            "max_charge_mwh": 2.0,
            "terminal_mode": "fixed",
            "terminal_soc_mwh": 9.0,
        },
        # Infeasible backward reachability (can't keep e_min=5 with alpha=0.1 and c_max=1)
        {
            "net_load_mwh": [0.0, 0.0],
            "energy_capacity_mwh": 10.0,
            "min_soc_mwh": 5.0,
            "initial_soc_mwh": 5.0,
            "max_charge_mwh": 1.0,
            "retention_per_step": 0.1,
            "terminal_mode": "free",
        },
    ],
)
def test_solver_validation_errors(bad_params: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        solve_optimal_temporal_shift(bad_params)


@pytest.mark.parametrize(
    "bad_payload",
    [
        "not-a-dict",
        {"dt_hours": 0.0, "load_sites": [{"load_mw": [1.0]}]},
        {"dt_hours": True, "load_sites": [{"load_mw": [1.0]}]},
        {"load_sites": []},
        {"load_sites": ["bad-site"]},
        {"load_sites": [{"load_mw": [1.0]}, "bad-second-site"]},
        {"load_sites": [{"load_mw": [1.0]}, {"load_mw": [1.0, 2.0]}]},
        {
            "load_sites": [{"load_mw": [1.0]}],
            "market": {"wholesale_price_eur_mwh": "bad"},
        },
        {"load_sites": [{"load_mw": []}]},
        {"load_sites": [{"load_mw": [-1.0]}]},
        {"load_sites": [{"load_mw": [1.0]}], "month_indices": [1, 2]},
        {"load_sites": [{"load_mw": [1.0]}], "month_indices": [True]},
        {"load_sites": [{"load_mw": [1.0]}], "month_indices": "bad"},
        {"load_sites": [{"load_mw": [1.0]}], "compliance": "bad"},
        {"load_sites": [{"load_mw": [1.0]}], "compliance": {"target_cfe_score": 1.5}},
        {
            "load_sites": [{"load_mw": [1.0]}],
            "compliance": {"require_additionality": "yes"},
        },
        {
            "load_sites": [{"load_mw": [1.0]}],
            "compliance": {"rfnbo_temporal_mode": "weekly"},
        },
        {
            "load_sites": [{"load_mw": [1.0]}],
            "compliance": {"rfnbo_target_score": -0.1},
        },
        {
            "load_sites": [{"load_mw": [1.0]}],
            "compliance": {"interconnected_zones": "bad"},
        },
        {
            "load_sites": [{"load_mw": [1.0]}],
            "compliance": {"interconnected_zones": {"NL": "BE"}},
        },
        {"load_sites": [{"load_mw": [1.0]}], "renewable_assets": "bad"},
        {"load_sites": [{"load_mw": [1.0]}], "renewable_assets": ["bad"]},
        {"load_sites": [{"load_mw": [1.0]}], "market": "bad"},
        {
            "load_sites": [{"load_mw": [1.0]}],
            "market": {
                "wholesale_price_eur_mwh": [10.0],
                "export_price_eur_mwh": [50.0],
            },
        },
        {"load_sites": [{"load_mw": [1.0]}], "storage": "bad"},
        {
            "load_sites": [{"bidding_zone": "NL", "load_mw": [1.0]}],
            "storage": {"bidding_zone": "ZZ"},
        },
    ],
)
def test_portfolio_validation_errors(bad_payload: Any) -> None:
    with pytest.raises(ValueError):
        evaluate_corporate_goo_portfolio(bad_payload)
